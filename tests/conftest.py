"""Isola estado persistente entre testes (opt-out em SQLite, gateway de calendário padrão)."""

import pytest

from app.infrastructure.mcp import calendar as calendar_mod
from app.infrastructure.memory import opt_out_store


@pytest.fixture(autouse=True)
def _isolated_state(tmp_path, monkeypatch):
    monkeypatch.delenv("CALENDAR_MODE", raising=False)
    monkeypatch.delenv("LLM_MODE", raising=False)
    opt_out_store.set_default_opt_out_store(opt_out_store.OptOutStore(tmp_path / "opt_out.sqlite3"))
    calendar_mod.reset_default_calendar_gateway()
    yield
    opt_out_store.set_default_opt_out_store(None)
    calendar_mod.reset_default_calendar_gateway()
