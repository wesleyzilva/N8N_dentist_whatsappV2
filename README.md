# Secretária WhatsApp — Harmonização orofacial (gestão TPM + IA com RAG)

Secretária digital no WhatsApp do consultório de **harmonização orofacial** (Pato Branco DDD 46 · São Carlos DDD 16).
Código migrado do projeto original (todos os testes verdes) + **Fase 7: LLM Gemini + RAG treinado com conversas reais do Zap**.
Você atua como **TPM**: especifica, prioriza, delega aos agentes e valida gates.

> **Para atender pacientes de verdade (local primeiro, depois nuvem): [`docs/PRODUCAO.md`](docs/PRODUCAO.md).**
> Painel da recepção em http://localhost:8001/painel · diagnóstico: `python -m scripts.doctor`.

## Comece aqui
1. [`docs/tpm/00-papel-do-tpm.md`](docs/tpm/00-papel-do-tpm.md) — rotina e responsabilidades
2. [`docs/tpm/01-trilha-de-reconstrucao.md`](docs/tpm/01-trilha-de-reconstrucao.md) — fases 0–7 e estado atual
3. [`docs/RECONSTRUIR.md`](docs/RECONSTRUIR.md) — **roteiro para reconstruir fase a fase**
4. [`docs/tpm/07-guia-treino-conversas.md`](docs/tpm/07-guia-treino-conversas.md) — **passo a passo para treinar com suas conversas**
5. [`docs/tpm/02-mapa-pos-projeto.md`](docs/tpm/02-mapa-pos-projeto.md) — material da pós por fase
6. [`specs/`](specs/) — spec/plan/tasks por fase (Spec-Driven Development)

## Rodar
```powershell
.\setup.ps1                                  # Windows (Mac/Linux: ./setup.sh): .venv, .env com senhas, deps, testes
docker compose up -d --build                 # serviço (canal Meta + fila + painel); n8n é opcional: --profile n8n
python -m scripts.smoke_meta "quero cancelar" # simula a Meta; o atendimento aparece em /painel
python -m scripts.doctor                     # o que falta para atender pacientes reais
```
Outros: `docker compose --profile tunnel up -d` (HTTPS local via Cloudflare) · `python -m scripts.backup` ·
`npm run console` (painel do TPM) · `python -m scripts.rebuild_check --ate 7` · `python -m scripts.google_oauth` ·
`python -m app.interfaces.cli.treino --help` (conversas → RAG).

**Reconstruir do zero:** [`docs/RECONSTRUIR.md`](docs/RECONSTRUIR.md).

## Como a IA entra (sem alucinar)
```
WhatsApp (Meta) → /meta/webhook (200 na hora, junta rajada) → turno ─► regras + grounding (fatos só de config/calendário) ─► resposta-base (template)
                                                                                    │
                    LLM_MODE=off ───────────────────────────────────────────────────┤ (padrão)
                    LLM_MODE=shadow → Gemini reescreve, paciente recebe o template, comparação em logs/shadow.jsonl
                    LLM_MODE=on     → Gemini reescreve no tom das conversas aprovadas (RAG);
                                      verificador barra horário/preço/cidade/procedimento/conselho inventado → senão template
```
Escalonamento clínico, pedido de humana e opt-out **nunca** passam pelo LLM.
**Valores (preço, pagamento, convênio) o robô nunca responde, e na dúvida ele não chuta:** os dois casos vão direto para uma pessoa.
Toda resposta que promete ação ("passei para a equipe") abre um atendimento no **painel** e avisa a equipe (Telegram/WhatsApp);
quando uma pessoa assume, o robô se cala naquela conversa.

## Estrutura
```
app/domains/        intenção, unidade, grounding, voz, llm/ (redator + verificador), training/ (pipeline)
app/infrastructure/ config, calendário, memória, observabilidade, llm/ (Gemini REST + fake), rag/ (índice)
app/interfaces/     http (/turn, /meta/webhook), n8n, cli/treino.py
config/             clinic, guardrails, voz, sessão, llm.json
data/               conversas e artefatos de treino (fora do git — LGPD)
specs/ .specify/    SDD: constituição e specs 001–007
docs/tpm/           trilha, mapa da pós, backlog, RAID, RACI, gates, guia de treino, ADRs
docs/governance/    status.json, layout.json (lidos pelo TPM Console)
console/ workflows/ infra/ mcp/ tests/ scripts/
```

## Regra de ouro
Nenhum agente — nem o LLM — afirma disponibilidade, preço ou cidade da dra sem evidência de MCP/config. UNKNOWN + pergunta ou escalonamento vence um chute educado.
