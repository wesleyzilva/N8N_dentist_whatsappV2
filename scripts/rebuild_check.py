"""Checagem por fase para reconstruir o projeto do zero (ou conferir que nada quebrou).

    python -m scripts.rebuild_check --fase 1      # só o que a fase 1 exige
    python -m scripts.rebuild_check --ate 3       # fases 0..3 (o acumulado)
    python -m scripts.rebuild_check --listar      # o que cada fase cobre

Cada fase = módulos que você reescreve + testes que precisam ficar verdes + cenários de conversa
da fase (tests/scenarios/conversations.json, campo "phase"). Ver docs/RECONSTRUIR.md.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

PHASES = {
    0: {
        "nome": "Governança e esqueleto",
        "modulos": ["config/*.json", "app/infrastructure/config/", "docs/governance/layout.json"],
        "testes": ["tests/test_project_structure.py", "tests/test_guardrails_config.py"],
    },
    1: {
        "nome": "Canal e voz",
        "modulos": ["app/domains/appointments/intent_classifier.py", "app/domains/guardrails/grounding.py", "app/domains/secretary/",
                    "app/domains/patients/session.py", "app/infrastructure/memory/patient_cache.py",
                    "app/interfaces/http/intent_service.py", "app/interfaces/meta/whatsapp_cloud.py", "app/interfaces/n8n/",
                    "app/infrastructure/observability/turn_log.py", "app/interfaces/meta/channel.py",
                    "app/infrastructure/meta/sender.py", "workflows/"],
        "testes": ["tests/test_classify_intent.py", "tests/test_corpus.py", "tests/test_grounding.py", "tests/test_secretary_voice.py",
                   "tests/test_turn.py", "tests/test_http_turn.py", "tests/test_meta_whatsapp.py", "tests/test_n8n_grounded_reply.py",
                   "tests/test_turn_log.py", "tests/test_meta_channel.py"],
    },
    2: {
        "nome": "Unidade e presença",
        "modulos": ["app/domains/locations/resolver.py", "config/clinic.json"],
        "testes": ["tests/test_location_resolver.py"],
    },
    3: {
        "nome": "Agenda grounded",
        "modulos": ["app/infrastructure/mcp/calendar.py", "app/infrastructure/mcp/google_calendar.py", "scripts/google_oauth.py"],
        "testes": ["tests/test_google_calendar.py"],
    },
    4: {
        "nome": "Mutação de agenda",
        "modulos": ["(a construir) escrita no Google Calendar após CONFIRM explícito"],
        "testes": [],
    },
    5: {
        "nome": "Triagem e humana",
        "modulos": ["app/domains/secretary/fallback.py", "escalation_reason/EMERGENCY_RE em intent_classifier.py",
                    "app/domains/handoff/policy.py", "app/infrastructure/state/cases.py", "app/interfaces/attend.py",
                    "app/infrastructure/notify/notifier.py", "app/interfaces/http/painel.py", "app/domains/secretary/faq.py"],
        "testes": ["tests/test_atendimento.py"],
    },
    6: {
        "nome": "Compliance e produção",
        "modulos": ["app/infrastructure/memory/opt_out_store.py", "docker-compose.yml"],
        "testes": ["tests/test_opt_out_store.py"],
    },
    7: {
        "nome": "LLM + RAG",
        "modulos": ["app/domains/training/", "app/domains/llm/", "app/infrastructure/llm/", "app/infrastructure/rag/", "app/interfaces/cli/treino.py"],
        "testes": ["tests/test_training_pipeline.py", "tests/test_llm_rag.py"],
    },
}


def run(cmd):
    print("  $ " + " ".join(cmd))
    return subprocess.run(cmd, cwd=ROOT).returncode


def check(fase: int):
    spec = PHASES[fase]
    print(f"\n== Fase {fase} · {spec['nome']}")
    print("   módulos: " + ", ".join(spec["modulos"]))
    ok = True
    tests = [t for t in spec["testes"] if (ROOT / t).exists()]
    missing = [t for t in spec["testes"] if not (ROOT / t).exists()]
    if missing:
        print("   faltando: " + ", ".join(missing))
        ok = False
    if tests:
        ok &= run([sys.executable, "-m", "pytest", "-q", *tests]) == 0
    conv = json.loads((ROOT / "tests/scenarios/conversations.json").read_text(encoding="utf-8"))
    ids = [s["id"].split("-")[0] for s in conv["scenarios"] if s.get("phase") == fase]
    if ids:
        ok &= run([sys.executable, "-m", "scripts.run_scenarios", "--only", *ids]) == 0
    if not tests and not ids:
        print("   (sem testes automáticos ainda: escreva-os primeiro, é a fase a construir)")
        print("   => A CONSTRUIR")
        return None
    print(f"   => {'VERDE' if ok else 'VERMELHO'}")
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--fase", type=int, choices=sorted(PHASES))
    g.add_argument("--ate", type=int, choices=sorted(PHASES))
    g.add_argument("--listar", action="store_true")
    args = ap.parse_args(argv)
    if args.listar:
        for n, s in PHASES.items():
            print(f"Fase {n} · {s['nome']}\n  reescrever: {', '.join(s['modulos'])}\n  testes: {', '.join(s['testes']) or '(a escrever)'}")
        return 0
    fases = [args.fase] if args.fase is not None else list(range(args.ate + 1))
    results = {f: check(f) for f in fases}
    label = {True: "ok", False: "X", None: "a construir"}
    print("\nResumo: " + " · ".join(f"F{f} {label[r]}" for f, r in results.items()))
    return 0 if all(r is not False for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
