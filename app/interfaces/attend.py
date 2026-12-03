"""Atendimento de uma mensagem real de paciente (canal Meta): pausa, turno, fila e avisos.

Ordem:
1. Conversa pausada (a equipe assumiu, ou o paciente pediu pessoa / teve sintoma): o robô não
   responde. Registra a mensagem no atendimento e avisa a equipe de novo se fizer tempo. Sinal de
   alerta clínico sempre gera aviso urgente e a orientação de emergência (no máximo a cada 30 min).
2. Senão, roda o turno normal (regras + grounding + voz, e o LLM se estiver ligado).
3. Se o turno promete ação humana, abre/atualiza o atendimento e avisa a equipe.
4. Fora do horário, a resposta avisa que a equipe responde quando o consultório abrir.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, Optional

from app.domains.appointments.intent_classifier import is_emergency_text
from app.domains.handoff.policy import REASONS, Action, action_for, is_open
from app.domains.llm.writer import apply_llm
from app.domains.secretary.turn import apply_brand, process_turn
from app.infrastructure.config.config_loader import load_clinic, load_json, load_voice
from app.infrastructure.mcp.calendar import default_calendar_gateway
from app.infrastructure.mcp.google_calendar import clinic_tz
from app.infrastructure.state.cases import CaseStore, default_case_store

_DEFAULTS = {
    "takeover_hours": 6,
    "human_reply_pause_hours": 8,
    "notify_repeat_minutes": 10,
    "paused_ack_after_minutes": 30,
    "emergency_repeat_minutes": 30,
    "retention_days": 90,
    "aggregate_seconds": 6,
    "aggregate_max_seconds": 20,
    "after_hours_note": True,
}
_notifier = None


def settings() -> Dict[str, Any]:
    try:
        cfg = load_json("atendimento.json")
    except FileNotFoundError:
        cfg = {}
    return {**_DEFAULTS, **{k: v for k, v in cfg.items() if k in _DEFAULTS}}


def set_notifier(notifier: Any) -> None:
    global _notifier
    _notifier = notifier


def get_notifier() -> Any:
    global _notifier
    if _notifier is None:
        from app.infrastructure.notify.notifier import Notifier

        _notifier = Notifier.from_env()
    return _notifier


def _action(reason: str) -> Action:
    label, priority, pause = REASONS[reason]
    return Action(reason=reason, label=label, priority=priority, pause_bot=pause)


def _patient_text(message: str, message_type: str, media_id: Optional[str] = None) -> str:
    if message_type == "text":
        return message
    marker = f"[{message_type}]"
    return f"{marker} media_id={media_id}" if media_id else marker


def _quiet_turn(reply: str, why: str, case: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "intent": "HUMAN_TAKEOVER",
        "confidence": "high",
        "reply_text": reply,
        "can_assert_facts": False,
        "escalation": {"needed": False, "reason": None},
        "allowed_claims": {"allowed": [], "blocked": [], "can_assert_facts": False},
        "next": "silent" if not reply else "respond",
        "session": {},
        "case": {"id": case["id"], "priority": case["priority"]} if case else None,
        "trace": [{"step": "pausa", "result": "equipe no atendimento", "why": why}],
    }


def attend(
    message: str,
    number: str,
    *,
    name: Optional[str] = None,
    message_type: str = "text",
    phone_number_id: Optional[str] = None,
    media_id: Optional[str] = None,
    has_media: bool = False,
    calendar: Any = None,
    store: Optional[CaseStore] = None,
    notifier: Any = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    cfg = settings()
    store = store or default_case_store()
    notifier = notifier or get_notifier()
    ts = now or time.time()
    templates = load_voice().get("templates", {})
    text_for_case = _patient_text(message, message_type, media_id)

    # 1) Conversa com a equipe: o robô fica quieto.
    if store.paused(number, now=ts):
        case = store.open_case(number)
        by = store.paused_by(number, now=ts) or ""
        emergency = message_type == "text" and is_emergency_text(message)
        if emergency:
            case = store.record(number, _action("emergency"), name=name, patient_text=text_for_case, phone_number_id=phone_number_id, now=ts)
            last_alert = store.last_event_at(case["id"], "robo", "emergency")
            notifier.notify(case, REASONS["emergency"][0], text=message)
            store.mark_notified(case["id"], case["priority"], now=ts)
            reply = ""
            if ts - last_alert > cfg["emergency_repeat_minutes"] * 60:
                reply = apply_brand(templates.get("clinical_urgent", ""))
                store.add_event(case["id"], "robo", reply, "emergency", now=ts)
            return _quiet_turn(reply, "sinal de alerta durante atendimento humano: aviso urgente", case)
        if case:
            last_out = case.get("last_outbound_at") or 0
            store.add_event(case["id"], "paciente", text_for_case, "takeover", now=ts)
            if not by.startswith("app") and ts - (case.get("notified_at") or 0) > cfg["notify_repeat_minutes"] * 60:
                notifier.notify(case, "Nova mensagem enquanto aguarda a equipe", text=message)
                store.mark_notified(case["id"], case["priority"], now=ts)
            reply = ""
            if not by.startswith("app") and ts - last_out > cfg["paused_ack_after_minutes"] * 60:
                reply = templates.get("paused_ack", "")
                store.add_event(case["id"], "robo", reply, "takeover", now=ts)
            return _quiet_turn(reply, "conversa pausada: a equipe responde", case)
        return _quiet_turn("", "a equipe está respondendo pelo app", None)

    # 2) Turno normal.
    turn = process_turn(message, number, calendar=calendar or default_calendar_gateway(), message_type=message_type)
    if message_type == "text":
        turn = apply_llm(turn, message)

    # 3) Fila: toda promessa de ação humana vira atendimento.
    action = action_for(turn)
    if action is None and has_media:
        action = _action("media")
    reply = turn.get("reply_text") or ""
    if action is not None:
        if cfg["after_hours_note"] and action.reason != "emergency" and reply:
            local = datetime.fromtimestamp(ts, clinic_tz())
            if not is_open(local, load_clinic()):
                reply = f"{reply} {templates.get('after_hours', '')}".strip()
                turn["reply_text"] = reply
                turn.setdefault("trace", []).append({"step": "horário", "result": "fechado", "why": "avisa que a equipe responde quando abrir"})
        case = store.record(number, action, name=name, patient_text=text_for_case, bot_text=reply, phone_number_id=phone_number_id, now=ts)
        if action.pause_bot:
            store.pause(number, until=ts + cfg["takeover_hours"] * 3600, by=f"robo:{action.reason}")
        due = ts - (case.get("notified_at") or 0) > cfg["notify_repeat_minutes"] * 60
        if case["_created"] or case["_raised"] or due:
            notifier.notify(case, action.label, text=message if message_type == "text" else None)
            store.mark_notified(case["id"], case["priority"], now=ts)
        turn["case"] = {"id": case["id"], "priority": case["priority"], "reason": action.reason, "created": case["_created"]}
    else:
        case = store.open_case(number)
        if case:  # conversa continua num atendimento aberto: guarda o contexto para a equipe
            store.add_event(case["id"], "paciente", text_for_case, turn.get("intent") or "", now=ts)
            if reply:
                store.add_event(case["id"], "robo", reply, turn.get("intent") or "", now=ts + 0.001)
    return turn


def on_business_echo(number: str, text: str, store: Optional[CaseStore] = None, now: Optional[float] = None) -> None:
    """Coexistência: alguém da equipe respondeu pelo app WhatsApp Business. O robô se cala."""
    store = store or default_case_store()
    ts = now or time.time()
    store.pause(number, until=ts + settings()["human_reply_pause_hours"] * 3600, by="app")
    case = store.open_case(number)
    if case:
        store.add_event(case["id"], "equipe", text or "[mensagem pelo app]", "app", now=ts)
        if case["status"] == "aberto":
            store.set_status(case["id"], "em_atendimento", by="app")
