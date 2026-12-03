# RAID inicial

Atualizar ao fechar cada fase. Status: Aberto | Mitigando | Fechado.

| Tipo | Item | Impacto | Mitigação | Owner | Status |
|---|---|---|---|---|---|
| Risk | LLM inventa horário se o n8n pular grounding | Alto | `/turn` aplica grounding antes da voz; testes P2 no pytest | Architect | Mitigando |
| Risk | DDD do paciente confundido com cidade da dra | Alto | Separar Location vs Presence no código | Dev | Aberto |
| Risk | Dois calendários (46 e 16) dessincronizados | Alto | `clinic.json` com calendar_id por unidade; MCP único | Architect | Aberto |
| Risk | Provedor WhatsApp / webhook instável | Médio | Retry n8n + fila; Fase 1 com stub | DevOps | Aberto |
| Assumption | Dra alterna Pato Branco e São Carlos e isso está no Google Calendar | Alto | Validar com dona na Fase 2 | TPM | Não validado |
| Assumption | Paciente do 46 em geral quer a unidade de Pato Branco | Médio | Sempre confirmar cidade na primeira visita | Voice | Não validado |
| Risk | Copy ou LLM tratar o Zap como dentista geral e inventar procedimento/preço | Alto | `practice` em `clinic.json`; nunca `procedure_details` sem evidência | Voice | Mitigando |
| Issue | `ARCHITECTURE.md` antigo descrevia VIPpocket | Médio | Arquivado; mapa canônico substitui | TPM | Resolvido nesta entrega |
| Dependency | OAuth Google Calendar por calendário | Alto | Credenciais na Fase 3; mock até lá | DevOps | Aberto |
| Dependency | Número WhatsApp e janela 24h | Alto | Definir provedor antes do go-live Fase 1 | TPM | Aberto |
| Issue | Gateway de calendário padrão devolvia horários e "dra em São Carlos" sintéticos (8 testes vermelhos, violava o grounding) | Alto | `MissingCalendarGateway` volta a devolver vazio; Error/Fixture só em simulação; suíte de cenários P2/P4/P5 | Dev | Resolvido 2026-10-22 |
| Issue | Chave da Evolution API estava literal no `docker-compose.yml` e no histórico do git (serviço removido; WhatsApp agora é Meta Cloud API) | Alto | Rotacionar a chave antiga (A3); segredos Meta só no `.env` | Security | Mitigando |
| Risk | `N8N_ENCRYPTION_KEY` com valor padrão embutido no compose | Alto | Compose único exige a variável no `.env`; setup gera se vazia | DevOps | Fechado 2026-11-15 |
| Issue | Duas unidades usam o mesmo `google_calendar_id` em `config/clinic.json` | Alto | Obter um calendário por unidade (A4) antes da Fase 3; sem isso P4 não deriva presença por unidade | TPM | Aberto |
| Risk | Code node do workflow n8n concentra triagem, slots e reserva (regra de negócio no canvas) | Alto | Workflows reescritos só orquestrando (A2); reserva volta na Fase 4 pelo Python | Architect | Fechado 2026-11-15 |
| Risk | Palavra "dor" casa por substring no classificador e no turno (falso positivo escala; viés seguro) | Baixo | Palavra inteira no classificador (A7) | Dev | Fechado |
| Risk | Pedido de humana sai com motivo `clinical` no handoff | Médio | Motivos distintos (A6) | Dev | Fechado |
| Assumption | Workflow n8n e webhook da Meta funcionam ponta a ponta | Alto | Validar com o Console (aba Integrações + cenários contra n8n) quando o stack subir | DevOps | Não validado |
| Risk | Opt-out perdido quando a sessão expira | Alto | `opt_out_store.py` (SQLite com hash + sal); silêncio até opt-in explícito | Security | Fechado 2026-11-15 |
| Dependency | Credencial Google (OAuth Desktop + refresh token) para a Fase 3 | Alto | Cliente pronto; `python -m scripts.google_oauth` gera o token | TPM | Aberto |
| Assumption | Workflows n8n escritos à mão importam e rodam sem ajuste | Médio | Validar no n8n real (Raw Body + credencial Header Auth) | DevOps | Não validado |
| Issue | Respostas prometiam ação ("anotei", "vou registrar o cancelamento", "já te retorno") sem avisar ninguém | Alto | Fila de atendimento + avisos + textos honestos (docs/PRODUCAO.md §1) | Dev | Fechado 2026-12-02 |
| Risk | Sinal de alerta pós-procedimento sem prioridade (ex.: pele branca e dor intensa) | Alto | EMERGENCY_RE + aviso urgente + orientação 192; **dra precisa validar** | Voice + dra | Mitigando |
| Risk | Robô e equipe respondendo ao mesmo tempo | Médio | Pausa por conversa (escalada, painel, eco do app) | Dev | Fechado 2026-12-02 |
| Issue | Graph API v21.0 configurada (removida em 21/01/2027) | Alto | Padrão v26.0 | DevOps | Fechado 2026-12-02 |
| Risk | Custo: Meta cobra mensagens de serviço após 1.000/mês por número desde 01/10/2026; sem cartão, para de entregar | Médio | Cadastrar pagamento no Billing Hub; agregação de rajadas reduz respostas | TPM | Aberto |
| Dependency | Decisão do número (novo, coexistência via parceiro Meta, ou migrar) | Alto | Piloto com número novo; decidir com dados do painel | TPM + dona | Aberto |
| Assumption | PC da clínica fica ligado 24h no piloto local | Médio | Migrar para VM em São Paulo após o piloto (docs/PRODUCAO.md §5) | DevOps | Não validado |
| Decision | Robô nunca fala de valores; na dúvida, passa direto para uma pessoa (pedido do dono, 03/12/2026) | Alto | MONEY_RE + handoff 'money'; fluxo 'oferta' removido; dúvida = handoff com pausa | TPM | Fechado 2026-12-03 |
