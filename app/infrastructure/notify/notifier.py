"""Avisos para a equipe quando um atendimento precisa de alguém.

Canais (liga o que estiver configurado no .env; o painel e o log sempre registram):
- Telegram:  TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID (um ou mais ids separados por vírgula). Grátis.
- WhatsApp da equipe: STAFF_WHATSAPP (números separados por vírgula), enviado pela própria Cloud API.
  Fora da janela de 24h a Meta só entrega modelo aprovado: STAFF_ALERT_TEMPLATE (+ _LANG, padrão pt_BR),
  com 2 variáveis no corpo: {{1}} = motivo, {{2}} = paciente. Cada aviso conta como mensagem utilitária.

LGPD: o aviso leva só motivo, prioridade, nome do perfil e número mascarado, mais o link do painel.
O texto da paciente só vai junto com NOTIFY_INCLUDE_TEXT=1 (lembre que Telegram é um terceiro).
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("secretaria")
HttpFn = Callable[[str, Dict[str, Any], Dict[str, str]], Dict[str, Any]]
ICON = {"urgente": "🔴 URGENTE", "alta": "🟠 Prioridade alta", "normal": "🟡", "baixa": "⚪"}


def _post_json(url: str, body: Dict[str, Any], headers: Dict[str, str]) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json", **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8") or "{}")


def mask(number: str) -> str:
    digits = "".join(ch for ch in (number or "") if ch.isdigit())
    if len(digits) < 8:
        return "***"
    local = digits[2:] if digits.startswith("55") else digits
    return f"({local[:2]}) •••••-{local[-4:]}"


def _split(value: str) -> List[str]:
    return [v.strip() for v in (value or "").split(",") if v.strip()]


class Notifier:
    def __init__(
        self,
        telegram_token: str = "",
        telegram_chats: Optional[List[str]] = None,
        staff_numbers: Optional[List[str]] = None,
        staff_template: str = "",
        staff_template_lang: str = "pt_BR",
        include_text: bool = False,
        painel_url: str = "",
        whatsapp_sender: Any = None,
        http: Optional[HttpFn] = None,
    ):
        self.telegram_token = telegram_token
        self.telegram_chats = telegram_chats or []
        self.staff_numbers = staff_numbers or []
        self.staff_template = staff_template
        self.staff_template_lang = staff_template_lang
        self.include_text = include_text
        self.painel_url = painel_url
        self.whatsapp_sender = whatsapp_sender
        self._http = http or _post_json
        self.sent: List[Dict[str, Any]] = []  # útil em testes e no /healthz

    @classmethod
    def from_env(cls, whatsapp_sender: Any = None) -> "Notifier":
        return cls(
            telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
            telegram_chats=_split(os.getenv("TELEGRAM_CHAT_ID", "")),
            staff_numbers=_split(os.getenv("STAFF_WHATSAPP", "")),
            staff_template=os.getenv("STAFF_ALERT_TEMPLATE", ""),
            staff_template_lang=os.getenv("STAFF_ALERT_TEMPLATE_LANG", "pt_BR"),
            include_text=os.getenv("NOTIFY_INCLUDE_TEXT", "") == "1",
            painel_url=os.getenv("PAINEL_PUBLIC_URL", "http://localhost:8001/painel"),
            whatsapp_sender=whatsapp_sender,
        )

    def channels(self) -> List[str]:
        out = ["painel"]
        if self.telegram_token and self.telegram_chats:
            out.append("telegram")
        if self.staff_numbers and self.whatsapp_sender is not None:
            out.append("whatsapp_equipe")
        return out

    def compose(self, case: Dict[str, Any], label: str, text: Optional[str] = None) -> str:
        who = case.get("name") or "Paciente"
        lines = [f"{ICON.get(case.get('priority'), '')} {label}".strip(), f"{who} {mask(case.get('number', ''))}"]
        if self.include_text and text:
            lines.append(f"“{text[:200]}”")
        if self.painel_url:
            lines.append(f"Painel: {self.painel_url}#caso-{case.get('id')}")
        return "\n".join(lines)

    def notify(self, case: Dict[str, Any], label: str, text: Optional[str] = None) -> List[str]:
        message = self.compose(case, label, text)
        delivered: List[str] = []
        logger.info("[aviso] caso %s %s: %s", case.get("id"), case.get("priority"), label)
        if self.telegram_token and self.telegram_chats:
            for chat in self.telegram_chats:
                try:
                    self._http(f"https://api.telegram.org/bot{self.telegram_token}/sendMessage", {"chat_id": chat, "text": message, "disable_web_page_preview": True}, {})
                    delivered.append(f"telegram:{chat}")
                except (urllib.error.URLError, OSError, ValueError) as exc:
                    logger.warning("[aviso] Telegram falhou: %s", exc)
        if self.staff_numbers and self.whatsapp_sender is not None:
            for number in self.staff_numbers:
                try:
                    if self.staff_template:
                        self.whatsapp_sender.send_template(number, self.staff_template, self.staff_template_lang, [label, case.get("name") or mask(case.get("number", ""))])
                    else:
                        self.whatsapp_sender.send_text(number, message)  # só entrega se a pessoa falou com o número nas últimas 24h
                    delivered.append(f"whatsapp:{mask(number)}")
                except Exception as exc:  # noqa: BLE001 - aviso nunca derruba o atendimento
                    logger.warning("[aviso] WhatsApp da equipe falhou (%s): %s", mask(number), exc)
        self.sent.append({"case": case.get("id"), "label": label, "channels": delivered})
        return delivered
