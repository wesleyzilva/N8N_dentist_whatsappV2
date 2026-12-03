# Produção: atender as pacientes de verdade (local primeiro, depois nuvem)

Revisão de 02/12/2026. Este é o roteiro para ligar a secretária no WhatsApp da clínica com segurança.
Diagnóstico a qualquer momento: `python -m scripts.doctor`.

## 1. O que a revisão encontrou e o que foi corrigido

Simulei ~70 mensagens típicas de pacientes de harmonização orofacial contra o robô. Os problemas que impediam o uso real:

| # | Problema encontrado | Risco real | Situação |
|---|---|---|---|
| P0 | Respostas que prometiam ação que ninguém fazia: "anotei a confirmação", "vou registrar o cancelamento", "já te retorno com horários", "vou chamar alguém da equipe" | Paciente acha que cancelou ou que alguém vai responder, e ninguém sabe | **Corrigido**: toda promessa abre um atendimento na fila, avisa a equipe e o texto diz a verdade ("passei para a equipe, que confirma por aqui") |
| P0 | Sinais de complicação não reconhecidos: "a pele ficou branca e dói muito", "estou vendo embaçado", "apareceu uma bolinha" caíam em "desculpa, não sei responder" | Emergência (ex.: oclusão após preenchimento) sem prioridade | **Corrigido**: alerta urgente para a equipe e orientação de procurar 192/pronto-socorro. **A dra precisa validar** (seção 6) |
| P0 | Robô e equipe respondendo ao mesmo tempo | Conversa confusa com paciente que pediu uma pessoa ou tem sintoma | **Corrigido**: o robô pausa a conversa ao escalar, quando a equipe assume no painel ou quando alguém responde pelo app (coexistência) |
| P0 | Caminho da mensagem frágil: n8n com assinatura em corpo bruto nunca testado, sem fila, sem tratar reenvio da Meta, uma resposta para cada mensagem da rajada ("oi" / "tudo bem?" / "queria marcar") | Mensagens perdidas, duplicadas ou três respostas seguidas (cada uma cobrada) | **Corrigido**: canal direto no Python (`CHANNEL_MODE=direct`): 200 na hora, deduplicação em disco, rajada vira uma resposta, "digitando...", envio com nova tentativa |
| P0 | Graph API v21.0 configurada; ela sai do ar em 21/01/2027 | Robô para de enviar em janeiro | **Corrigido**: v26.0 |
| P1 | Intenção errada: "não vou conseguir ir, dá pra trocar?" virava cancelamento; "vou atrasar", "pare", "me liga", "tem alguém aí?", "não gostei do resultado" não eram entendidos | Ação errada na agenda da paciente | **Corrigido** e travado com 19 casos novos no corpus de testes |
| P1 | Com a chave do Gemini no `.env`, o classificador mandava o texto bruto da paciente ao Gemini (sem anonimizar) e com a chave na URL | Dado de saúde no Google (e no plano gratuito pode ir para treino) | **Corrigido**: desligado por padrão (`LLM_CLASSIFIER=off`), texto anonimizado, chave no cabeçalho |
| P1 | Toda pergunta comum (preço, pagamento, endereço) virava "desculpa" | Atendimento ruim e equipe sobrecarregada | **Novo**: `config/faq.json` com respostas que **só valem depois que a dra aprova** |
| P1 | Fotos e áudios sem destino; fora do horário sem aviso | Foto de complicação sem ninguém ver | **Corrigido**: mídia sempre vira atendimento (o painel abre a imagem); fora do horário a resposta avisa quando a equipe volta |
| P1 | No Linux/nuvem o container não conseguia gravar `data/` | Opt-out e fila não salvavam | **Corrigido**: usuário do container igual ao dono da pasta; setup cria as pastas |
| P2 | n8n e Postgres obrigatórios para atender | Mais coisa para cair | **Simplificado**: viraram opcionais (`--profile n8n`) |

Testes: 443 no pytest (inclui um teste ponta a ponta webhook assinado → serviço → Graph API falsa), 15/15 cenários e 283/283 mensagens do corpus.

## 2. Primeira decisão: qual número de WhatsApp

