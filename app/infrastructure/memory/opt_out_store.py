"""Opt-out persistente (Fase 6 · P9). Sobrevive a reinício e ao TTL da sessão.

LGPD: guarda só o hash (SHA-256 com sal) do número, nunca o número em si.
Arquivo: OPT_OUT_DB (padrão data/state/opt_out.sqlite3, fora do git). Sal: OPT_OUT_SALT.
Em produção pode virar uma tabela no Postgres com o mesmo contrato (add/remove/contains).
"""

import hashlib
import os
import sqlite3
import threading
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Optional

from app.infrastructure.config.config_loader import _config_dir, load_session

_DEFAULT_OPT_IN = ["voltar a receber", "quero receber", "pode voltar a mandar", "reativar", "opt in", "quero voltar"]


def _digits(number: str) -> str:
    return "".join(ch for ch in (number or "") if ch.isdigit())


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn").strip()


def is_opt_in(message: str) -> bool:
    phrases = load_session().get("opt_in") or _DEFAULT_OPT_IN
    text = _fold(message)
    if "nao quero" in text or "parar" in text:
        return False
    return any(_fold(p) in text for p in phrases)


class OptOutStore:
    def __init__(self, path: str | Path, salt: str = "secretaria-whatsapp"):
        self.path = Path(path)
        self.salt = salt
        self._lock = threading.Lock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.execute("CREATE TABLE IF NOT EXISTS opt_out (number_hash TEXT PRIMARY KEY, created_at TEXT NOT NULL)")

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, timeout=5)

    def _hash(self, number: str) -> str:
        return hashlib.sha256(f"{self.salt}:{_digits(number)}".encode()).hexdigest()

    def add(self, number: str) -> None:
        if not _digits(number):
            return
        with self._lock, self._conn() as con:
            con.execute("INSERT OR IGNORE INTO opt_out VALUES (?, ?)", (self._hash(number), datetime.now().isoformat(timespec="seconds")))

    def remove(self, number: str) -> None:
        with self._lock, self._conn() as con:
            con.execute("DELETE FROM opt_out WHERE number_hash = ?", (self._hash(number),))

    def contains(self, number: str) -> bool:
        if not _digits(number):
            return False
        with self._lock, self._conn() as con:
            return con.execute("SELECT 1 FROM opt_out WHERE number_hash = ?", (self._hash(number),)).fetchone() is not None

    def count(self) -> int:
        with self._lock, self._conn() as con:
            return con.execute("SELECT COUNT(*) FROM opt_out").fetchone()[0]


_default: Optional[OptOutStore] = None


def default_opt_out_store() -> OptOutStore:
    global _default
    if _default is None:
        path = os.getenv("OPT_OUT_DB") or str(_config_dir().parent / "data" / "state" / "opt_out.sqlite3")
        _default = OptOutStore(path, os.getenv("OPT_OUT_SALT", "secretaria-whatsapp"))
    return _default


def set_default_opt_out_store(store: Optional[OptOutStore]) -> None:
    global _default
    _default = store
