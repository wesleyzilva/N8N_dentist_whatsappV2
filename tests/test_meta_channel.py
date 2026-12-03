"""Canal direto da Meta: 200 na hora, rajada vira uma resposta, envio com retry, eco pausa o robô."""

import hashlib
import hmac
import json
import threading
import time
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.infrastructure.meta.sender import MetaSender, MetaSendError
from app.infrastructure.state.cases import CaseStore
from app.interfaces.http import intent_service
from app.interfaces.meta.channel import MetaChannel

NUM = "5546999112233"


def webhook(messages=None, echoes=None, pnid="PNID"):
    changes = []
    if messages:
        changes.append({"field": "messages", "value": {
            "messaging_product": "whatsapp", "metadata": {"phone_number_id": pnid},
            "contacts": [{"wa_id": NUM, "profile": {"name": "Ana"}}], "messages": messages}})
    if echoes:
        changes.append({"field": "smb_message_echoes", "value": {"metadata": {"phone_number_id": pnid}, "message_echoes": echoes}})
    return {"object": "whatsapp_business_account", "entry": [{"id": "WABA", "changes": changes}]}


def text(body, mid):
    return {"from": NUM, "id": mid, "timestamp": "1", "type": "text", "text": {"body": body}}


class ManualTimer:
    """Timer que só dispara quando o teste manda (sem sleeps)."""

    created = []

    def __init__(self, delay, fn, args=()):
        self.delay, self.fn, self.args, self.cancelled, self.daemon = delay, fn, args, False, True
        ManualTimer.created.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True


class FakeSender:
    def __init__(self, fail_with=None):
        self.sent, self.read, self.fail_with = [], [], fail_with

    def send_text(self, to, body, reply_to=None, phone_number_id=None):
        if self.fail_with:
            raise self.fail_with
        self.sent.append({"to": to, "body": body, "reply_to": reply_to, "pnid": phone_number_id})
        return "wamid.OUT"

    def mark_read(self, message_id, typing=True, phone_number_id=None):
        self.read.append(message_id)


@pytest.fixture
def store(tmp_path):
    return CaseStore(tmp_path / "c.sqlite3")


def make_channel(store, sender, calls):
    def turn_fn(source, message, number, message_type, **kw):
        calls.append((message, message_type, kw))
        return {"intent": "X", "reply_text": f"eco: {message or message_type}"}

    return MetaChannel(turn_fn, store, sender=sender, timer_factory=ManualTimer, mark_read_async=False,
                       echo_fn=lambda n, t: calls.append(("ECHO", n, t)))


def test_burst_becomes_one_turn_and_one_reply(store):
    sender, calls = FakeSender(), []
    ch = make_channel(store, sender, calls)
    for i, body in enumerate(["oi", "tudo bem?", "queria cancelar"]):
        assert ch.handle(webhook([text(body, f"wamid.{i}")]))["accepted"] == 1
    assert sender.read == ["wamid.0", "wamid.1", "wamid.2"]  # "digitando..." na hora
    assert sum(not t.cancelled for t in ManualTimer.created[-3:]) == 1  # só o último timer vale
    ch.flush_all()
    assert calls == [("oi\ntudo bem?\nqueria cancelar", "text", {"name": "Ana", "phone_number_id": "PNID", "media_id": None, "has_media": False})]
    assert sender.sent == [{"to": NUM, "body": "eco: oi\ntudo bem?\nqueria cancelar", "reply_to": "wamid.2", "pnid": "PNID"}]


def test_duplicate_webhooks_are_ignored(store):
    sender, calls = FakeSender(), []
    ch = make_channel(store, sender, calls)
    ch.handle(webhook([text("oi", "wamid.D")]))
    again = ch.handle(webhook([text("oi", "wamid.D")]))  # Meta reenviou
    assert again == {"accepted": 0, "duplicates": ["wamid.D"], "echoes": 0, "statuses": 0}
    ch.flush_all()
    assert len(calls) == 1


def test_media_with_caption_keeps_text_and_flags_media(store):
    sender, calls = FakeSender(), []
    ch = make_channel(store, sender, calls)
    ch.handle(webhook([{"from": NUM, "id": "wamid.IMG", "type": "image", "image": {"id": "MEDIA1", "caption": "olha como ficou"}}]))
    ch.flush_all()
    message, mtype, kw = calls[0]
    assert (message, mtype, kw["media_id"], kw["has_media"]) == ("olha como ficou", "text", "MEDIA1", True)


def test_echo_from_business_app_is_forwarded(store):
    sender, calls = FakeSender(), []
    ch = make_channel(store, sender, calls)
    result = ch.handle(webhook(echoes=[{"from": "BIZ", "to": "+554699112233", "id": "wamid.E", "type": "text", "text": {"body": "Oi Ana!"}}]))
    assert result["echoes"] == 1 and calls == [("ECHO", "+554699112233", "Oi Ana!")]


