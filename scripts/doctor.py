"""Diagnóstico rápido: o que já está pronto e o que falta, fase a fase (sem mostrar segredos).

    python -m scripts.doctor
"""

import json
import os
import shutil
import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.infrastructure.config.env import load_dotenv  # noqa: E402

OK, WARN, FAIL = "✅", "⚠️ ", "❌"


def has(key):
    v = os.getenv(key, "")
    return bool(v) and not v.startswith(("REPLACE", "your-", "sk-..."))


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def line(status, text):
    print(f"  {status} {text}")


def main() -> int:
    load_dotenv()
    env = (ROOT / ".env").exists()
    clinic = json.loads((ROOT / "config/clinic.json").read_text(encoding="utf-8"))

    print("\nFase 0 · Ambiente")
    line(OK if sys.version_info >= (3, 10) else FAIL, f"Python {sys.version.split()[0]}")
    line(OK if shutil.which("node") else WARN, "Node (TPM Console)")
    line(OK if shutil.which("docker") else WARN, "Docker (n8n + Postgres)")
    line(OK if env else FAIL, ".env (rode python -m scripts.setup)")

    print("\nFase 1 · Canal e voz")
    for k in ("POSTGRES_PASSWORD", "N8N_ENCRYPTION_KEY"):
        line(OK if has(k) else FAIL, f"{k} no .env (exigido pelo compose)")
    line(OK if port_open(8001) else WARN, "serviço Python em 127.0.0.1:8001 (docker compose up ou python -m app.interfaces.http.intent_service)")
    line(OK if port_open(5678) else WARN, "n8n em 127.0.0.1:5678 (importar workflows/*.json)")
    for k in ("META_VERIFY_TOKEN", "META_APP_SECRET", "META_ACCESS_TOKEN", "META_PHONE_NUMBER_ID"):
        line(OK if has(k) else WARN, f"{k}")

    print("\nFase 2 · Unidade e presença")
    ids = []
    for u in clinic["units"]:
        envk = "GOOGLE_CALENDAR_" + u["id"].upper().replace("-", "_")
        ids.append(os.getenv(envk) if has(envk) else u.get("google_calendar_id"))
    line(OK if len(set(ids)) == len(ids) and all(ids) else WARN, "um calendário por unidade (A4)")
    addr = all(u.get("address") not in (None, "", "TO_BE_CONFIRMED") for u in clinic["units"])
    line(OK if addr else WARN, "endereço real das unidades em config/clinic.json")

    print("\nFase 3 · Agenda")
    for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
        line(OK if has(k) else WARN, f"{k} (python -m scripts.google_oauth)")
    line(OK if os.getenv("CALENDAR_MODE", "missing") == "google" else WARN, f"CALENDAR_MODE={os.getenv('CALENDAR_MODE', 'missing')} (google liga o cliente real)")

    print("\nFase 4 e 5 · Mutação e triagem")
    line(WARN, "a construir: specs/004 e specs/005 (escrita no calendário, canal de handoff)")

    print("\nFase 6 · Compliance")
    line(OK if has("OPT_OUT_SALT") else FAIL, "OPT_OUT_SALT (opt-out persistente)")
    line(OK if has("META_APP_SECRET") else WARN, "assinatura da Meta validada (META_APP_SECRET)")

    print("\nFase 7 · IA")
    line(OK if has("GEMINI_API_KEY") else WARN, "GEMINI_API_KEY")
    raw = list((ROOT / "data/conversas-brutas").glob("*.*")) if (ROOT / "data/conversas-brutas").exists() else []
    raw = [p for p in raw if p.suffix.lower() in {".txt", ".zip"}]
    line(OK if raw else WARN, f"conversas exportadas em data/conversas-brutas ({len(raw)})")
    pairs = ROOT / "data/curadoria/pares.jsonl"
    approved = 0
    if pairs.exists():
        approved = sum(1 for l in pairs.read_text(encoding="utf-8").splitlines() if '"status": "aprovado"' in l)
    line(OK if approved >= 50 else WARN, f"pares aprovados pela dra: {approved} (gate: 50+)")
    line(OK if (ROOT / "data/rag/index.json").exists() else WARN, "índice RAG (treino indexar)")
    line(OK, f"LLM_MODE={os.getenv('LLM_MODE', 'off')}")
    print("\nDetalhes e evidência automática: npm run console  ·  checagem por fase: python -m scripts.rebuild_check --ate 7\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
