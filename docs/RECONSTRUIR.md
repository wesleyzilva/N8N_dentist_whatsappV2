# Reconstruir do zero: roteiro do TPM

Objetivo: você (TPM) reconstrói o projeto fase a fase, com os agentes, e sabe a cada passo se está certo.
O código atual é a **solução de referência**; os testes são o **contrato**. Board: FigJam PROJETOS, seção "SECRETARIA WHATSAPP · RECONSTRUÇÃO TPM".

## 0. Preparar a máquina (uma vez)

```powershell
.\setup.ps1                      # Windows   (Mac/Linux: ./setup.sh)
python -m scripts.doctor         # o que falta configurar, por fase
python -m scripts.rebuild_check --ate 7    # tudo verde = ponto de partida conferido
```

O setup cria `.venv`, copia `.env.example` → `.env`, gera `POSTGRES_PASSWORD`, `N8N_ENCRYPTION_KEY`, `META_VERIFY_TOKEN` e `OPT_OUT_SALT`, instala dependências, cria `data/` e roda os testes.

## Como reconstruir uma fase (o ciclo)

1. Crie um branch: `git switch -c rebuild/fase-N`.
2. Leia `specs/00N-*/spec.md` e responda os "pontos a esclarecer" (`/speckit-clarify`).
3. Veja o que reescrever: `python -m scripts.rebuild_check --listar`.
4. Apague (ou renomeie para `_old`) os módulos da fase. Os testes ficam: eles são o contrato.
5. Rode `python -m scripts.rebuild_check --fase N`: deve ficar **VERMELHO** (prova que o teste mede algo).
6. Peça ao agente Dev para implementar contra a spec e os testes (sem olhar o código antigo, se quiser treinar de verdade).
7. Rode de novo até **VERDE**. Depois `--ate N` para garantir que não quebrou fases anteriores.
8. Feche o gate em `docs/tpm/06-phase-gates.md`, atualize o RAID e mova o sticky no board.

> Dica: para estudar, reconstrua só o domínio (`app/domains/...`) e mantenha a infraestrutura. Para treinar a gestão, delegue tudo aos agentes e só valide.

## Fases

| Fase | Você reescreve | Contrato (verde) | Pronto quando |
|---|---|---|---|
| 0 · Governança | `config/*.json`, `app/infrastructure/config/` | `test_project_structure`, `test_guardrails_config` | estrutura e configs carregam |
| 1 · Canal e voz | intenção, grounding, voz, sessão, `/turn`, Meta, n8n | 9 arquivos de teste + cenários fase 1 | webhook → `/turn` → texto sem fato inventado |
| 2 · Unidade e presença | `locations/resolver.py`, `clinic.json` | `test_location_resolver` + cenários fase 2 | 46/16/texto resolvidos; presença só com evidência |
| 3 · Agenda | `mcp/calendar.py`, `mcp/google_calendar.py` | `test_google_calendar` + cenários fase 3 | horários só do freeBusy; falha = espera/escala |
| 4 · Mutação | escrita no Google após CONFIRM | **escreva os testes primeiro** | nenhuma mutação sem confirmação explícita |
| 5 · Triagem e humana | motivos de escalonamento, regra de valores e de dúvida, fila (`handoff/`, `state/cases.py`, `attend.py`, painel) | `test_atendimento` + cenários fase 5 | clínico sem conselho; valores e dúvidas sempre com uma pessoa |
| 6 · Compliance | `opt_out_store.py`, compose | `test_opt_out_store` + cenários fase 6 | opt-out persiste; segredos fora do git |
| 7 · IA | `domains/training`, `domains/llm`, `infrastructure/llm`, `rag`, CLI | `test_training_pipeline`, `test_llm_rag` | LLM adversarial não muda nenhuma resposta |

## Ligar cada integração (quando chegar a fase)

| Integração | Passos | Conferir |
|---|---|---|
| Docker (n8n + Postgres + Python) | `docker compose up -d --build` | `curl http://127.0.0.1:8001/healthz` |
| n8n | importar `workflows/*.json`; credencial Header Auth "Meta WhatsApp Token" | `workflows/README.md` |
| WhatsApp (Meta) | `META_*` no `.env`; webhook `https://<url>/webhook/meta-whatsapp` | painel do TPM → Integrações |
| Google Calendar | OAuth Desktop → `python -m scripts.google_oauth` → `--listar` → `GOOGLE_CALENDAR_*` → `CALENDAR_MODE=google` | `python -m scripts.doctor` (Fase 3) |
| Gemini + RAG | `GEMINI_API_KEY` → `treino checar-gemini` → guia `docs/tpm/07-guia-treino-conversas.md` | `treino avaliar` |

## O que ainda depende de você (não dá para automatizar)

- Base legal LGPD para usar conversas reais e quem aprova as respostas (Fase 7, T01).
- Um calendário por unidade e a confirmação, com a dona, de que a agenda da dra está no Google (Fase 2, A4).
- Credenciais reais (Meta, Google, Gemini) e uma URL pública com HTTPS (túnel ou nuvem).
- Rotacionar a chave antiga da Evolution API que ficou no histórico do git do projeto original (A3).
- Testar a importação dos workflows num n8n real (os JSON foram validados só por análise estática).
