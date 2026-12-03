"""Painel da recepção: a fila de atendimentos que o robô passou para a equipe.

Abre em http://localhost:8001/painel (usuário PAINEL_USER, padrão "equipe"; senha PAINEL_PASSWORD).
Sem PAINEL_PASSWORD o painel fica desligado. Na nuvem, publique só atrás de HTTPS.

A equipe pode: assumir (o robô se cala na conversa), responder pelo painel (sai pelo número da
clínica, dentro da janela de 24h), resolver (o robô volta) ou devolver ao robô.
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import re
import time
import urllib.request
from typing import Any, Dict, Optional, Tuple

from app.domains.handoff.policy import REASONS
from app.domains.secretary import faq as faq_answers
from app.infrastructure.meta.sender import MetaSendError
from app.infrastructure.state.cases import CaseStore

Response = Tuple[int, str, bytes]
_CASE = re.compile(r"^/painel/api/cases/(\d+)(?:/(assumir|resolver|devolver|responder))?$")
_MEDIA = re.compile(r"^/painel/api/media/([\w.-]+)$")


def _json(status: int, payload: Any) -> Response:
    return status, "application/json; charset=utf-8", json.dumps(payload, ensure_ascii=False).encode("utf-8")


def _authorized(headers: Dict[str, str]) -> Optional[Response]:
    password = os.getenv("PAINEL_PASSWORD", "")
    if not password:
        return _json(503, {"error": "Painel desligado: defina PAINEL_PASSWORD no .env"})
    user = os.getenv("PAINEL_USER", "equipe")
    header = headers.get("Authorization") or headers.get("authorization") or ""
    if header.startswith("Basic "):
        try:
            got_user, got_pass = base64.b64decode(header[6:]).decode("utf-8").split(":", 1)
        except (ValueError, UnicodeDecodeError):
            got_user, got_pass = "", ""
        if hmac.compare_digest(got_user, user) and hmac.compare_digest(got_pass, password):
            return None
    return 401, "text/plain; charset=utf-8", "Autenticação necessária".encode("utf-8")


def _label(reason: str) -> str:
    return REASONS.get(reason, (reason,))[0]


def _public(case: Dict[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in case.items() if not k.startswith("_") and k != "number_key"}
    out["reason_labels"] = [_label(r) for r in case.get("reasons", [])]
    return out


def route(method: str, path: str, headers: Dict[str, str], body: bytes, store: CaseStore, sender: Any, settings: Dict[str, Any]) -> Response:
    denied = _authorized(headers)
    if denied:
        return denied
    path = path.split("?")[0]
    if method == "GET" and path in ("/painel", "/painel/"):
        return 200, "text/html; charset=utf-8", PAGE.encode("utf-8")
    if method == "POST" and headers.get("X-Painel") != "1" and headers.get("x-painel") != "1":
        return _json(403, {"error": "cabeçalho X-Painel ausente"})  # barra formulário de outro site (CSRF)
    if method == "GET" and path == "/painel/api/status":
        return _json(200, {
            "counts": store.counts(),
            "sender": bool(sender),
            "faq_pendente": faq_answers.pending_review(),
            "now": time.time(),
        })
    if method == "GET" and path == "/painel/api/cases":
        status = "resolvido" if "resolvido" in (headers.get("X-Filtro") or "") else "open"
        return _json(200, [_public(c) for c in store.list(status=status)])
    media = _MEDIA.match(path)
    if method == "GET" and media:
        return _media(media.group(1), sender)
    match = _CASE.match(path)
    if not match:
        return _json(404, {"error": "não encontrado"})
    case_id, action = int(match.group(1)), match.group(2)
    case = store.get(case_id)
    if not case:
        return _json(404, {"error": "atendimento não encontrado"})
    if method == "GET" and not action:
        return _json(200, _public(case))
    try:
        data = json.loads(body.decode("utf-8") or "{}") if body else {}
    except ValueError:
        return _json(400, {"error": "json inválido"})
    by = str(data.get("by") or "equipe")[:40]
    if action == "assumir":
        store.set_status(case_id, "em_atendimento", by=by)
        store.pause(case["number"], until=time.time() + settings["takeover_hours"] * 3600, by=f"painel:{by}")
    elif action == "resolver":
        store.set_status(case_id, "resolvido", by=by)
        store.resume(case["number"])
    elif action == "devolver":
        store.set_status(case_id, "aberto", by=by)
        store.resume(case["number"])
    elif action == "responder":
        text = str(data.get("text") or "").strip()
        if not text:
            return _json(400, {"error": "texto vazio"})
        if not sender:
            return _json(409, {"error": "Envio desligado: falta META_ACCESS_TOKEN. Responda pelo app do WhatsApp."})
        try:
            sender.send_text(case["number"], text, phone_number_id=case.get("phone_number_id"))
        except MetaSendError as exc:
            hint = " Passaram 24h da última mensagem da paciente: responda pelo telefone ou com um modelo aprovado." if exc.code == 131047 else ""
            return _json(502, {"error": f"{exc}.{hint}"})
        store.add_event(case_id, "equipe", text, f"painel:{by}")
        if case["status"] == "aberto":
            store.set_status(case_id, "em_atendimento", by=by)
        store.pause(case["number"], until=time.time() + settings["takeover_hours"] * 3600, by=f"painel:{by}")
    else:
        return _json(405, {"error": "ação inválida"})
    return _json(200, _public(store.get(case_id)))


def _media(media_id: str, sender: Any) -> Response:
    """Baixa a mídia da Meta com o token (a URL da Meta expira e exige autenticação)."""
    if not sender:
        return _json(409, {"error": "sem META_ACCESS_TOKEN"})
    auth = {"Authorization": f"Bearer {sender.token}"}
    try:
        req = urllib.request.Request(f"{sender.base}/{sender.version}/{media_id}", headers=auth)
        with urllib.request.urlopen(req, timeout=10) as resp:
            info = json.loads(resp.read().decode("utf-8"))
        req = urllib.request.Request(info["url"], headers=auth)
        with urllib.request.urlopen(req, timeout=20) as resp:
            return 200, info.get("mime_type") or resp.headers.get("Content-Type", "application/octet-stream"), resp.read()
    except Exception as exc:  # noqa: BLE001
        return _json(502, {"error": f"não consegui baixar a mídia: {exc}"})


PAGE = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Painel da recepção</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1e1e1e;--muted:#5f6368;--line:#e3e5e8;--urg:#c62828;--alta:#e65100;--normal:#8a6d00;--baixa:#607d8b;--ok:#2e7d32;--brand:#00796b}
@media (prefers-color-scheme:dark){:root{--bg:#121416;--card:#1c1f22;--ink:#eceff1;--muted:#9aa0a6;--line:#2c3136}}
*{box-sizing:border-box}body{margin:0;font:15px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{position:sticky;top:0;background:var(--card);border-bottom:1px solid var(--line);padding:12px 16px;display:flex;gap:12px;align-items:center;flex-wrap:wrap;z-index:2}
h1{font-size:18px;margin:0}.pill{border:1px solid var(--line);border-radius:999px;padding:2px 10px;font-size:13px;color:var(--muted)}
main{max-width:980px;margin:0 auto;padding:16px;display:grid;gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-left:6px solid var(--normal);border-radius:10px;padding:14px}
.card.urgente{border-left-color:var(--urg)}.card.alta{border-left-color:var(--alta)}.card.baixa{border-left-color:var(--baixa)}
.top{display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap}.who{font-weight:600}.tags span{display:inline-block;margin:2px 4px 2px 0;font-size:12px;padding:2px 8px;border-radius:6px;background:var(--bg);border:1px solid var(--line)}
.ev{margin:8px 0 0;padding:0;list-style:none;font-size:14px}.ev li{padding:4px 0;border-top:1px dashed var(--line)}.ev b{color:var(--muted);font-weight:600;margin-right:6px}
.acts{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}button{font:inherit;border:1px solid var(--line);background:var(--bg);color:var(--ink);border-radius:8px;padding:6px 12px;cursor:pointer}
button.primary{background:var(--brand);border-color:var(--brand);color:#fff}textarea{width:100%;min-height:64px;font:inherit;border:1px solid var(--line);border-radius:8px;padding:8px;background:var(--bg);color:var(--ink);margin-top:8px}
.muted{color:var(--muted)}.empty{text-align:center;padding:40px;color:var(--muted)}.err{color:var(--urg)}a{color:var(--brand)}
</style></head><body>
<header><h1>Painel da recepção</h1><span class="pill" id="count">…</span><span class="pill" id="faq"></span>
<label class="pill"><input type="checkbox" id="resolvidos"> ver resolvidos</label><span class="muted" id="upd"></span></header>
<main id="list"><div class="empty">Carregando…</div></main>
<script>
const H={'X-Painel':'1','Content-Type':'application/json'};
const fmt=t=>new Date(t*1000).toLocaleString('pt-BR',{day:'2-digit',month:'2-digit',hour:'2-digit',minute:'2-digit'});
const esc=s=>(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const phone=n=>{const d=(n||'').replace(/\D/g,'');const l=d.startsWith('55')?d.slice(2):d;return l.length>=10?`(${l.slice(0,2)}) ${l.slice(2,-4)}-${l.slice(-4)}`:n};
function media(t){const m=/media_id=([\w.-]+)/.exec(t||'');return m?`${esc(t.split(' ')[0])} <a href="/painel/api/media/${m[1]}" target="_blank">abrir</a>`:esc(t)}
async function act(id,a,body){const r=await fetch(`/painel/api/cases/${id}/${a}`,{method:'POST',headers:H,body:JSON.stringify(body||{})});
 if(!r.ok){const e=await r.json().catch(()=>({error:r.statusText}));alert(e.error||'erro');}load();}
async function load(){
 const res=document.getElementById('resolvidos').checked;
 const r=await fetch('/painel/api/cases',{headers:{'X-Filtro':res?'resolvido':'open'}}); if(r.status===401){location.reload();return}
 const cases=await r.json(); const st=await (await fetch('/painel/api/status')).json();
 const open=(st.counts.aberto||0)+(st.counts.em_atendimento||0);
 document.getElementById('count').textContent=`${open} em aberto`; document.title=(open?`(${open}) `:'')+'Painel da recepção';
 document.getElementById('faq').textContent=st.faq_pendente.length?`${st.faq_pendente.length} respostas esperando a dra (config/faq.json)`:'FAQ aprovado';
 document.getElementById('upd').textContent='atualizado '+new Date().toLocaleTimeString('pt-BR');
 const L=document.getElementById('list');
 if(!cases.length){L.innerHTML=`<div class="empty">${res?'Nenhum resolvido recente.':'Nenhum atendimento esperando. 🎉'}</div>`;return}
 L.innerHTML=cases.map(c=>`<section class="card ${c.priority}" id="caso-${c.id}">
  <div class="top"><div><span class="who">${esc(c.name)||'Paciente'}</span> · ${phone(c.number)} <span class="muted">#${c.id}</span></div>
  <div class="muted">${c.priority.toUpperCase()} · ${c.status.replace('_',' ')}${c.paused?' · robô pausado':''} · ${fmt(c.updated_at)}</div></div>
  <div class="tags">${c.reason_labels.map(x=>`<span>${esc(x)}</span>`).join('')}</div>
  <ul class="ev">${(c.recent||[]).map(e=>`<li><b>${e.who}</b>${media(e.text)} <span class="muted">${fmt(e.at)}</span></li>`).join('')}</ul>
  ${c.status!=='resolvido'?`<textarea id="t${c.id}" placeholder="Responder pelo número da clínica (dentro de 24h da última mensagem)"></textarea>
  <div class="acts"><button class="primary" onclick="act(${c.id},'responder',{text:document.getElementById('t${c.id}').value})">Enviar</button>
  <button onclick="act(${c.id},'assumir')">Assumir (robô pausa)</button><button onclick="act(${c.id},'resolver')">Resolvido</button>
  <button onclick="act(${c.id},'devolver')">Devolver ao robô</button></div>`:''}</section>`).join('');
}
document.getElementById('resolvidos').onchange=load; load(); setInterval(()=>{if(!document.activeElement||document.activeElement.tagName!=='TEXTAREA')load()},10000);
</script></body></html>"""
