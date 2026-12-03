from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Dict, Optional

from app.infrastructure.config.config_loader import load_session


def normalize_patient_key(whatsapp_number: str) -> str:
    return "".join(ch for ch in (whatsapp_number or "") if ch.isdigit())


class InMemoryPatientCache:
    """Cache TTL de slots curtos. Não guarda texto da conversa nem agenda."""

    def __init__(self, ttl_seconds: int = 86400, max_entries: int = 5000):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._lock = threading.Lock()
        self._data: Dict[str, Dict[str, Any]] = {}

    @classmethod
    def from_config(cls) -> "InMemoryPatientCache":
        cfg = load_session()
        return cls(
            ttl_seconds=int(cfg.get("ttl_seconds", 86400)),
            max_entries=int(cfg.get("max_entries", 5000)),
        )

    def get(self, whatsapp_number: str) -> Optional[Dict[str, Any]]:
        key = normalize_patient_key(whatsapp_number)
        if not key:
            return None
        now = time.time()
        with self._lock:
            entry = self._data.get(key)
            if not entry:
                return None
            if now - entry["updated_at"] > self.ttl_seconds:
                del self._data[key]
                return None
            return dict(entry["payload"])

    def put(self, whatsapp_number: str, payload: Dict[str, Any]) -> None:
        key = normalize_patient_key(whatsapp_number)
        if not key:
            return
        with self._lock:
            self._evict_locked()
            self._data[key] = {
                "updated_at": time.time(),
                "payload": dict(payload),
            }

    def delete(self, whatsapp_number: str) -> None:
        key = normalize_patient_key(whatsapp_number)
        if not key:
            return
        with self._lock:
            self._data.pop(key, None)

    def _evict_locked(self) -> None:
        now = time.time()
        expired = [
            key
            for key, entry in self._data.items()
            if now - entry["updated_at"] > self.ttl_seconds
        ]
        for key in expired:
            del self._data[key]
        if len(self._data) < self.max_entries:
            return
        oldest = sorted(self._data.items(), key=lambda item: item[1]["updated_at"])
        overflow = len(self._data) - self.max_entries + 1
        for key, _ in oldest[:overflow]:
            del self._data[key]


class SQLitePatientCache:
    """Mesmo contrato do cache em memória, mas sobrevive a reinício do serviço.

    Guarda só o estado curto da conversa (unidade, confirmação, pendência, última intenção);
    nunca o texto. A chave é um hash do número (com o mesmo sal do opt-out).
    """

    def __init__(self, path: str, ttl_seconds: int = 86400, salt: str = "secretaria-whatsapp"):
        import sqlite3

        self._sqlite3 = sqlite3
        self.path = path
        self.ttl_seconds = ttl_seconds
        self.salt = salt
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with self._conn() as con:
            con.execute("CREATE TABLE IF NOT EXISTS sessions (key TEXT PRIMARY KEY, updated_at REAL NOT NULL, payload TEXT NOT NULL)")

    @classmethod
    def from_config(cls, path: str) -> "SQLitePatientCache":
        cfg = load_session()
        return cls(path, ttl_seconds=int(cfg.get("ttl_seconds", 86400)), salt=os.getenv("OPT_OUT_SALT", "secretaria-whatsapp"))

    def _conn(self):
        return self._sqlite3.connect(self.path, timeout=10)

    def _key(self, whatsapp_number: str) -> str:
        import hashlib

        digits = normalize_patient_key(whatsapp_number)
        return hashlib.sha256(f"{self.salt}:{digits}".encode()).hexdigest() if digits else ""

    def get(self, whatsapp_number: str) -> Optional[Dict[str, Any]]:
        key = self._key(whatsapp_number)
        if not key:
            return None
        with self._lock, self._conn() as con:
            row = con.execute("SELECT updated_at, payload FROM sessions WHERE key = ?", (key,)).fetchone()
            if not row:
                return None
            if time.time() - row[0] > self.ttl_seconds:
                con.execute("DELETE FROM sessions WHERE key = ?", (key,))
                return None
        return json.loads(row[1])

    def put(self, whatsapp_number: str, payload: Dict[str, Any]) -> None:
        key = self._key(whatsapp_number)
        if not key:
            return
        with self._lock, self._conn() as con:
            con.execute(
                "INSERT INTO sessions VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET updated_at=excluded.updated_at, payload=excluded.payload",
                (key, time.time(), json.dumps(dict(payload), ensure_ascii=False)),
            )
            con.execute("DELETE FROM sessions WHERE updated_at < ?", (time.time() - self.ttl_seconds,))

    def delete(self, whatsapp_number: str) -> None:
        key = self._key(whatsapp_number)
        if key:
            with self._lock, self._conn() as con:
                con.execute("DELETE FROM sessions WHERE key = ?", (key,))


_DEFAULT: Optional[Any] = None
_DEFAULT_LOCK = threading.Lock()


def use_sqlite_sessions(path: str) -> "SQLitePatientCache":
    """Serviço real: sessões em disco (data/state/sessoes.sqlite3). Testes seguem em memória."""
    global _DEFAULT
    with _DEFAULT_LOCK:
        _DEFAULT = SQLitePatientCache.from_config(path)
        return _DEFAULT


def default_patient_cache():
    global _DEFAULT
    with _DEFAULT_LOCK:
        if _DEFAULT is None:
            _DEFAULT = InMemoryPatientCache.from_config()
        return _DEFAULT


def reset_default_patient_cache() -> None:
    global _DEFAULT
    with _DEFAULT_LOCK:
        if isinstance(_DEFAULT, SQLitePatientCache):  # simulação no serviço real: limpa sem trocar o tipo
            with _DEFAULT._conn() as con:
                con.execute("DELETE FROM sessions")
            return
        _DEFAULT = InMemoryPatientCache.from_config()
