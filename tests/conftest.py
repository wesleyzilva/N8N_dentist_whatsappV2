"""Isola estado persistente entre testes (opt-out, fila de atendimento, canal, calendário)."""

import pytest

from app.infrastructure.mcp import calendar as calendar_mod
from app.infrastructure.memory import opt_out_store
from app.infrastructure.state import cases as cases_mod


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    for var in ("CALENDAR_MODE", "LLM_MODE", "META_ACCESS_TOKEN", "TELEGRAM_BOT_TOKEN", "STAFF_WHATSAPP", "PAINEL_PASSWORD", "API_TOKEN", "LLM_CLASSIFIER"):
        monkeypatch.delenv(var, raising=False)
    opt_out_store.set_default_opt_out_store(opt_out_store.OptOutStore(tmp_path / "opt_out.sqlite3"))
    cases_mod.set_default_case_store(cases_mod.CaseStore(tmp_path / "cases.sqlite3"))
    calendar_mod.reset_default_calendar_gateway()
    from app.interfaces import attend
    from app.interfaces.http import intent_service

    intent_service.reset_runtime()
    attend.set_notifier(None)
    yield
    intent_service.reset_runtime()
    attend.set_notifier(None)
    opt_out_store.set_default_opt_out_store(None)
    cases_mod.set_default_case_store(None)
    calendar_mod.reset_default_calendar_gateway()
