#!/usr/bin/env bash
# Setup em um comando (Mac / Linux):  ./setup.sh
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Criando ambiente virtual .venv ..."
  python3 -m venv .venv
fi
./.venv/bin/python -m pip install -q --upgrade pip
./.venv/bin/python -m scripts.setup "$@"
echo
echo "Para usar depois:  source .venv/bin/activate"