| Opção | Como fica para a equipe | Esforço |
|---|---|---|
| **A. Número novo para começar** (recomendado para o piloto) | A equipe recebe os avisos e responde os atendimentos pelo **painel** (sai pelo número da clínica) | Baixo: Cloud API direta da Meta, sem intermediário |
| B. Mesmo número da clínica, app continua (coexistência) | A equipe segue no WhatsApp Business do celular; o robô responde junto e **se cala quando alguém responde pelo app** (o código já trata o eco `smb_message_echoes`) | Médio: só dá para conectar por um parceiro da Meta (Solution Partner/Tech Provider) via Embedded Signup, normalmente pago. Limites citados por provedores: 20 msg/s, sem grupos, e o celular precisa abrir o app com frequência |
| C. Migrar o número atual só para a API | Tudo pelo painel (o número sai do app) | Baixo, mas a equipe perde o app naquele número |

Sugestão: piloto de 2 a 4 semanas com a opção A (ou com o número de teste que a Meta fornece), depois decidir B ou C com dados do painel.

> Não use o mesmo número em ferramentas não oficiais de WhatsApp Web (ex.: disparo em massa) e na Cloud API: isso arrisca bloqueio do número.

## 3. Custos (regras da Meta em vigor desde 01/10/2026)

- **Mensagens que a paciente manda: grátis.**
- **Respostas do robô ou da equipe dentro de 24h (mensagem de serviço):** as primeiras **1.000 por mês por número são grátis**; depois, cerca de **R$ 0,035** cada (tabela da Meta em reais).
- **Sem forma de pagamento no Billing Hub, a Meta para de entregar depois das 1.000.** Cadastre o cartão antes de ligar.
- Modelos (lembretes, aviso à equipe fora de 24h): utilitário ~R$ 0,035; marketing ~R$ 0,32.
- Estimativa: 25 conversas/dia × 3 respostas × 26 dias ≈ 1.950/mês → ~950 cobradas ≈ **R$ 35/mês**. A junção de rajadas reduz isso.
- Telegram para avisos: grátis. Túnel Cloudflare: grátis. Gemini: opcional (precisa faturamento ativo; ver seção 7).
- Nuvem: VM pequena com região São Paulo costuma custar de US$ 5 a 20/mês (confira o preço atual do provedor).

## 4. Passo a passo LOCAL (PC da clínica)

O PC precisa ficar ligado. Se ele desligar, a Meta reenvia as mensagens por até 7 dias, mas elas chegam atrasadas; por isso o passo 5 (nuvem) é o destino depois do piloto.

1. **Preparar:** `.\setup.ps1` (cria `.venv`, `.env` com senhas geradas, pastas e roda os testes). A senha do painel fica em `PAINEL_PASSWORD` no `.env` (usuário `equipe`).
2. **Conteúdo com a dra:** faça o checklist da seção 6 (nome, textos, FAQ, urgência, horários).
3. **Testar sem a Meta:** no `.env`, `META_ALLOW_UNSIGNED=1`. Depois:
   ```powershell
   docker compose up -d --build
   python -m scripts.smoke_meta "oi" "tudo bem?" "quero cancelar minha consulta"
   python -m scripts.smoke_meta --numero 5516988887777 "a pele ficou branca e dói muito"
   ```
   Abra http://localhost:8001/painel: devem aparecer um cancelamento (amarelo) e um urgente (vermelho), com o robô pausado no urgente.
4. **Meta (developers.facebook.com):** criar app do tipo Business → produto WhatsApp → número (o de teste da Meta ou o novo) → em Gerenciador de Negócios, Usuário do sistema com token permanente (`whatsapp_business_messaging` e `whatsapp_business_management`) → preencher `META_ACCESS_TOKEN`, `META_PHONE_NUMBER_ID` e `META_APP_SECRET` (Configurações do app > Básico) → apagar `META_ALLOW_UNSIGNED` → cadastrar forma de pagamento.
5. **Endereço HTTPS para a Meta chegar no PC (túnel):**
   - Definitivo (precisa de um domínio na Cloudflare, plano grátis): Zero Trust > Networks > Tunnels > criar túnel > copiar o token para `CLOUDFLARE_TUNNEL_TOKEN` > hostname público (ex.: `secretaria.suaclinica.com.br`) apontando para `http://intent-service:8001`. Suba com `docker compose --profile tunnel up -d --build`.
   - Teste rápido sem domínio (o endereço muda a cada vez): `docker run --rm --network secretaria-whatsapp-tpm_default cloudflare/cloudflared tunnel --url http://intent-service:8001` e use o `https://...trycloudflare.com` que aparecer.
