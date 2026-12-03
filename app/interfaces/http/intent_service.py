"""Serviço HTTP da secretária.

Rotas:
  GET  /healthz                    estado do serviço (sem segredos)
  GET  /meta/webhook               verificação do webhook pela Meta
  POST /meta/webhook               mensagens dos pacientes (CHANNEL_MODE=direct | n8n)
  POST /turn, /classify            contrato interno (testes, n8n, TPM Console)
  POST /simulate/turn|reset        só com SIMULATION_ENABLED=1
  GET/POST /painel...              painel da recepção (PAINEL_PASSWORD)

CHANNEL_MODE=direct (padrão): o Python recebe da Meta, responde 200 na hora, junta mensagens em
sequência e envia a resposta pela Graph API. CHANNEL_MODE=n8n: devolve as respostas para o n8n
enviar (fluxo antigo).
"""

import hmac
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional
from urllib.parse import parse_qsl, urlsplit

from app.domains.appointments.intent_classifier import classify_intent
from app.domains.llm.writer import apply_llm
from app.domains.secretary.turn import process_turn
from app.infrastructure.mcp.calendar import CALENDAR_MODES, build_calendar_gateway, default_calendar_gateway
from app.infrastructure.memory.opt_out_store import default_opt_out_store, is_opt_in
from app.infrastructure.memory.patient_cache import (
    default_patient_cache,
    reset_default_patient_cache,
)
from app.infrastructure.observability.turn_log import configure as configure_logging
from app.infrastructure.observability.turn_log import log_turn, logger, timed
from app.interfaces import attend as attend_mod
from app.interfaces.http import painel
from app.interfaces.meta import whatsapp_cloud

_TURN_PATHS = {"/turn", "/turn/"}
_CLASSIFY_PATHS = {"/classify", "/classify/"}
_HEALTH_PATHS = {"/healthz", "/"}
_SIMULATE_TURN = "/simulate/turn"
_SIMULATE_RESET = "/simulate/reset"
_META_WEBHOOK = "/meta/webhook"


def simulation_enabled() -> bool:
    return os.getenv("SIMULATION_ENABLED", "").lower() in {"1", "true", "yes"}


def channel_mode() -> str:
    return "n8n" if os.getenv("CHANNEL_MODE", "direct").lower() == "n8n" else "direct"


# ---------- dependências do canal real (criadas uma vez; trocáveis nos testes)
_runtime: Dict[str, Any] = {}
_runtime_lock = threading.Lock()


def runtime() -> Dict[str, Any]:
    with _runtime_lock:
        if not _runtime:
            from app.infrastructure.meta.sender import MetaSender
            from app.infrastructure.notify.notifier import Notifier
            from app.infrastructure.state.cases import default_case_store
            from app.interfaces.meta.channel import MetaChannel

            sender = MetaSender.from_env()
            store = default_case_store()
            notifier = Notifier.from_env(whatsapp_sender=sender)
            attend_mod.set_notifier(notifier)
            cfg = attend_mod.settings()
            _runtime.update(
                sender=sender,
                store=store,
                notifier=notifier,
                channel=MetaChannel(
                    run_turn,
                    store,
                    sender=sender,
                    aggregate_seconds=float(os.getenv("AGGREGATE_SECONDS", cfg["aggregate_seconds"])),
                    aggregate_max_seconds=float(cfg["aggregate_max_seconds"]),
                    echo_fn=lambda number, text: attend_mod.on_business_echo(number, text, store=store),
                ),
            )
        return _runtime


def reset_runtime(**overrides: Any) -> None:
    """Testes: recria (ou injeta) sender, store, notifier e canal."""
    with _runtime_lock:
        _runtime.clear()
        if overrides:
            _runtime.update(overrides)


def _silent_turn(number: str) -> dict:
    """Paciente pediu opt-out antes: não respondemos (LGPD). Só volta com pedido explícito."""
    return {
        "intent": "OPT_OUT_SILENT",
        "confidence": "high",
        "reply_text": "",
        "can_assert_facts": False,
        "escalation": {"needed": False, "reason": None},
        "allowed_claims": {"allowed": [], "blocked": [], "can_assert_facts": False},
        "next": "silent",
        "session": {"opt_out": True},
        "trace": [{"step": "opt-out", "result": "silencioso", "why": "número com opt-out persistido; sem resposta até pedir para voltar"}],
    }


