"""Fase 3 · Google Calendar real (A4/A5) com HTTP simulado: nunca inventa horário nem cidade."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.domains.secretary.turn import process_turn
from app.infrastructure.mcp import calendar as cal_mod
from app.infrastructure.mcp.google_calendar import (
    CalendarError,
    GoogleCalendarGateway,
    calendar_id_for_unit,
    free_slots,
)
from app.infrastructure.memory.patient_cache import InMemoryPatientCache

TZ = timezone(timedelta(hours=-3))
NOW = datetime(2026, 11, 16, 8, 0, tzinfo=TZ)  # segunda-feira
CLINIC = {
    "timezone": "America/Sao_Paulo",
    "operation_hours": {"start": "08:00", "end": "12:00", "days": ["mon", "tue", "wed", "thu", "fri"]},
    "scheduling": {"slot_minutes": 60, "lookahead_days": 3, "min_notice_hours": 2, "max_slots_offered": 3},
    "units": [
        {"id": "pato-branco", "city": "Pato Branco", "aliases": ["pato branco", "pb"], "google_calendar_id": "pb@group.calendar.google.com"},
        {"id": "sao-carlos", "city": "São Carlos", "aliases": ["sao carlos", "sanca"], "google_calendar_id": "sc@group.calendar.google.com"},
    ],
}


class FakeHttp:
    def __init__(self, busy=None, events=None, fail=False):
        self.busy = busy or []
        self.events = events or {}
        self.fail = fail
        self.calls = []

    def __call__(self, method, url, body, headers):
        self.calls.append((method, url, body))
        if self.fail:
            raise CalendarError("Google indisponível: timeout")
        if "oauth2" in url:
            return {"access_token": "tok", "expires_in": 3600}
        if url.endswith("/freeBusy"):
            req = json.loads(body)
            cid = req["items"][0]["id"]
            return {"calendars": {cid: {"busy": self.busy}}}
        if "/events" in url:
            for cid, items in self.events.items():
                if cid.split("@")[0] in url:
                    return {"items": items}
            return {"items": []}
        raise AssertionError(url)


def gw(http):
    return GoogleCalendarGateway("id", "secret", "refresh", clinic=CLINIC, http=http, now=lambda: NOW)


def test_free_slots_respect_hours_notice_and_busy():
    http = FakeHttp(busy=[{"start": "2026-11-16T10:00:00-03:00", "end": "2026-11-16T11:00:00-03:00"}])
    slots = gw(http).freebusy("pb@group.calendar.google.com")
    # aviso mínimo 2h → começa 10:00; 10-11 ocupado → 11:00 seg, depois 08:00 e 09:00 de terça
    assert [s["start"] for s in slots] == ["seg 16/11 às 11:00", "ter 17/11 às 08:00", "ter 17/11 às 09:00"]
    assert all(s["evidence"] == "google_calendar" for s in slots)
    assert sum(1 for c in http.calls if "oauth2" in c[1]) == 1  # token reaproveitado


def test_no_calendar_id_means_no_query():
    http = FakeHttp()
    assert gw(http).freebusy("") == []
    assert http.calls == []


def test_presence_needs_single_matching_event():
    ev_pb = [{"id": "e1", "summary": "Atendimento Pato Branco", "status": "confirmed"}]
    assert gw(FakeHttp(events={"pb@": ev_pb})).presence_blocks()["city"] == "Pato Branco"
    # evento sem cidade: não afirma
    assert gw(FakeHttp(events={"pb@": [{"id": "x", "summary": "Almoço"}]})).presence_blocks() == {}
    # eventos conflitantes nas duas agendas: não afirma
    ev_sc = [{"id": "e2", "summary": "Clínica", "location": "São Carlos - SP"}]
    assert gw(FakeHttp(events={"pb@": ev_pb, "sc@": ev_sc})).presence_blocks() == {}


def test_errors_propagate_to_turn_as_error_not_invention():
    turn = process_turn("tem horário amanhã?", "5546999990000", calendar=gw(FakeHttp(fail=True)), store=InMemoryPatientCache())
    assert turn["tool_status"]["freebusy"] == "error"
    assert turn["can_assert_facts"] is False
    assert "às" not in turn["reply_text"]


def test_turn_uses_unit_calendar(monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_PATO_BRANCO", "pb@group.calendar.google.com")
    http = FakeHttp()
    turn = process_turn("tem horário essa semana?", "5546999990000", calendar=gw(http), store=InMemoryPatientCache())
    assert turn["availability_evidence"] != "missing"
    assert any("freeBusy" in c[1] for c in http.calls)
    assert "às" in turn["reply_text"]


def test_calendar_id_env_overrides_and_placeholders(monkeypatch):
    monkeypatch.setenv("GOOGLE_CALENDAR_SAO_CARLOS", "REPLACE_CALENDAR_SAO_CARLOS")
    assert calendar_id_for_unit("sao-carlos", CLINIC) == "sc@group.calendar.google.com"
    monkeypatch.setenv("GOOGLE_CALENDAR_SAO_CARLOS", "novo@group.calendar.google.com")
    assert calendar_id_for_unit("sao-carlos", CLINIC) == "novo@group.calendar.google.com"
    assert calendar_id_for_unit(None, CLINIC) == ""


def test_missing_credentials_fall_back_to_missing(monkeypatch):
    monkeypatch.setenv("CALENDAR_MODE", "google")
    for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    cal_mod.reset_default_calendar_gateway()
    try:
        assert cal_mod.default_calendar_gateway().mode == "missing"
    finally:
        cal_mod.reset_default_calendar_gateway()


def test_constructor_requires_credentials():
    with pytest.raises(CalendarError):
        GoogleCalendarGateway("", "", "", clinic=CLINIC)


def test_free_slots_skips_closed_days():
    sunday = datetime(2026, 11, 15, 6, 0, tzinfo=TZ)
    slots = free_slots([], sunday, sunday + timedelta(days=1, hours=4), CLINIC)
    assert slots and all(s["start"].startswith("seg") for s in slots)