6. **Webhook na Meta:** WhatsApp > Configuração > URL de callback `https://SEU_ENDERECO/meta/webhook` e o `META_VERIFY_TOKEN` do `.env` → assinar o campo `messages` (e `smb_message_echoes` se for coexistência). Mande "oi" de um celular para o número: a resposta deve chegar com "digitando..." antes.
7. **Avisos no celular da equipe** (escolha um ou os dois):
   - Telegram: fale com o @BotFather → `/newbot` → token em `TELEGRAM_BOT_TOKEN`; mande uma mensagem ao bot e abra `https://api.telegram.org/bot<TOKEN>/getUpdates` para achar o `chat.id` → `TELEGRAM_CHAT_ID`.
   - WhatsApp da dra/secretária: `STAFF_WHATSAPP=55469...`; crie em WhatsApp Manager um modelo utilitário (ex.: `alerta_equipe`, pt_BR, corpo "Novo atendimento: {{1}} — {{2}}. Abra o painel.") e coloque o nome em `STAFF_ALERT_TEMPLATE`.
8. **Piloto:** `python -m scripts.doctor` sem ❌. Na primeira semana, alguém olha o painel algumas vezes por dia; anote o que o robô errou e ajuste `config/faq.json` e `config/voice.json` (reinicie com `docker compose restart intent-service`).
9. **Backup diário:** Agendador de Tarefas do Windows rodando `python -m scripts.backup --manter 14` e copie `data/backups` para fora do PC (ex.: Drive da clínica). Ative o BitLocker no disco: há dados de saúde.

## 5. Passo a passo NUVEM (depois do piloto)

1. VM Linux pequena (1–2 vCPU, 1–2 GB) **na região São Paulo**, com Docker instalado e só as portas 22, 80 e 443 abertas (login SSH por chave).
2. `git clone` do repositório em `/opt/secretaria`, `./setup.sh --sem-testes`, copiar o `.env` do PC e ajustar `APP_UID`/`APP_GID` (`id -u`, `id -g`).
3. Levar o estado do PC (fila, opt-outs): copiar `data/state/*.sqlite3` do backup mais recente.
4. DNS: `PUBLIC_DOMAIN` (ex.: `secretaria.suaclinica.com.br`) apontando para o IP da VM; opcional `PAINEL_ALLOWED_IPS` com o IP fixo da clínica.
5. Subir com HTTPS automático:
   ```bash
   docker compose -f docker-compose.yml -f infra/cloud/compose.cloud.yml up -d --build
   ```
   O Caddy publica só `/meta/webhook`, `/painel` e `/healthz`; o resto responde 404.
6. Trocar a URL do webhook na Meta para `https://PUBLIC_DOMAIN/meta/webhook` e desligar o túnel do PC.
7. Backup: `crontab -e` → `0 3 * * * cd /opt/secretaria && python3 -m scripts.backup --manter 14` e cópia diária para fora da VM.
8. Monitoramento: um verificador gratuito (ex.: UptimeRobot) chamando `https://PUBLIC_DOMAIN/healthz` a cada 5 minutos, com alerta no celular.
9. Atualizar: `git pull && docker compose -f docker-compose.yml -f infra/cloud/compose.cloud.yml up -d --build`.

## 6. Checklist com a dra (antes de ligar para pacientes)