def run_turn(
    source: str,
    message: str,
    number: str,
    message_type: str = "text",
    calendar=None,
    *,
    name: Optional[str] = None,
    phone_number_id: Optional[str] = None,
    media_id: Optional[str] = None,
    has_media: bool = False,
) -> dict:
    """Executa o turno e registra o rastro (terminal e TURN_LOG_PATH).

    source="meta" é paciente real: passa pela fila de atendimento (pausa, avisos, horário).
    """
    persist = source != "simulate"  # simulação nunca grava opt-out
    store = default_opt_out_store() if persist else None
    if store is not None and store.contains(number):
        if message_type == "text" and is_opt_in(message):
            store.remove(number)
            logger.info("[opt-in] número voltou a receber mensagens")
        else:
            turn = _silent_turn(number)
            log_turn(number=number, message=message, message_type=message_type, turn=turn, source=source, duration_ms=0)
            return turn
    calendar = calendar if calendar is not None else default_calendar_gateway()
    if source == "meta":
        rt = _runtime if _runtime else runtime()
        turn, elapsed = timed(
            attend_mod.attend,
            message,
            number,
            name=name,
            message_type=message_type,
            phone_number_id=phone_number_id,
            media_id=media_id,
            has_media=has_media,
            calendar=calendar,
            store=rt.get("store"),
            notifier=rt.get("notifier"),
        )
    else:
        turn, elapsed = timed(process_turn, message, number, message_type=message_type, calendar=calendar)
        if message_type == "text":
            turn = apply_llm(turn, message)  # off por padrão; shadow/on via config/llm.json ou LLM_MODE
    if store is not None and turn.get("intent") == "OPT_OUT":
        store.add(number)
    log_turn(number=number, message=message, message_type=message_type, turn=turn, source=source, duration_ms=elapsed)
    return turn


def _api_token_ok(headers) -> bool:
    """API_TOKEN (opcional) protege /turn, /classify e /simulate quando o serviço fica exposto."""
    token = os.getenv("API_TOKEN", "")
    if not token:
        return True
    got = (headers.get("Authorization") or "").removeprefix("Bearer ").strip()
    return hmac.compare_digest(got, token)


