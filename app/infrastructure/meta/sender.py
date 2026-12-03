"""Envio pela WhatsApp Cloud API (Graph API), sem SDK.

- send_text: resposta dentro da janela de 24h (mensagem de serviço).
- send_template: modelo aprovado (avisos à equipe fora da janela, lembretes na Fase 4).
- mark_read: marca a mensagem como lida e mostra "digitando..." (some sozinho em até 25 s
  ou quando a resposta chega).
Tenta de novo em falha de rede, 5xx, 429 e limite de taxa da Meta; não insiste em erro de regra
(ex.: 131047 = fora da janela de 24h).

Env: META_ACCESS_TOKEN, META_PHONE_NUMBER_ID, META_API_VERSION (padrão v26.0; a v21.0 sai do ar
em 21/01/2027), META_GRAPH_BASE (só para testes).
"""

from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from app.interfaces.meta.whatsapp_cloud import build_text_message

logger = logging.getLogger("secretaria")
DEFAULT_VERSION = "v26.0"
RETRY_CODES = {130429, 131000, 131016, 131056, 80007, 2}  # limite de taxa ou instabilidade: tentar de novo


class MetaSendError(RuntimeError):
    def __init__(self, message: str, code: Optional[int] = None, status: Optional[int] = None, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.status = status
        self.retryable = retryable


HttpFn = Callable[[str, Dict[str, Any], Dict[str, str]], Dict[str, Any]]


def _http(url: str, body: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            err = json.loads(raw).get("error", {})
        except ValueError:
            err = {}
        code = err.get("code")
        retryable = exc.code >= 500 or exc.code == 429 or code in RETRY_CODES
        raise MetaSendError(f"Meta HTTP {exc.code}: {err.get('message') or raw[:200]}", code=code, status=exc.code, retryable=retryable) from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise MetaSendError(f"Meta indisponível: {exc}", retryable=True) from exc


class MetaSender:
    def __init__(
        self,
        token: str,
        phone_number_id: str = "",
        version: str = DEFAULT_VERSION,
        base: str = "https://graph.facebook.com",
        http: Optional[HttpFn] = None,
        retries: int = 3,
        backoff: float = 1.0,
    ):
        if not token:
            raise MetaSendError("META_ACCESS_TOKEN não configurado")
        self.token = token
        self.phone_number_id = phone_number_id
        self.version = version or DEFAULT_VERSION
        self.base = base.rstrip("/")
        self._http = http or _http
        self.retries = retries
        self.backoff = backoff

    @classmethod
    def from_env(cls) -> Optional["MetaSender"]:
        token = os.getenv("META_ACCESS_TOKEN", "")
        if not token:
            return None
        return cls(
            token,
            os.getenv("META_PHONE_NUMBER_ID", ""),
            os.getenv("META_API_VERSION", DEFAULT_VERSION),
            os.getenv("META_GRAPH_BASE", "https://graph.facebook.com"),
        )

    def _post(self, body: Dict[str, Any], phone_number_id: Optional[str] = None) -> Dict[str, Any]:
        pnid = phone_number_id or self.phone_number_id
        if not pnid:
            raise MetaSendError("META_PHONE_NUMBER_ID não configurado")
        url = f"{self.base}/{self.version}/{pnid}/messages"
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        attempt = 0
        while True:
            try:
                return self._http(url, body, headers)
            except MetaSendError as exc:
                attempt += 1
                if not exc.retryable or attempt >= self.retries:
                    raise
                wait = self.backoff * (3 ** (attempt - 1))
                logger.warning("[meta] envio falhou (%s); nova tentativa em %.0fs", exc, wait)
                time.sleep(wait)

    def send_text(self, to: str, body: str, reply_to: Optional[str] = None, phone_number_id: Optional[str] = None) -> Optional[str]:
        data = self._post(build_text_message(to, body, reply_to=reply_to), phone_number_id)
        messages = data.get("messages") or [{}]
        return messages[0].get("id")

    def send_template(self, to: str, name: str, lang: str = "pt_BR", params: Optional[List[str]] = None, phone_number_id: Optional[str] = None) -> Optional[str]:
        body: Dict[str, Any] = {
            "messaging_product": "whatsapp",
            "to": to,
            "type": "template",
            "template": {"name": name, "language": {"code": lang}},
        }
        if params:
            body["template"]["components"] = [{"type": "body", "parameters": [{"type": "text", "text": str(p)[:60]} for p in params]}]
        data = self._post(body, phone_number_id)
        return (data.get("messages") or [{}])[0].get("id")

    def mark_read(self, message_id: str, typing: bool = True, phone_number_id: Optional[str] = None) -> None:
        body: Dict[str, Any] = {"messaging_product": "whatsapp", "status": "read", "message_id": message_id}
        if typing:
            body["typing_indicator"] = {"type": "text"}
        try:
            self._post(body, phone_number_id)
        except MetaSendError as exc:  # cosmético: nunca bloqueia a resposta
            logger.info("[meta] marcar como lida falhou: %s", exc)