def test_send_failure_is_logged_on_the_case(store):
    from app.domains.handoff.policy import Action

    store.record(NUM, Action("cancellation", "Cancelamento", "normal", False), patient_text="quero cancelar")
    sender, calls = FakeSender(fail_with=MetaSendError("fora da janela", code=131047)), []
    ch = make_channel(store, sender, calls)
    ch.handle(webhook([text("oi", "wamid.F")]))
    result = ch.flush_all()[0]
    assert "fora da janela" in result["error"]
    events = store.get(store.open_case(NUM)["id"])["events"]
    assert events[-1]["kind"] == "erro_envio"


# ---------- sender
def test_sender_retries_transient_errors_but_not_rule_errors():
    attempts = []

    def flaky(url, body, headers):
        attempts.append(url)
        if len(attempts) < 3:
            raise MetaSendError("503", status=503, retryable=True)
        return {"messages": [{"id": "wamid.OK"}]}

    s = MetaSender("tok", "PNID", http=flaky, backoff=0)
    assert s.send_text(NUM, "oi") == "wamid.OK" and len(attempts) == 3
    assert attempts[0] == "https://graph.facebook.com/v26.0/PNID/messages"

    def rule(url, body, headers):
        attempts.append("rule")
        raise MetaSendError("re-engagement", code=131047, status=400, retryable=False)

    attempts.clear()
    with pytest.raises(MetaSendError):
        MetaSender("tok", "PNID", http=rule, backoff=0).send_text(NUM, "oi")
    assert attempts == ["rule"]


def test_template_and_read_receipt_payloads():
    seen = []
    s = MetaSender("tok", "PNID", http=lambda u, b, h: seen.append(b) or {"messages": [{"id": "x"}]}, backoff=0)
    s.send_template("5546900000000", "alerta_equipe", "pt_BR", ["Cancelamento", "Ana"])
    s.mark_read("wamid.IN")
    assert seen[0]["template"]["components"][0]["parameters"][1] == {"type": "text", "text": "Ana"}
    assert seen[1] == {"messaging_product": "whatsapp", "status": "read", "message_id": "wamid.IN", "typing_indicator": {"type": "text"}}


# ---------- ponta a ponta: webhook assinado -> serviço -> Graph API falsa
class FakeGraph(BaseHTTPRequestHandler):
    posts = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeGraph.posts.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
        data = json.dumps({"messages": [{"id": "wamid.SENT"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def _serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def test_end_to_end_signed_webhook_to_graph_api(monkeypatch):
    graph = _serve(FakeGraph)
    FakeGraph.posts = []
    monkeypatch.setenv("META_APP_SECRET", "sec")
    monkeypatch.setenv("META_ACCESS_TOKEN", "tok")
    monkeypatch.setenv("META_PHONE_NUMBER_ID", "PNID")
    monkeypatch.setenv("META_GRAPH_BASE", f"http://127.0.0.1:{graph.server_address[1]}")
    monkeypatch.setenv("AGGREGATE_SECONDS", "2")  # janela maior que o tempo de resposta do webhook
    intent_service.reset_runtime()
    app = _serve(intent_service.IntentRequestHandler)
    try:
        for i, body in enumerate(["oi", "tudo bem?", "queria cancelar minha consulta"]):
            raw = json.dumps(webhook([text(body, f"wamid.E2E{i}")])).encode()
            sig = "sha256=" + hmac.new(b"sec", raw, hashlib.sha256).hexdigest()
            conn = HTTPConnection(*app.server_address, timeout=5)
            started = time.monotonic()
            conn.request("POST", "/meta/webhook", raw, {"Content-Type": "application/json", "X-Hub-Signature-256": sig})
            resp = conn.getresponse()
            assert resp.status == 200 and json.loads(resp.read())["accepted"] == 1
            assert time.monotonic() - started < 1.5  # 200 antes da janela de 2 s: não espera o turno
        deadline = time.time() + 15
        while time.time() < deadline and not any(p["body"].get("type") == "text" for p in FakeGraph.posts):
            time.sleep(0.05)
        reads = [p for p in FakeGraph.posts if p["body"].get("status") == "read"]
        replies = [p for p in FakeGraph.posts if p["body"].get("type") == "text"]
        assert len(reads) == 3 and len(replies) == 1
        assert replies[0]["path"] == "/v26.0/PNID/messages" and replies[0]["auth"] == "Bearer tok"
        assert "cancelamento" in replies[0]["body"]["text"]["body"]
        case = intent_service.runtime()["store"].open_case(NUM)
        assert case and case["reasons"] == ["cancellation"] and case["name"] == "Ana"
    finally:
        app.shutdown()
        graph.shutdown()
