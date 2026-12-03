"""Canal direto da WhatsApp Cloud API (sem n8n no caminho da mensagem).

Por quê: a Meta espera 200 rápido e reenvia por até 7 dias se não receber; a assinatura
X-Hub-Signature-256 só confere com o corpo original; e paciente escreve em rajada
("oi" / "tudo bem?" / "queria marcar"). Então:

1. O webhook confere a assinatura, deduplica (SQLite), marca como lida + "digitando..." e
   responde 200 na hora.
2. As mensagens da mesma pessoa esperam `aggregate_seconds` de silêncio (no máximo
   `aggregate_max_seconds`) e viram um turno só: uma resposta, não três.
3. O turno roda em segundo plano (pausa, fila, avisos) e a resposta sai pela Graph API.
4. Eco do app (coexistência) pausa o robô naquela conversa.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from app.infrastructure.meta.sender import MetaSendError
from app.infrastructure.state.cases import CaseStore, number_key
from app.interfaces.meta.whatsapp_cloud import parse_inbound

logger = logging.getLogger("secretaria")
TurnFn = Callable[..., Dict[str, Any]]


class MetaChannel:
    def __init__(
        self,
        turn_fn: TurnFn,
        store: CaseStore,
        sender: Any = None,
        aggregate_seconds: float = 6.0,
        aggregate_max_seconds: float = 20.0,
        echo_fn: Optional[Callable[[str, str], None]] = None,
        timer_factory: Callable[..., Any] = threading.Timer,
        mark_read_async: bool = True,
    ):
        self.turn_fn = turn_fn
        self.store = store
        self.sender = sender
        self.aggregate_seconds = aggregate_seconds
        self.aggregate_max_seconds = aggregate_max_seconds
        self.echo_fn = echo_fn
        self._timer_factory = timer_factory
        self._mark_read_async = mark_read_async
        self._lock = threading.Lock()
        self._pending: Dict[str, Dict[str, Any]] = {}
        self._number_locks: Dict[str, threading.Lock] = {}
        self.sent: List[Dict[str, Any]] = []  # últimas respostas (diagnóstico e testes)

    # ---------- entrada (thread do HTTP: precisa ser rápida)
    def handle(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        parsed = parse_inbound(payload)
        accepted, duplicates = 0, []
        for echo in parsed["echoes"]:
            if echo.get("to") and self.echo_fn:
                try:
                    self.echo_fn(echo["to"], echo.get("text") or "")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[meta] eco do app não registrado: %s", exc)
        for message in parsed["messages"]:
            if not message.get("from"):
                continue
            if not self.store.first_time(message.get("message_id")):
                duplicates.append(message.get("message_id"))
                continue
            accepted += 1
            self._mark_read(message)
            self._buffer(message)
        for status in parsed["statuses"]:
            if status.get("status") == "failed":
                errors = status.get("errors") or [{}]
                logger.warning("[meta] mensagem não entregue (%s): %s", errors[0].get("code"), errors[0].get("title"))
        return {"accepted": accepted, "duplicates": duplicates, "echoes": len(parsed["echoes"]), "statuses": len(parsed["statuses"])}

    def _mark_read(self, message: Dict[str, Any]) -> None:
        if not self.sender or not message.get("message_id"):
            return

        def run() -> None:
            self.sender.mark_read(message["message_id"], typing=True, phone_number_id=message.get("phone_number_id"))

        if self._mark_read_async:
            threading.Thread(target=run, daemon=True).start()
        else:
            run()

    def _buffer(self, message: Dict[str, Any]) -> None:
        key = number_key(message["from"])
        now = time.monotonic()
        with self._lock:
            buf = self._pending.get(key)
            if buf is None:
                buf = self._pending[key] = {"messages": [], "first": now, "timer": None}
            buf["messages"].append(message)
            if buf["timer"] is not None:
                buf["timer"].cancel()
            delay = max(0.0, min(self.aggregate_seconds, self.aggregate_max_seconds - (now - buf["first"])))
            timer = self._timer_factory(delay, self._flush, args=(key,))
            timer.daemon = True
            buf["timer"] = timer
            timer.start()

    # ---------- processamento (segundo plano)
    def _flush(self, key: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            buf = self._pending.pop(key, None)
            lock = self._number_locks.setdefault(key, threading.Lock())
        if not buf:
            return None
        with lock:
            return self._process(buf["messages"])

    def flush_all(self) -> List[Dict[str, Any]]:
        """Processa já o que estiver esperando (testes e desligamento)."""
        with self._lock:
            keys = list(self._pending)
            for key in keys:
                timer = self._pending[key].get("timer")
                if timer is not None:
                    timer.cancel()
        return [r for r in (self._flush(k) for k in keys) if r]

    def _process(self, messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        first, last = messages[0], messages[-1]
        number = last["from"]
        texts = [m.get("text") or m.get("caption") for m in messages if (m.get("text") or m.get("caption"))]
        media = [m for m in messages if m.get("media_id") or (m.get("type") not in ("text", "interactive", "button") and not m.get("text"))]
        if texts:
            message, message_type = "\n".join(t.strip() for t in texts if t and t.strip()), "text"
        else:
            message, message_type = "", (media[0].get("type") if media else first.get("type") or "unsupported")
        media_id = next((m.get("media_id") for m in media if m.get("media_id")), None)
        try:
            turn = self.turn_fn(
                "meta",
                message,
                number,
                message_type,
                name=last.get("name"),
                phone_number_id=last.get("phone_number_id"),
                media_id=media_id,
                has_media=bool(media),
            )
        except Exception as exc:  # noqa: BLE001 - nunca derruba o canal
            logger.exception("[meta] turno falhou: %s", exc)
            return {"to": number, "error": str(exc)}
        reply = turn.get("reply_text") or ""
        result = {"to": number, "reply": reply, "intent": turn.get("intent"), "batched": len(messages), "message_id": None}
        if reply and self.sender:
            try:
                result["message_id"] = self.sender.send_text(number, reply, reply_to=last.get("message_id") if len(messages) > 1 else None,
                                                             phone_number_id=last.get("phone_number_id"))
            except MetaSendError as exc:
                result["error"] = str(exc)
                logger.warning("[meta] resposta não enviada para a conversa (%s): %s", exc.code, exc)
                case = self.store.open_case(number)
                if case:
                    self.store.add_event(case["id"], "sistema", f"falha ao enviar resposta: {exc}", "erro_envio")
        elif reply:
            logger.warning("[meta] sem META_ACCESS_TOKEN: resposta não enviada (modo teste)")
        self.sent.append(result)
        del self.sent[:-50]
        return result
