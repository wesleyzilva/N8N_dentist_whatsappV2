"""Gateways de calendário (P4/P5).

Regra de ouro: sem resultado de ferramenta, a secretária não afirma horário nem
cidade da dra. O gateway padrão (`MissingCalendarGateway`) devolve vazio.
`FixtureCalendarGateway` e `ErrorCalendarGateway` existem só para simulação/QA.
O cliente real fica em `google_calendar.py` e é ligado com CALENDAR_MODE=google no .env.
"""

from typing import Any, Dict, List, Optional, Protocol

MODE_MISSING = "missing"
MODE_ERROR = "error"
MODE_FIXTURE = "fixture"
CALENDAR_MODES = (MODE_MISSING, MODE_ERROR, MODE_FIXTURE)


class CalendarGateway(Protocol):
    mode: str

    def freebusy(self, calendar_id: str, time_min: str, time_max: str) -> List[Dict[str, Any]]:
        ...

    def presence_blocks(self, calendar_id: str, at_iso: str) -> Dict[str, Any]:
        ...


class MissingCalendarGateway:
    """Calendário não configurado: nunca devolve horário nem presença."""

    mode = MODE_MISSING

    def freebusy(self, calendar_id: str = "", time_min: str = "", time_max: str = "") -> List[Dict[str, Any]]:
        return []

    def presence_blocks(self, calendar_id: str = "", at_iso: str = "") -> Dict[str, Any]:
        return {}


class ErrorCalendarGateway:
    """Simula ferramenta fora do ar (timeout, OAuth expirado)."""

    mode = MODE_ERROR

    def freebusy(self, calendar_id: str = "", time_min: str = "", time_max: str = "") -> List[Dict[str, Any]]:
        raise RuntimeError("calendar unavailable (simulated)")

    def presence_blocks(self, calendar_id: str = "", at_iso: str = "") -> Dict[str, Any]:
        raise RuntimeError("calendar unavailable (simulated)")


class FixtureCalendarGateway:
    """Resultado fixo e rotulado de teste. Nunca usar como padrão de produção."""

    mode = MODE_FIXTURE

    def __init__(self, city: Optional[str] = "São Carlos"):
        self.city = city

    def freebusy(self, calendar_id: str = "", time_min: str = "", time_max: str = "") -> List[Dict[str, Any]]:
        return [
            {"start": "quinta-feira às 09:00", "end": "quinta-feira às 10:00", "fixture": True},
            {"start": "quinta-feira às 14:30", "end": "quinta-feira às 15:30", "fixture": True},
        ]

    def presence_blocks(self, calendar_id: str = "", at_iso: str = "") -> Dict[str, Any]:
        if not self.city:
            return {}
        return {"city": self.city, "evidence": "fixture"}


def build_calendar_gateway(mode: str = MODE_MISSING, fixture_city: Optional[str] = "São Carlos") -> CalendarGateway:
    if mode == MODE_ERROR:
        return ErrorCalendarGateway()
    if mode == MODE_FIXTURE:
        return FixtureCalendarGateway(city=fixture_city or None)
    return MissingCalendarGateway()


_default_gateway: Optional[CalendarGateway] = None


def default_calendar_gateway() -> CalendarGateway:
    """Gateway do serviço. CALENDAR_MODE=google liga o Google Calendar real;
    sem credenciais completas, cai no Missing (nunca inventa horário)."""
    global _default_gateway
    import os

    if _default_gateway is not None:
        return _default_gateway
    gateway: CalendarGateway = MissingCalendarGateway()
    if os.getenv("CALENDAR_MODE", "missing").lower() == "google":
        from app.infrastructure.mcp.google_calendar import CalendarError, GoogleCalendarGateway

        try:
            gateway = GoogleCalendarGateway.from_env()
        except CalendarError as exc:
            import logging

            logging.getLogger("secretaria").warning("Google Calendar não configurado (%s): usando MissingCalendarGateway", exc)
    _default_gateway = gateway
    return gateway


def reset_default_calendar_gateway() -> None:
    global _default_gateway
    _default_gateway = None