- [ ] Nome nas mensagens: `config/clinic.json` → `brand.doctor` (ex.: "Dra. Daiana").
- [ ] Ler e aprovar todos os textos de `config/voice.json`.
- [ ] Responder e aprovar cada pergunta de `config/faq.json` (trocar `<<preencher>>` e marcar `"approved": true`). O que ficar sem aprovação continua indo para a equipe.
- [ ] Validar o texto de urgência (`clinical_urgent` em `config/voice.json`) e a lista de sinais de alerta (`EMERGENCY_RE` em `app/domains/appointments/intent_classifier.py`); se quiser, um telefone de plantão em `emergency.contact_line`; depois `emergency.validated_by_doctor: true`.
- [ ] Horário de atendimento e endereços em `config/clinic.json`.
- [ ] Combinar quem recebe os avisos, quem olha o painel e em quanto tempo responde (urgente, alta, normal).

## 7. LGPD em resumo

Não é parecer jurídico; confirme com quem cuida do jurídico da clínica.
- Conversas de saúde são **dado pessoal sensível**. Documente a finalidade (atender a paciente que procurou a clínica) e a base legal.
- Os dados ficam em `data/state` (PC da clínica ou VM em São Paulo), fora do git. Atendimentos resolvidos são apagados após 90 dias (`config/atendimento.json` → `retention_days`).
- Os avisos à equipe levam só motivo, prioridade, nome do perfil e número mascarado; o texto só com `NOTIFY_INCLUDE_TEXT=1` (o Telegram é um terceiro).
- Gemini: use **só com faturamento ativo no Google Cloud**. No uso gratuito o Google pode usar os textos para melhorar produtos e pessoas podem revisá-los; no pago, não usa para treino (mas guarda registros por tempo limitado para coibir abuso). Mesmo assim o robô anonimiza antes de enviar.
- O robô se apresenta como assistente virtual e respeita o pedido de parar de receber mensagens (opt-out guardado só como hash).

## 8. Dia a dia no painel

- Vermelho = urgente, laranja = alta (o robô está pausado nessas conversas), amarelo = normal, cinza = baixa.
- **Assumir**: o robô se cala naquela conversa por 6 horas (`takeover_hours`).
- **Responder**: sai pelo número da clínica; só funciona até 24h depois da última mensagem da paciente (regra da Meta).
- **Resolvido**: fecha o atendimento e o robô volta a responder aquela paciente.
- Se a paciente escrever de novo enquanto a conversa está pausada, a mensagem entra no atendimento e a equipe é lembrada (no máximo a cada 10 min).

## 9. Limites conhecidos (seja honesto com a equipe)

- O robô **não marca nem cancela na agenda** sozinho (Fase 4): ele anota o pedido e a equipe confirma.
- Áudio não é transcrito: vira atendimento para a equipe ouvir.
- Coexistência e os workflows n8n foram implementados conforme a documentação, mas não testados com uma conta real.
- Regras de texto entendem os pedidos mais comuns; o que não entender vai para a equipe como "pergunta sem resposta automática" (seguro, mas gera trabalho no começo).
- O painel é simples, para uma clínica; não substitui um CRM.

## Fontes

- [Meta: preços da WhatsApp Business Platform (mudanças de 01/10/2026)](https://developers.facebook.com/documentation/business-messaging/whatsapp/pricing)
- [Reiko: cobrança da API em outubro de 2026, valores em reais](https://reikosoftware.com.br/en/blog/whatsapp-api-pricing-october-2026)
- [Meta: indicador de digitação](https://developers.facebook.com/documentation/business-messaging/whatsapp/typing-indicators/)
- [Meta: versões da Graph API (v21.0 removida em 21/01/2027; v26.0 de 29/07/2026)](https://developers.facebook.com/blog/post/2026/07/29/introducing-graph-api-v26-and-marketing-api-v26/)
- [Meta: webhooks (reenvio por até 7 dias)](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview)
- [Referência do webhook smb_message_echoes (coexistência)](https://support.chatarchitect.com/books/meta-whatsapp/page/smb-message-echoes-webhook-reference-developer-documentation)
- [Coexistência: requisitos e limites (guias de provedores)](https://dualhook.com/whatsapp-coexistence-for-developers)
- [Google: termos adicionais da Gemini API (pago × gratuito)](https://ai.google.dev/gemini-api/terms)
- [TechCrunch: cobrança da Meta para provedores de IA no Brasil](https://techcrunch.com/2026/03/06/after-europe-whatsapp-will-let-rival-ai-companies-offer-chatbots-in-brazil/)
