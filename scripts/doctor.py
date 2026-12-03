"""Diagnóstico: o que falta para atender pacientes reais (sem mostrar segredos).

    python -m scripts.doctor

✅ pronto · ⚠️  recomendado antes de ligar · ❌ bloqueia o atendimento real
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
_counts = {OK: 0, WARN: 0, FAIL: 0}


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
    _counts[status] += 1
    print(f"  {status} {text}")


def cfg(name):
    return json.loads((ROOT / "config" / name).read_text(encoding="utf-8"))


def main() -> int:
    load_dotenv()
    env = (ROOT / ".env").exists()
    clinic = cfg("clinic.json")
    faq = cfg("faq.json")

    print("\n1 · Ambiente")
    line(OK if sys.version_info >= (3, 10) else FAIL, f"Python {sys.version.split()[0]}")
    line(OK if shutil.which("docker") else WARN, "Docker (recomendado para rodar 24h; sem ele: python -m app.interfaces.http.intent_service)")
    line(OK if env else FAIL, ".env presente" if env else ".env ausente (rode o setup)")
    line(OK if has("OPT_OUT_SALT") else FAIL, "OPT_OUT_SALT (opt-out persistente; o compose exige)")
    line(OK if port_open(8001) else WARN, "serviço no ar em 127.0.0.1:8001")

    print("\n2 · Canal WhatsApp (Meta Cloud API)")
    mode = os.getenv("CHANNEL_MODE", "direct")
    line(OK if mode == "direct" else WARN, f"CHANNEL_MODE={mode} (direct é o recomendado; n8n exige importar workflows)")
    for key, why in (("META_VERIFY_TOKEN", "verificação do webhook"), ("META_APP_SECRET", "assinatura de cada mensagem"),
                     ("META_ACCESS_TOKEN", "enviar respostas"), ("META_PHONE_NUMBER_ID", "número que envia")):
        line(OK if has(key) else FAIL, f"{key} ({why})")
    version = os.getenv("META_API_VERSION", "v26.0")
    old = version in ("v20.0", "v21.0", "v22.0")
    line(WARN if old else OK, f"META_API_VERSION={version}" + (" (antiga: a v21.0 sai do ar em 21/01/2027)" if old else ""))
    line(FAIL if os.getenv("META_ALLOW_UNSIGNED") == "1" else OK, "META_ALLOW_UNSIGNED desligado (só para teste local)")
    line(OK if has("CLOUDFLARE_TUNNEL_TOKEN") or has("PUBLIC_DOMAIN") else WARN, "endereço público HTTPS (túnel Cloudflare local ou PUBLIC_DOMAIN na nuvem)")
    line(OK if has("API_TOKEN") else WARN, "API_TOKEN protegendo /turn e /simulate")

    print("\n3 · Fila de atendimento e avisos à equipe")
    line(OK if has("PAINEL_PASSWORD") else FAIL, "PAINEL_PASSWORD (painel da recepção em /painel)")
    tele = has("TELEGRAM_BOT_TOKEN") and has("TELEGRAM_CHAT_ID")
    staff = has("STAFF_WHATSAPP")
    line(OK if (tele or staff) else WARN, "aviso no celular da equipe (Telegram ou STAFF_WHATSAPP); sem isso, só o painel")
    if staff and not has("STAFF_ALERT_TEMPLATE"):
        line(WARN, "STAFF_WHATSAPP sem STAFF_ALERT_TEMPLATE: aviso só chega se a pessoa falou com o número nas últimas 24h")
    line(OK if os.getenv("NOTIFY_INCLUDE_TEXT", "0") != "1" else WARN, "avisos sem o texto da paciente (NOTIFY_INCLUDE_TEXT=0)")

    print("\n4 · Conteúdo que só a dra pode aprovar")
    doctor = (clinic.get("brand") or {}).get("doctor") or "dra."
    line(OK if doctor not in ("dra.", "") else WARN, f"nome nas mensagens: \"{doctor}\" (config/clinic.json → brand.doctor)")
    emergency = clinic.get("emergency") or {}
    line(OK if emergency.get("validated_by_doctor") else FAIL, "dra validou o texto de urgência e os sinais de alerta (config/clinic.json → emergency)")
    pending = [e["id"] for e in faq.get("entries", []) if not e.get("approved") or "<<" in str(e.get("answer", ""))]
    line(OK if not pending else WARN, f"respostas aprovadas (config/faq.json): {len(faq.get('entries', [])) - len(pending)} de {len(faq.get('entries', []))}"
         + (f" — pendentes: {', '.join(pending)}" if pending else ""))
    hours = clinic.get("operation_hours") or {}
    line(OK, f"horário: {', '.join(hours.get('days', []))} {hours.get('start')}–{hours.get('end')} (confira em config/clinic.json)")
    addr = all(u.get("address") not in (None, "", "TO_BE_CONFIRMED") for u in clinic["units"])
    line(OK if addr else WARN, "endereço real das unidades em config/clinic.json")

    print("\n5 · Agenda (opcional)")
    ids = []
    for u in clinic["units"]:
        envk = "GOOGLE_CALENDAR_" + u["id"].upper().replace("-", "_")
        ids.append(os.getenv(envk) if has(envk) else u.get("google_calendar_id"))
    cal = os.getenv("CALENDAR_MODE", "missing")
    if cal == "google":
        for k in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GOOGLE_REFRESH_TOKEN"):
            line(OK if has(k) else FAIL, f"{k} (python -m scripts.google_oauth)")
        line(OK if len(set(ids)) == len(ids) and all(ids) else WARN, "um calendário por unidade")
    else:
        line(OK, "CALENDAR_MODE=missing: o robô anota o pedido e a equipe oferece os horários")

    print("\n6 · IA (opcional)")
    llm = os.getenv("LLM_MODE", "off")
    line(OK, f"LLM_MODE={llm}, LLM_CLASSIFIER={os.getenv('LLM_CLASSIFIER', 'off')}")
    if has("GEMINI_API_KEY"):
        line(WARN, "GEMINI_API_KEY: confirme faturamento ativo no Google Cloud (no gratuito o Google pode usar os textos para treinar)")

    print("\n7 · Operação")
    backups = ROOT / "data" / "backups"
    line(OK if backups.exists() and any(backups.iterdir()) else WARN, "backup feito ao menos uma vez (python -m scripts.backup)")
    print(f"\nResumo: {_counts[OK]} ok · {_counts[WARN]} recomendações · {_counts[FAIL]} bloqueios")
    print("Passo a passo: docs/PRODUCAO.md · teste sem a Meta: python -m scripts.smoke_meta \"quero cancelar\"\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
