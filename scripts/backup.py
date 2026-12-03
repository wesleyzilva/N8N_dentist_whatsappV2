"""Backup do estado da secretária (fila de atendimento, opt-out, índice RAG e config).

    python -m scripts.backup                 # cria data/backups/AAAA-MM-DD_HHMM/
    python -m scripts.backup --manter 14     # e apaga backups com mais de 14 dias

Usa a API de backup do SQLite (cópia consistente mesmo com o serviço rodando).
Agende: Windows (Agendador de Tarefas) ou Linux (cron: 0 3 * * * cd /opt/secretaria && python3 -m scripts.backup --manter 14).
Copie a pasta de backups para fora da máquina (Google Drive da clínica, outro disco): ela tem dados de pacientes.
O banco do n8n (se usar o perfil n8n) é à parte:  docker compose exec -T postgres pg_dump -U n8n n8n > n8n.sql
"""

import argparse
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
DEST = DATA / "backups"


def backup_sqlite(src: Path, dst: Path) -> None:
    with sqlite3.connect(src) as source, sqlite3.connect(dst) as target:
        source.backup(target)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--manter", type=int, default=0, help="apaga backups mais antigos que N dias (0 = não apaga)")
    args = ap.parse_args(argv)
    out = DEST / datetime.now().strftime("%Y-%m-%d_%H%M")
    out.mkdir(parents=True, exist_ok=True)
    copied = []
    for db in sorted((DATA / "state").glob("*.sqlite3")):
        backup_sqlite(db, out / db.name)
        copied.append(db.name)
    for extra in [DATA / "rag" / "index.json", DATA / "curadoria" / "pares.jsonl"]:
        if extra.exists():
            shutil.copy2(extra, out / extra.name)
            copied.append(extra.name)
    shutil.copytree(ROOT / "config", out / "config", dirs_exist_ok=True)
    copied.append("config/")
    removed = 0
    if args.manter > 0:
        cutoff = time.time() - args.manter * 86400
        for old in DEST.iterdir():
            if old.is_dir() and old != out and old.stat().st_mtime < cutoff:
                shutil.rmtree(old)
                removed += 1
    print(f"backup em {out.relative_to(ROOT)}: {', '.join(copied)}" + (f" · {removed} antigo(s) apagado(s)" if removed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
