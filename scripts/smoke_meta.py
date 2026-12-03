"""Simula a Meta mandando uma mensagem para o serviço local (teste antes de ligar o WhatsApp real).

    python -m scripts.smoke_meta "quero cancelar minha consulta"
    python -m scripts.smoke_meta "oi" "tudo bem?" "tem horário amanhã?"     # rajada: vira uma resposta só
    python -m scripts.smoke_meta --numero 5516999990000 "estou com dor"
    python -m scripts.smoke_meta --url https://seu-tunel.trycloudflare.com "oi"   # testa o túnel também

Assina o corpo com o META_APP_SECRET do .env (como a Meta faz). Sem META_ACCESS_TOKEN a resposta não é
enviada a ninguém: aparece no log do serviço e o atendimento aparece no painel (/painel).
"""

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.infrastructure.config.env import load_dotenv  # noqa: E402


def payload(number: str, text: str, mid: str, name: str) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [{"id": "TESTE", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "TESTE", "phone_number_id": os.getenv("META_PHONE_NUMBER_ID", "TESTE")},
            "contacts": [{"wa_id": number, "profile": {"name": name}}],
            "messages": [{"from": number, "id": mid, "timestamp": str(int(time.time())), "type": "text", "text": {"body": text}}],
        }}]}],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mensagens", nargs="+")
    ap.add_argument("--numero", default="5546999990001", help="número fictício do paciente (padrão DDD 46)")
    ap.add_argument("--nome", default="Paciente Teste")
    ap.add_argument("--url", default="http://127.0.0.1:8001")
    args = ap.parse_args(argv)
    load_dotenv()
    secret = os.getenv("META_APP_SECRET", "")
    for i, text in enumerate(args.mensagens):
        raw = json.dumps(payload(args.numero, text, f"wamid.TESTE.{int(time.time()*1000)}.{i}", args.nome)).encode()
        headers = {"Content-Type": "application/json"}
        if secret:
            headers["X-Hub-Signature-256"] = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        req = urllib.request.Request(args.url.rstrip("/") + "/meta/webhook", data=raw, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                print(f"→ {text!r}: HTTP {resp.status} {resp.read().decode()[:200]}")
        except urllib.error.HTTPError as exc:
            print(f"→ {text!r}: HTTP {exc.code} {exc.read().decode()[:200]}")
            if exc.code == 503:
                print("  Defina META_APP_SECRET no .env (ou META_ALLOW_UNSIGNED=1 só para teste local).")
            return 1
        except urllib.error.URLError as exc:
            print(f"Serviço fora do ar em {args.url}: {exc}. Suba com docker compose up -d ou python -m app.interfaces.http.intent_service")
            return 1
    print("Aguarde alguns segundos (o robô junta mensagens em sequência) e veja o log do serviço e o painel: http://localhost:8001/painel")
    return 0


if __name__ == "__main__":
    sys.exit(main())
