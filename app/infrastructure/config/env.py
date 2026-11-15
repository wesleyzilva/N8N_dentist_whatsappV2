"""Carrega o .env da raiz sem dependências (não sobrescreve variáveis já definidas).

Usado ao rodar o serviço ou o CLI fora do Docker. No Docker, o compose injeta as variáveis.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def load_dotenv(path: str | Path | None = None) -> int:
    env = Path(path) if path else ROOT / ".env"
    if not env.exists():
        return 0
    n = 0
    for raw in env.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ and value != "":
            os.environ[key] = value
            n += 1
    return n
