"""Cliente real do Google Calendar (Fase 3 · P4/P5), só leitura, sem SDK.

- Disponibilidade: freeBusy do calendário da unidade, recortado pelo horário de
  funcionamento (config/clinic.json → operation_hours e scheduling).
- Presença da dra: evento que cobre "agora" e cita a cidade da unidade no título
  ou no local. Sem evento claro (ou eventos com cidades diferentes) = sem evidência.
- Qualquer falha levanta exceção: o turno transforma em "error" e não inventa nada.

Credenciais (OAuth de app Desktop, escopo calendar.readonly) vêm do .env:
GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN.
Para obter o refresh token: python -m scripts.google_oauth
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.infrastructure.config.config_loader import load_clinic

MODE_GOOGLE = "google"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"
SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
_WEEKDAYS = ["seg", "ter", "qua", "qui", "sex", "sáb", "dom"]
_DAY_KEYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

HttpFn = Callable[[str, str, Optional[bytes], Dict[str, str]], Dict[str, Any]]


class CalendarError(RuntimeError):
    pass


def clinic_tz(clinic: Optional[dict] = None):
    name = (clinic or load_clinic()).get("timezone", "America/Sao_Paulo")
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(name)
    except Exception:  # Windows sem tzdata: Brasil sem horário de verão desde 2019
        return timezone(timedelta(hours=-3), "BRT")


def _placeholder(value: str) -> bool:
    return not value or value.startswith("REPLACE") or value == "TO_BE_CONFIRMED"


def calendar_id_for_unit(unit_id: Optional[str], clinic: Optional[dict] = None) -> str:
    """GOOGLE_CALENDAR_<UNIDADE> no .env vence o config/clinic.json (card A4)."""
    if not unit_id:
        return ""
    env = os.getenv("GOOGLE_CALENDAR_" + unit_id.upper().replace("-", "_"), "")
    if not _placeholder(env):
        return env
    for unit in (clinic or load_clinic()).get("units", []):
        if unit.get("id") == unit_id and not _placeholder(unit.get("google_calendar_id", "")):
            return unit["google_calendar_id"]
    return ""


def _default_http(method: str, url: str, body: Optional[bytes], headers: Dict[str, str], timeout: float = 8.0) -> Dict[str, Any]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raise CalendarError(f"Google HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise CalendarError(f"Google indisponível: {exc}") from exc


def _parse_dt(value: Dict[str, str], tz) -> datetime:
    if "dateTime" in value:
        return datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00")).astimezone(tz)
    return datetime.combine(date.fromisoformat(value["date"]), datetime.min.time(), tz)


def _fold(text: str) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn")


def format_slot(start: datetime) -> str:
    return f"{_WEEKDAYS[start.weekday()]} {start:%d/%m} às {start:%H:%M}"


def free_slots(
    busy: List[Tuple[datetime, datetime]],
    window_start: datetime,
    window_end: datetime,
    clinic: dict,
) -> List[Dict[str, Any]]:
    """Fatia o horário de funcionamento em slots e tira os ocupados."""
    hours = clinic.get("operation_hours", {})
    sched = clinic.get("scheduling", {})
    minutes = int(sched.get("slot_minutes", 60))
    limit = int(sched.get("max_slots_offered", 3))
    open_h, open_m = map(int, hours.get("start", "08:00").split(":"))
    close_h, close_m = map(int, hours.get("end", "20:00").split(":"))
    days = set(hours.get("days", _DAY_KEYS[:6]))
    tz = window_start.tzinfo
    out: List[Dict[str, Any]] = []
    day = window_start.date()
    while day <= window_end.date() and len(out) < limit:
        if _DAY_KEYS[day.weekday()] in days:
            cur = datetime.combine(day, datetime.min.time(), tz).replace(hour=open_h, minute=open_m)
            close = cur.replace(hour=close_h, minute=close_m)
            while cur + timedelta(minutes=minutes) <= close and len(out) < limit:
                end = cur + timedelta(minutes=minutes)
                if cur >= window_start and end <= window_end and not any(b0 < end and cur < b1 for b0, b1 in busy):
                    out.append({"start": format_slot(cur), "start_iso": cur.isoformat(), "end_iso": end.isoformat(), "evidence": "google_calendar"})
                cur = end
        day += timedelta(days=1)
    return out


class GoogleCalendarGateway:
    mode = MODE_GOOGLE

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        refresh_token: str,
        clinic: Optional[dict] = None,
        http: Optional[HttpFn] = None,
        now: Optional[Callable[[], datetime]] = None,
    ):
        if not (client_id and client_secret and refresh_token):
            raise CalendarError("faltam GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET ou GOOGLE_REFRESH_TOKEN")
        self.client_id = client_id
        self.client_secret = client_secret
        self.refresh_token = refresh_token
        self.clinic = clinic or load_clinic()
        self.tz = clinic_tz(self.clinic)
        self._http = http or _default_http
        self._now = now or (lambda: datetime.now(self.tz))
        self._token: Optional[str] = None
        self._token_exp = 0.0
        self._lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "GoogleCalendarGateway":
        return cls(
            os.getenv("GOOGLE_CLIENT_ID", ""),
            os.getenv("GOOGLE_CLIENT_SECRET", ""),
            os.getenv("GOOGLE_REFRESH_TOKEN", ""),
        )

    # --- auth
    def _access_token(self) -> str:
        with self._lock:
            if self._token and time.time() < self._token_exp - 60:
                return self._token
            body = urllib.parse.urlencode(
                {"client_id": self.client_id, "client_secret": self.client_secret, "refresh_token": self.refresh_token, "grant_type": "refresh_token"}
            ).encode()
            data = self._http("POST", TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded"})
            if "access_token" not in data:
                raise CalendarError("Google não devolveu access_token (refresh token revogado?)")
            self._token = data["access_token"]
            self._token_exp = time.time() + int(data.get("expires_in", 3600))
            return self._token

    def _api(self, method: str, path: str, body: Optional[dict] = None, query: Optional[dict] = None) -> Dict[str, Any]:
        url = f"{API}{path}" + (f"?{urllib.parse.urlencode(query)}" if query else "")
        headers = {"Authorization": f"Bearer {self._access_token()}", "Content-Type": "application/json"}
        return self._http(method, url, json.dumps(body).encode() if body is not None else None, headers)

    def _unit_calendars(self) -> List[Tuple[dict, str]]:
        out = []
        for unit in self.clinic.get("units", []):
            cal = calendar_id_for_unit(unit.get("id"), self.clinic)
            if cal:
                out.append((unit, cal))
        return out

    # --- protocolo CalendarGateway
    def freebusy(self, calendar_id: str = "", time_min: str = "", time_max: str = "") -> List[Dict[str, Any]]:
        if not calendar_id:
            return []  # sem unidade definida não há agenda para consultar
        sched = self.clinic.get("scheduling", {})
        now = self._now()
        start = datetime.fromisoformat(time_min) if time_min else now + timedelta(hours=float(sched.get("min_notice_hours", 2)))
        end = datetime.fromisoformat(time_max) if time_max else now + timedelta(days=int(sched.get("lookahead_days", 7)))
        data = self._api(
            "POST",
            "/freeBusy",
            {"timeMin": start.isoformat(), "timeMax": end.isoformat(), "timeZone": str(self.tz), "items": [{"id": calendar_id}]},
        )
        cal = (data.get("calendars") or {}).get(calendar_id) or {}
        if cal.get("errors"):
            raise CalendarError(f"freeBusy com erro: {cal['errors']}")
        busy = [(_parse_dt({"dateTime": b["start"]}, self.tz), _parse_dt({"dateTime": b["end"]}, self.tz)) for b in cal.get("busy", [])]
        return free_slots(busy, start, end, self.clinic)

    def presence_blocks(self, calendar_id: str = "", at_iso: str = "") -> Dict[str, Any]:
        at = datetime.fromisoformat(at_iso) if at_iso else self._now()
        targets = [(u, c) for u, c in self._unit_calendars() if not calendar_id or c == calendar_id]
        cities = {}
        for _unit, cal in dict((c, (u, c)) for u, c in targets).values():
            data = self._api(
                "GET",
                f"/calendars/{urllib.parse.quote(cal, safe='')}/events",
                query={"timeMin": at.isoformat(), "timeMax": (at + timedelta(minutes=1)).isoformat(), "singleEvents": "true", "maxResults": "20"},
            )
            for ev in data.get("items", []):
                if ev.get("status") == "cancelled" or ev.get("transparency") == "transparent":
                    continue
                text = _fold(f"{ev.get('summary', '')} {ev.get('location', '')}")
                for unit in self.clinic.get("units", []):
                    names = [unit.get("city", "")] + unit.get("aliases", [])
                    if any(len(n) > 2 and _fold(n) in text for n in names):
                        cities[unit["city"]] = ev.get("id")
        if len(cities) != 1:
            return {}  # nenhum evento ou eventos conflitantes: não afirma
        city, event_id = next(iter(cities.items()))
        return {"city": city, "evidence": "google_calendar", "event_id": event_id}
