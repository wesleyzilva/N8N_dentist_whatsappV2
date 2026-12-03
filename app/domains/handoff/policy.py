"""O que a equipe precisa fazer depois de cada turno (sem I/O).

Regra: toda resposta que promete uma ação humana ("passei para a equipe", "anotei", "vou verificar")
gera um atendimento na fila. Sem isso a paciente fica esperando uma resposta que nunca vem.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

PRIORITY_ORDER = {"baixa": 0, "normal": 1, "alta": 2, "urgente": 3}

# motivo -> (rótulo para a equipe, prioridade, robô pausa nesta conversa?)
REASONS: Dict[str, tuple] = {
    "emergency": ("Sinal de alerta clínico", "urgente", True),
    "clinical": ("Sintoma / pós-procedimento", "alta", True),
    "human_requested": ("Pediu para falar com uma pessoa", "alta", True),
    "complaint": ("Reclamação", "alta", True),
    "doctor_check": ("Quer falar com a dra agora", "alta", True),
    "message_left": ("Deixou recado", "normal", False),
    "availability_request": ("Pedido de horário", "normal", False),
    "availability_offered": ("Horários oferecidos: confirmar a escolha", "normal", False),
    "reschedule": ("Remarcação", "normal", False),
    "cancellation": ("Cancelamento", "normal", False),
    "confirmation": ("Confirmação ou aviso de atraso", "baixa", False),
    "presence_question": ("Pergunta onde a dra vai estar", "normal", False),
    "own_appointment": ("Dúvida sobre consulta marcada", "normal", True),
    "unanswered": ("Dúvida: o robô não tinha resposta segura", "normal", True),
    "media": ("Mandou áudio, foto ou arquivo", "normal", True),
    "money": ("Pergunta sobre valores, pagamento ou convênio", "normal", True),
}


@dataclass
class Action:
    reason: str
    label: str
    priority: str
    pause_bot: bool


def higher(a: Optional[str], b: Optional[str]) -> str:
    a, b = a or "baixa", b or "baixa"
    return a if PRIORITY_ORDER.get(a, 0) >= PRIORITY_ORDER.get(b, 0) else b


def _make(reason: str) -> Action:
    label, priority, pause = REASONS[reason]
    return Action(reason=reason, label=label, priority=priority, pause_bot=pause)


def action_for(turn: Dict[str, Any]) -> Optional[Action]:
    """Traduz o turno (handoff/escalation/fallback) em um item da fila, ou None."""
    escalation = turn.get("escalation") or {}
    handoff = turn.get("handoff") or {}
    if escalation.get("needed"):
        reason = escalation.get("reason") or "clinical"
        if reason == "clinical" and escalation.get("urgency") == "emergency":
            return _make("emergency")
        if reason == "uncertain":
            detail = escalation.get("detail")
            return _make(detail if detail in ("media", "own_appointment") else "unanswered")
        if reason in REASONS:
            return _make(reason)
        return _make("human_requested")
    mode = handoff.get("mode")
    if mode == "task":
        reason = handoff.get("reason")
        if reason in REASONS:
            return _make(reason)
    return None


def is_open(now: datetime, clinic: Dict[str, Any]) -> bool:
    """Horário de funcionamento de config/clinic.json (operation_hours)."""
    hours = clinic.get("operation_hours") or {}
    days = hours.get("days") or ["mon", "tue", "wed", "thu", "fri", "sat"]
    key = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][now.weekday()]
    if key not in days:
        return False
    start = hours.get("start", "08:00")
    end = hours.get("end", "20:00")
    return start <= now.strftime("%H:%M") < end


def takeover_until(now_ts: float, hours: float) -> float:
    return now_ts + timedelta(hours=hours).total_seconds()
