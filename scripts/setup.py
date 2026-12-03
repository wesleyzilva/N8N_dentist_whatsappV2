"""Prepara a máquina em um comando (Windows, Mac ou Linux). Chamado por setup.ps1 / setup.sh.

    python -m scripts.setup              # .env, segredos, dependências, pastas e testes
    python -m scripts.setup --sem-testes

Idempotente: pode rodar de novo; nunca sobrescreve valores que você já preencheu no .env.
"""

import argparse
import secrets
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GENERATE = {
    "POSTGRES_PASSWORD": lambda: secrets.token_urlsafe(18),
    "N8N_ENCRYPTION_KEY": lambda: secrets.token_hex(24),
    "META_VERIFY_TOKEN": lambda: secrets.token_urlsafe(24),
    "OPT_OUT_SALT": lambda: secrets.token_hex(16),
    "PAINEL_PASSWORD": lambda: secrets.token_urlsafe(12),
    "API_TOKEN": lambda: secrets.token_urlsafe(24),
}


def step(msg):
    print(f"\n▶ {msg}")


def ensure_env() -> None:
    env, example = ROOT / ".env", ROOT / ".env.example"
    if not env.exists():
        shutil.copy(example, env)
        print("  .env criado a partir do .env.example")
    lines = env.read_text(encoding="utf-8").splitlines()
    seen, out, generated = set(), [], []
    for line in lines:
        key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if key:
            seen.add(key)
            if key in GENERATE and line.split("=", 1)[1].strip() == "":
                line = f"{key}={GENERATE[key]()}"
                generated.append(key)
        out.append(line)
    for key, fn in GENERATE.items():  # .env antigo sem a chave
        if key not in seen:
            out.append(f"{key}={fn()}")
            generated.append(key)
    env.write_text("\n".join(out) + "\n", encoding="utf-8")
    print("  segredos gerados: " + (", ".join(generated) if generated else "nenhum (já preenchidos)"))
    if "N8N_ENCRYPTION_KEY" in generated:
        print("  ATENÇÃO: se você já tem um n8n com credenciais, troque N8N_ENCRYPTION_KEY pela chave dele (infra/LOCAL_TO_CLOUD.md).")


def tool(name, args):
    exe = shutil.which(name)
    if not exe:
        return None
    try:
        return subprocess.run([exe, *args], capture_output=True, text=True, timeout=20).stdout.strip()
    except Exception:
        return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sem-testes", action="store_true")
    args = ap.parse_args(argv)

    step("Pré-requisitos")
    if sys.version_info < (3, 10):
        sys.exit(f"  Python 3.10+ necessário (atual {sys.version.split()[0]})")
    print(f"  Python {sys.version.split()[0]} ok")
    node = tool("node", ["--version"])
    print(f"  Node {node} ok" if node else "  Node não encontrado: instale Node 20+ para o TPM Console (opcional)")
    docker = tool("docker", ["--version"])
    print(f"  {docker}" if docker else "  Docker não encontrado: necessário só para subir n8n + Postgres")

    step(".env e segredos")
    ensure_env()

    step("Dependências Python (requirements-dev.txt)")
    rc = subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(ROOT / "requirements-dev.txt")]).returncode
    if rc != 0:
        print("  pip falhou; no Linux tente: pip install --break-system-packages -r requirements-dev.txt")

    step("Pastas locais (fora do git)")
    for d in ["data/conversas-brutas", "data/state", "data/backups", "logs"]:
        (ROOT / d).mkdir(parents=True, exist_ok=True)
    print("  data/conversas-brutas, data/state, data/backups, logs")

    if not args.sem_testes:
        step("Testes")
        rc = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=ROOT).returncode
        print("  verde" if rc == 0 else "  há testes vermelhos: veja acima")

    step("Próximos passos")
    print("  Senha do painel: veja PAINEL_PASSWORD no .env (usuário: equipe)")
    print("  python -m scripts.doctor                    # o que falta para atender pacientes reais")
    print("  npm run console                             # painel do TPM (http://localhost:4173)")
    print("  docker compose up -d --build                # serviço Python (n8n é opcional: --profile n8n)")
    print("  python -m scripts.smoke_meta \"quero cancelar\"  # simula a Meta e veja o atendimento no painel")
    print("  docs/PRODUCAO.md                            # passo a passo: local primeiro, depois nuvem")
    return 0


if __name__ == "__main__":
    sys.exit(main())
