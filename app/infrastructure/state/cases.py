"""Fila de atendimento humano, pausa do robô por conversa e deduplicação de webhook (SQLite).

Um "atendimento" é uma conversa que precisa de alguém da equipe. Fica aberto até a equipe
marcar como resolvido no painel. Enquanto a conversa estiver pausada (a equipe assumiu, ou o
paciente pediu uma pessoa / teve sintoma), o robô não responde: só registra e avisa.

LGPD: aqui ficam número, nome do perfil e o texto das mensagens do atendimento, porque a equipe
precisa deles para responder. Ficam só na máquina da clínica (data/state, fora do git) e são
apagados `retention_days` depois de resolvidos.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.domains.handoff.policy import PRIORITY_ORDER, Action, higher
from app.infrastructure.config.config_loader import _config_dir

OPEN_STATUSES = ("aberto", "em_atendimento")


def number_key(number: str) -> str:
    """Chave estável do número no Brasil: sem o 9º dígito do celular.

    O WhatsApp às vezes entrega o mesmo celular como 55 46 9 9911-2233 (13 dígitos)
    e às vezes como 55 46 9911-2233 (12). Sem normalizar, o eco do app não casa com a conversa.
    """
    digits = "".join(ch for ch in (number or "") if ch.isdigit())
    if digits.startswith("55") and len(digits) == 13 and digits[4] == "9":
        return digits[:4] + digits[5:]
    return digits


class CaseStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._conn() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS cases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    number TEXT NOT NULL,
                    number_key TEXT NOT NULL,
                    name TEXT,
                    status TEXT NOT NULL DEFAULT 'aberto',
                    priority TEXT NOT NULL DEFAULT 'normal',
                    reasons TEXT NOT NULL DEFAULT '[]',
                    phone_number_id TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_patient_at REAL,
                    last_outbound_at REAL,
                    notified_at REAL DEFAULT 0,
                    notified_priority TEXT,
                    assigned TEXT,
                    resolved_at REAL
                );
                CREATE INDEX IF NOT EXISTS ix_cases_key ON cases(number_key, status);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    case_id INTEGER NOT NULL,
                    at REAL NOT NULL,
                    who TEXT NOT NULL,
                    kind TEXT,
                    text TEXT
                );
                CREATE INDEX IF NOT EXISTS ix_events_case ON events(case_id, at);
                CREATE TABLE IF NOT EXISTS takeover (
                    number_key TEXT PRIMARY KEY,
                    until REAL NOT NULL,
                    by TEXT
                );
                CREATE TABLE IF NOT EXISTS processed (
                    message_id TEXT PRIMARY KEY,
                    at REAL NOT NULL
                );
                """
            )

    def _conn(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=10, check_same_thread=False)
        con.row_factory = sqlite3.Row
        return con

    # ---------- dedup de webhook (a Meta reenvia por até 7 dias)
    def first_time(self, message_id: Optional[str]) -> bool:
        if not message_id:
            return True
        with self._lock, self._conn() as con:
            try:
                con.execute("INSERT INTO processed VALUES (?, ?)", (message_id, time.time()))
                return True
            except sqlite3.IntegrityError:
                return False

    # ---------- pausa do robô
    def pause(self, number: str, until: float, by: str = "equipe") -> None:
        with self._lock, self._conn() as con:
            con.execute(
                "INSERT INTO takeover VALUES (?, ?, ?) ON CONFLICT(number_key) DO UPDATE SET until=MAX(until, excluded.until), by=excluded.by",
                (number_key(number), until, by),
            )

    def resume(self, number: str) -> None:
        with self._lock, self._conn() as con:
            con.execute("DELETE FROM takeover WHERE number_key = ?", (number_key(number),))

    def paused(self, number: str, now: Optional[float] = None) -> bool:
        now = now or time.time()
        with self._lock, self._conn() as con:
            row = con.execute("SELECT until FROM takeover WHERE number_key = ?", (number_key(number),)).fetchone()
        return bool(row and row["until"] > now)

    def paused_by(self, number: str, now: Optional[float] = None) -> Optional[str]:
        with self._lock, self._conn() as con:
            row = con.execute("SELECT until, by FROM takeover WHERE number_key = ?", (number_key(number),)).fetchone()
        return row["by"] if row and row["until"] > (now or time.time()) else None

    # ---------- atendimentos
    def open_case(self, number: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as con:
            row = con.execute(
                f"SELECT * FROM cases WHERE number_key = ? AND status IN {OPEN_STATUSES} ORDER BY id DESC LIMIT 1",
                (number_key(number),),
            ).fetchone()
        return _case(row) if row else None

    def record(
        self,
        number: str,
        action: Action,
        *,
        name: Optional[str] = None,
        patient_text: Optional[str] = None,
        bot_text: Optional[str] = None,
        phone_number_id: Optional[str] = None,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Abre (ou atualiza) o atendimento da conversa. Devolve o caso com `_created` e `_raised`."""
        now = now or time.time()
        with self._lock, self._conn() as con:
            row = con.execute(
                f"SELECT * FROM cases WHERE number_key = ? AND status IN {OPEN_STATUSES} ORDER BY id DESC LIMIT 1",
                (number_key(number),),
            ).fetchone()
            created = row is None
            if created:
                cur = con.execute(
                    "INSERT INTO cases (number, number_key, name, priority, reasons, phone_number_id, created_at, updated_at, last_patient_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (number, number_key(number), name, action.priority, json.dumps([action.reason]), phone_number_id, now, now, now),
                )
                case_id = cur.lastrowid
                raised = True
            else:
                case_id = row["id"]
                reasons = json.loads(row["reasons"] or "[]")
                if action.reason not in reasons:
                    reasons.append(action.reason)
                priority = higher(row["priority"], action.priority)
                raised = PRIORITY_ORDER[priority] > PRIORITY_ORDER.get(row["priority"], 0)
                con.execute(
                    "UPDATE cases SET priority=?, reasons=?, name=COALESCE(?, name), phone_number_id=COALESCE(?, phone_number_id),"
                    " updated_at=?, last_patient_at=? WHERE id=?",
                    (priority, json.dumps(reasons), name, phone_number_id, now, now, case_id),
                )
            if patient_text:
                con.execute("INSERT INTO events (case_id, at, who, kind, text) VALUES (?, ?, 'paciente', ?, ?)", (case_id, now, action.reason, patient_text))
            if bot_text:
                con.execute("INSERT INTO events (case_id, at, who, kind, text) VALUES (?, ?, 'robo', ?, ?)", (case_id, now + 0.001, action.reason, bot_text))
                con.execute("UPDATE cases SET last_outbound_at=? WHERE id=?", (now, case_id))
            out = _case(con.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone())
        out["_created"] = created
        out["_raised"] = raised
        return out

    def add_event(self, case_id: int, who: str, text: str, kind: str = "", now: Optional[float] = None) -> None:
        now = now or time.time()
        with self._lock, self._conn() as con:
            con.execute("INSERT INTO events (case_id, at, who, kind, text) VALUES (?, ?, ?, ?, ?)", (case_id, now, who, kind, text))
            field = "last_patient_at" if who == "paciente" else "last_outbound_at"
            con.execute(f"UPDATE cases SET updated_at=?, {field}=? WHERE id=?", (now, now, case_id))

    def last_event_at(self, case_id: int, who: str, kind: str) -> float:
        with self._lock, self._conn() as con:
            row = con.execute("SELECT MAX(at) m FROM events WHERE case_id=? AND who=? AND kind=?", (case_id, who, kind)).fetchone()
        return float(row["m"] or 0)

    def mark_notified(self, case_id: int, priority: str, now: Optional[float] = None) -> None:
        with self._lock, self._conn() as con:
            con.execute("UPDATE cases SET notified_at=?, notified_priority=? WHERE id=?", (now or time.time(), priority, case_id))

    def set_status(self, case_id: int, status: str, by: Optional[str] = None) -> Optional[Dict[str, Any]]:
        if status not in ("aberto", "em_atendimento", "resolvido"):
            raise ValueError(status)
        now = time.time()
        with self._lock, self._conn() as con:
            con.execute(
                "UPDATE cases SET status=?, assigned=COALESCE(?, assigned), updated_at=?, resolved_at=? WHERE id=?",
                (status, by, now, now if status == "resolvido" else None, case_id),
            )
            row = con.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            if row:
                con.execute(
                    "INSERT INTO events (case_id, at, who, kind, text) VALUES (?, ?, 'sistema', 'status', ?)",
                    (case_id, now, f"{status}" + (f" por {by}" if by else "")),
                )
        return _case(row) if row else None

    def get(self, case_id: int, with_events: bool = True) -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as con:
            row = con.execute("SELECT * FROM cases WHERE id=?", (case_id,)).fetchone()
            if not row:
                return None
            case = _case(row)
            if with_events:
                case["events"] = [dict(e) for e in con.execute("SELECT at, who, kind, text FROM events WHERE case_id=? ORDER BY at", (case_id,))]
        case["paused"] = self.paused(case["number"])
        return case

    def list(self, status: str = "open", limit: int = 100) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as con:
            if status == "open":
                rows = con.execute(f"SELECT * FROM cases WHERE status IN {OPEN_STATUSES} ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = con.execute("SELECT * FROM cases WHERE status = ? ORDER BY updated_at DESC LIMIT ?", (status, limit)).fetchall()
            cases = []
            for row in rows:
                case = _case(row)
                last = con.execute(
                    "SELECT at, who, text FROM events WHERE case_id=? AND who != 'sistema' ORDER BY at DESC LIMIT 3", (row["id"],)
                ).fetchall()
                case["recent"] = [dict(e) for e in reversed(last)]
                cases.append(case)
        for case in cases:
            case["paused"] = self.paused(case["number"])
        cases.sort(key=lambda c: (-PRIORITY_ORDER.get(c["priority"], 0), -(c["updated_at"] or 0)))
        return cases

    def counts(self) -> Dict[str, int]:
        with self._lock, self._conn() as con:
            rows = con.execute("SELECT status, COUNT(*) n FROM cases GROUP BY status").fetchall()
        return {r["status"]: r["n"] for r in rows}

    def purge(self, retention_days: int) -> int:
        """Apaga atendimentos resolvidos há mais de N dias (e seus eventos) e dedup antigo."""
        cutoff = time.time() - retention_days * 86400
        with self._lock, self._conn() as con:
            ids = [r["id"] for r in con.execute("SELECT id FROM cases WHERE status='resolvido' AND resolved_at < ?", (cutoff,))]
            con.executemany("DELETE FROM events WHERE case_id=?", [(i,) for i in ids])
            con.executemany("DELETE FROM cases WHERE id=?", [(i,) for i in ids])
            con.execute("DELETE FROM processed WHERE at < ?", (time.time() - 8 * 86400,))
            con.execute("DELETE FROM takeover WHERE until < ?", (time.time(),))
        return len(ids)


def _case(row: sqlite3.Row) -> Dict[str, Any]:
    case = dict(row)
    case["reasons"] = json.loads(case.get("reasons") or "[]")
    return case


_default: Optional[CaseStore] = None
_default_lock = threading.Lock()


def default_case_store() -> CaseStore:
    global _default
    with _default_lock:
        if _default is None:
            path = os.getenv("CASES_DB") or str(_config_dir().parent / "data" / "state" / "atendimento.sqlite3")
            _default = CaseStore(path)
        return _default


def set_default_case_store(store: Optional[CaseStore]) -> None:
    global _default
    with _default_lock:
        _default = store
