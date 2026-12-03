# Arquitetura — Secretária agentic no WhatsApp

Produto: secretária digital humanizada do consultório de **harmonização orofacial** (não odontologia geral). Orquestração no n8n; regras e grounding em Python; fatos de unidade, prática e agenda em config + MCPs.

## Decisão de fronteira

- **n8n** orquestra canais, retries e webhooks.
- **Domínio Python** classifica intenção, resolve unidade, aplica grounding.
- **MCPs** são a única forma de o time agentic (TPM / Dev / QA) e o runtime lerem fatos: clínicas, calendário, WhatsApp, guardrails.
- **LLM** só redige depois do grounding. Sem tool result, não afirma.

## Runtime (agentes de atendimento)

```text
WhatsApp ──► n8n Orchestrator
                 │
                 ├─► IntentClassifier
                 ├─► Location (DDD 46/16 + texto)
                 ├─► Presence (calendário / viagem)
                 ├─► Agenda (Google Calendar freebusy / events)
                 ├─► GuardrailGrounding
                 ├─► SecretaryVoice
                 └─► Escalation ──► humana
```

| Agente | Pode | Não pode |
|---|---|---|
| Orchestrator | Encadear passos, persistir estado da conversa | Inventar regras de negócio |
| IntentClassifier | CONFIRM, RESCHEDULE, CANCEL, QUESTION, AVAILABILITY, LOCATION, UNKNOWN | Confirmar consulta sozinho |
| Location | Mapear DDD/texto → unidade hipotética | Dizer onde a dra está |
| Presence | Ler calendário/blocos de deslocamento | Inferir cidade pelo DDD do paciente |
| Agenda | Consultar e, após confirmação, mutar eventos | Oferecer horário sem freebusy |
| GuardrailGrounding | Cortar claims sem evidência | Deixar o LLM “completar” |
| SecretaryVoice | Redigir tom humano | Introduzir fatos novos |
| Escalation | Passar para humana com contexto | Continuar chutando |

## Unidades

- Pato Branco — DDD 46 — calendário próprio (`config/clinic.json`)
- São Carlos — DDD 16 — calendário próprio
- Número 55 + DDD é **hipótese de paciente**, não presença da dra

## Camadas de código

- `app/domains/` — intenção, unidade, grounding
- `app/infrastructure/` — loaders e clientes MCP
- `app/interfaces/http/` — contrato para o n8n
- `app/interfaces/meta/` — adaptador da WhatsApp Cloud API (Meta): parse do webhook, assinatura, dedup, `send_payload`
- `app/infrastructure/observability/` — log por turno (terminal + JSONL) com `trace`
- `config/` — guardrails e clínicas (sem hardcode)
- `mcp/schemas/` — contratos para Cursor e runtime
- `workflows/` — n8n, sem regras de unidade/agenda

## Fluxo de uma mensagem

1. Webhook WhatsApp → n8n
2. Classificar intenção
3. Resolver unidade (mensagem + DDD)
4. Se precisar de “onde está a dra” ou “tem horário”, chamar MCP de calendário
5. Grounding: lista de claims permitidos
6. Voz humanizada só com claims permitidos
7. Se confiança baixa, ferramenta falhou ou pedido clínico → escalar

## Canal: WhatsApp Cloud API (Meta)

```
Meta ──webhook──► n8n (Webhook, Raw Body) ──► POST /meta/webhook (Python)
                                                  │  valida X-Hub-Signature-256, deduplica wamid,
                                                  │  roda process_turn por mensagem
n8n ◄── replies[].send_payload ◄──────────────────┘
n8n ──► POST graph.facebook.com/v{ver}/{phone_number_id}/messages (Bearer META_ACCESS_TOKEN)
```

- `GET /meta/webhook` responde o desafio de verificação (`META_VERIFY_TOKEN`).
- n8n só orquestra e envia; a decisão fica no serviço Python. `handoff` diz à equipe o que fazer (`offer`, `check_dra`, `leave_message`, `escalate`).
- Fora do mapeado: a secretária pede desculpa e oferece verificar se a dra. atende pelo WhatsApp ou guardar o recado (sem prometer horário de retorno).
- Fora da janela de 24h a Meta exige template aprovado; não coberto no MVP.
- Estado de sessão, opt-out e dedup estão em memória até a etapa E4 (banco).

## Segurança

- Sem diagnóstico, prescrição ou preço inventado
- Opt-out imediato
- Logs de decisão (intent, evidências, claims, escalonamento)
- Segredos só em `.env`, nunca no git

Detalhe de problemas: `docs/canonical/CANONICAL_MAP.md`.
Fases: `IMPLEMENTATION_PLAN.md`.
Agentes de entrega: `AGENTS.md`.

## Camada LLM + RAG (Fase 7)

```
process_turn (grounded) ──► reply_text base ──► apply_llm (config/llm.json · LLM_MODE)
                                                   │ anonimiza a mensagem
                                                   │ RAG: exemplos aprovados (data/rag/index.json)
                                                   │ Gemini reescreve só o tom
                                                   └► claim_checker: fato novo? → mantém o template
```

- Ponto de entrada: `app/interfaces/http/intent_service.run_turn` (cobre `/turn`, `/simulate/turn` e `/meta/webhook`).
- `never_rewrite`: OPT_OUT, ESCALATE, LEAVE_MESSAGE, CHECK_DRA; escalonamento e opt-out sempre em texto fixo.
- Falha do Gemini (timeout, chave, quota) → template, nunca erro para o paciente.
- Pipeline de treino offline: `app/domains/training/` + CLI `app/interfaces/cli/treino.py`. Produção do índice: `infra/db/migrations/002_rag_pgvector.sql`.

## Canal direto e fila de atendimento humano (dez/2026)

```
Meta ──POST /meta/webhook──► assinatura · dedup (SQLite) · marcar lida + "digitando" · 200 na hora
                                 │ rajada da mesma pessoa espera 6 s de silêncio (máx. 20 s)
                                 ▼
                       attend(): conversa pausada? ── sim ─► registra, lembra a equipe, emergência sempre alerta
                                 │ não
                                 ▼
                       process_turn (regras + grounding + FAQ aprovado) → LLM (se ligado)
                                 │ promessa de ação humana?
                                 ├─► atendimento na fila (data/state/atendimento.sqlite3) + aviso (Telegram/WhatsApp) + pausa se for pessoa/sintoma
                                 ▼
                       resposta pela Graph API v26 (retry) ─► paciente
Painel /painel (senha): assumir · responder pelo número da clínica · resolvido (robô volta)
Coexistência: eco smb_message_echoes (equipe respondeu pelo app) ─► robô pausa a conversa
```

- `app/interfaces/meta/channel.py` (entrada, agregação, envio), `app/interfaces/attend.py` (pausa, fila, horário),
  `app/domains/handoff/policy.py` (motivo, prioridade, pausa), `app/infrastructure/state/cases.py` (SQLite),
  `app/infrastructure/notify/notifier.py`, `app/infrastructure/meta/sender.py`, `app/interfaces/http/painel.py`.
- n8n deixou de ser obrigatório (`CHANNEL_MODE=n8n` mantém o fluxo antigo). ADR implícita: menos peças no caminho da mensagem.
- Roteiro de produção: `docs/PRODUCAO.md`.
