"""Respostas aprovadas pela dra (config/faq.json).

Regra de grounding: a resposta é um fato de config, aprovado por quem responde pela clínica.
Só vale entrada com "approved": true e sem marcador <<preencher>>. Assunto clínico nunca passa
por aqui (o turno escala antes).
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.domains.appointments.intent_classifier import fold
from app.infrastructure.config.config_loader import load_json

PLACEHOLDER = "<<"


def _entries() -> List[Dict[str, Any]]:
    try:
        return load_json("faq.json").get("entries", [])
    except FileNotFoundError:
        return []


def usable(entry: Dict[str, Any]) -> bool:
    """Aprovada, preenchida e sem valores (regra: o robô não fala de dinheiro, nem por FAQ)."""
    from app.domains.appointments.intent_classifier import is_money_topic

    answer = str(entry.get("answer") or "")
    if not entry.get("approved") or not answer.strip() or PLACEHOLDER in answer:
        return False
    return not is_money_topic(answer) and not any(is_money_topic(t) for t in entry.get("triggers") or [])


def _matches(text: str, trigger: str) -> bool:
    trig = fold(trigger)
    if not trig:
        return False
    return re.search(rf"(?<!\w){re.escape(trig)}(?!\w)", text) is not None


def match(message: str, entries: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """Entrada aprovada cujo gatilho mais longo aparece na mensagem (ou None)."""
    text = fold(message)
    if not text:
        return None
    best: Optional[Dict[str, Any]] = None
    best_len = 0
    for entry in entries if entries is not None else _entries():
        if not usable(entry):
            continue
        for trigger in entry.get("triggers") or []:
            if _matches(text, trigger) and len(trigger) > best_len:
                best, best_len = entry, len(trigger)
    return best


def pending_review(entries: Optional[List[Dict[str, Any]]] = None) -> List[str]:
    """Ids que ainda precisam da dra (para o doctor e o painel)."""
    return [e.get("id", "?") for e in (entries if entries is not None else _entries()) if not usable(e)]