class IntentRequestHandler(BaseHTTPRequestHandler):
    server_version = "secretaria/1.0"

    def do_GET(self):
        split = urlsplit(self.path)
        if split.path.startswith("/painel"):
            self._handle_painel("GET", b"")
            return
        if split.path == _META_WEBHOOK:
            status, body = whatsapp_cloud.verify_subscription(
                dict(parse_qsl(split.query)), os.getenv("META_VERIFY_TOKEN", "")
            )
            self._send_text(status, body)
            return

        if split.path in _HEALTH_PATHS:
            from app.domains.secretary import faq as faq_answers

            rt = _runtime if _runtime else None
            self._send_json(
                200,
                {
                    "status": "ok",
                    "service": "secretaria-turn",
                    "simulation_enabled": simulation_enabled(),
                    "calendar_modes": list(CALENDAR_MODES),
                    "calendar_in_use": getattr(default_calendar_gateway(), "mode", "custom"),
                    "channel_mode": channel_mode(),
                    "meta_webhook": {
                        "verify_token_configured": bool(os.getenv("META_VERIFY_TOKEN")),
                        "signature_required": bool(os.getenv("META_APP_SECRET")),
                        "sender_configured": bool(os.getenv("META_ACCESS_TOKEN")),
                        "api_version": os.getenv("META_API_VERSION", "v26.0"),
                    },
                    "painel_enabled": bool(os.getenv("PAINEL_PASSWORD")),
                    "notify_channels": rt["notifier"].channels() if rt else None,
                    "cases": rt["store"].counts() if rt else None,
                    "faq_pending": len(faq_answers.pending_review()),
                    "llm_mode": os.getenv("LLM_MODE", "off"),
                },
            )
            return

        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        payload, error = self._read_json()
        path = self.path.split("?")[0]
        if path.startswith("/painel"):
            self._handle_painel("POST", self._raw_body)
            return
        if path == _META_WEBHOOK:
            self._handle_meta(payload, error)
            return
        if error:
            self._send_json(400, {"error": error})
            return
        if not _api_token_ok(self.headers):
            self._send_json(401, {"error": "API_TOKEN inválido"})
            return

        message = str(payload.get("message") or payload.get("text") or "")
        whatsapp_number = str(
            payload.get("whatsapp_number") or payload.get("from") or ""
        )
        message_type = str(payload.get("message_type") or "text")

        if self.path in _CLASSIFY_PATHS:
            self._send_json(200, classify_intent(message))
            return

        if self.path in _TURN_PATHS:
            self._send_json(200, run_turn("turn", message, whatsapp_number, message_type))
            return

        if self.path in {_SIMULATE_TURN, _SIMULATE_RESET}:
            if not simulation_enabled():
                self._send_json(403, {"error": "simulation disabled (SIMULATION_ENABLED=1)"})
                return
            self._handle_simulation(payload, message, whatsapp_number, message_type)
            return

        self._send_json(404, {"error": "not found"})

    def _handle_painel(self, method: str, body: bytes) -> None:
        rt = runtime()
        status, ctype, data = painel.route(method, self.path, dict(self.headers.items()), body, rt["store"], rt["sender"], attend_mod.settings())
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Frame-Options", "DENY")
        if status == 401:
            self.send_header("WWW-Authenticate", 'Basic realm="Painel da recepcao", charset="UTF-8"')
        self.end_headers()
        self.wfile.write(data)

    def _handle_simulation(self, payload: dict, message: str, whatsapp_number: str, message_type: str = "text") -> None:
        if self.path == _SIMULATE_RESET:
            if whatsapp_number:
                default_patient_cache().delete(whatsapp_number)
            else:
                reset_default_patient_cache()
            self._send_json(200, {"status": "reset"})
            return

        mode = str(payload.get("calendar_mode") or "missing")
        if mode not in CALENDAR_MODES:
            self._send_json(400, {"error": f"calendar_mode must be one of {list(CALENDAR_MODES)}"})
            return
        gateway = build_calendar_gateway(mode, payload.get("fixture_city") or None)
        self._send_json(
            200,
            run_turn("simulate", message, whatsapp_number, message_type, calendar=gateway),
        )

    def _handle_meta(self, payload: dict, error: str | None) -> None:
        secret = os.getenv("META_APP_SECRET", "")
        if secret:
            if not whatsapp_cloud.verify_signature(self._raw_body, self.headers.get("X-Hub-Signature-256"), secret):
                logger.warning("[meta] assinatura inválida: webhook rejeitado")
                self._send_json(403, {"error": "assinatura inválida"})
                return
        elif not (simulation_enabled() or os.getenv("META_ALLOW_UNSIGNED") == "1"):
            self._send_json(503, {"error": "META_APP_SECRET não configurado"})
            return
        if error:
            self._send_json(400, {"error": error})
            return
        if channel_mode() == "direct":
            self._send_json(200, {"status": "accepted", **runtime()["channel"].handle(payload)})
            return
        result = whatsapp_cloud.handle_webhook(
            payload,
            lambda text, number, message_type="text": run_turn("meta", text, number, message_type),
        )
        self._send_json(200, result)

    def _read_json(self) -> tuple[dict, str | None]:
        length = int(self.headers.get("Content-Length", "0"))
        self._raw_body = self.rfile.read(length) if length else b""
        body = self._raw_body.decode("utf-8") if self._raw_body else "{}"
        try:
            payload = json.loads(body or "{}")
        except json.JSONDecodeError:
            return {}, "invalid json"
        if not isinstance(payload, dict):
            return {}, "invalid json"
        return payload, None

    def _send_text(self, status_code: int, text: str) -> None:
        body = text.encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status_code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        logger.debug("http %s", format % args)


def run_server(host: str | None = None, port: int | None = None) -> None:
    from app.infrastructure.config.env import load_dotenv

    load_dotenv()
    host = host or os.getenv("HOST", "0.0.0.0")
    port = port or int(os.getenv("PORT", "8001"))
    configure_logging()
    from app.infrastructure.memory.patient_cache import use_sqlite_sessions

    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    use_sqlite_sessions(os.getenv("SESSION_DB") or os.path.join(root, "data", "state", "sessoes.sqlite3"))
    rt = runtime()
    purged = rt["store"].purge(int(attend_mod.settings()["retention_days"]))
    server = ThreadingHTTPServer((host, port), IntentRequestHandler)
    logger.info(
        "serviço no ar em http://%s:%s | canal=%s envio=%s avisos=%s painel=%s | simulação=%s | atendimentos antigos apagados=%s",
        host, port, channel_mode(), "ligado" if rt["sender"] else "desligado (sem META_ACCESS_TOKEN)",
        ",".join(rt["notifier"].channels()), "ligado" if os.getenv("PAINEL_PASSWORD") else "desligado",
        simulation_enabled(), purged,
    )
    server.serve_forever()


if __name__ == "__main__":
    run_server()
