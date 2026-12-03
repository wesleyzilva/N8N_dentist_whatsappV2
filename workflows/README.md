# Workflows n8n (opcional)

> **Desde dez/2026 o caminho recomendado não usa n8n:** com `CHANNEL_MODE=direct` (padrão) o serviço Python
> recebe o webhook da Meta, responde 200 na hora, junta mensagens em sequência e envia a resposta sozinho.
> Use estes workflows só se quiser `CHANNEL_MODE=n8n` ou automações laterais (perfil `--profile n8n` do compose).

O n8n **só orquestra** (card A2 fechado): nenhuma regra de unidade, agenda ou tom no canvas.
Toda decisão fica no serviço Python (`intent-service` no compose).

| Arquivo | Para quê | Caminho do webhook |
|---|---|---|
| `meta_whatsapp_workflow.json` | Alternativa ao canal direto (`CHANNEL_MODE=n8n`): WhatsApp Cloud API pelo n8n | `GET/POST /webhook/meta-whatsapp` |
| `intent_workflow.json` | Teste e integrações: manda `{message, from}` e recebe o turno | `POST /webhook/intent-webhook` |

## Fluxo de produção (Meta)
```
Meta ─GET─► Meta Verify ─► Python /meta/webhook (confere META_VERIFY_TOKEN) ─► responde o desafio
Meta ─POST► Meta Inbound (raw body) ─► Python /meta/webhook (assinatura, dedup, turno)
          ─► uma resposta por mensagem ─► tem texto? ─► Graph API /{phone_number_id}/messages
```

## Importar
1. `docker compose up -d --build` (sobe postgres, intent-service e n8n).
2. n8n → Workflows → Import from file → os dois `.json` desta pasta.
3. n8n → Credentials → **Header Auth** chamada `Meta WhatsApp Token`: nome `Authorization`, valor `Bearer <META_ACCESS_TOKEN>`. Associe ao nó "Enviar pela Meta".
4. Ative os workflows. No painel da Meta, cadastre `https://<sua-url-publica>/webhook/meta-whatsapp` com o mesmo `META_VERIFY_TOKEN` do `.env`.

## Atenção (validar no seu n8n)
- Os JSONs foram escritos à mão e validados por análise estática (`npm run validate`), não importados num n8n real. Ao importar, confira os nós HTTP e a opção **Raw Body** do webhook de entrada: a assinatura `X-Hub-Signature-256` só confere com o corpo original.
- Os nós usam `http://intent-service:8001`. Se rodar o Python fora do Docker, troque por `http://host.docker.internal:8001`.
- O serviço recusa `/meta/webhook` sem `META_APP_SECRET` (exceto com `SIMULATION_ENABLED=1` ou `META_ALLOW_UNSIGNED=1` em teste local).
