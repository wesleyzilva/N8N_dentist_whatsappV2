"""Fila de atendimento humano: nenhuma promessa sem ação, robô quieto quando a equipe assume."""

import base64
import json
import time
from datetime import datetime

import pytest

from app.domains.handoff.policy import action_for, is_open
from app.domains.secretary import faq
from app.domains.secretary.turn import process_turn
from app.infrastructure.memory.patient_cache import InMemoryPatientCache
from app.infrastructure.mcp.google_calendar import clinic_tz
from app.infrastructure.state.cases import CaseStore, number_key
from app.interfaces import attend as attend_mod
from app.interfaces.attend import attend, on_business_echo

NUM = "5546999112233"


class FakeNotifier:
    def __init__(self):
        self.calls = []

    def notify(self, case, label, text=None):
        self.calls.append((case["id"], case["priority"], label))
        return ["fake"]

    def channels(self):
        return ["painel", "fake"]


def _turn(msg):
    return process_turn(msg, NUM, store=InMemoryPatientCache())


@pytest.fixture
def store(tmp_path):
    return CaseStore(tmp_path / "c.sqlite3")


@pytest.fixture
def notifier():
    return FakeNotifier()


def open_hours_ts():
    # quarta-feira 10:00 no fuso da clínica (dentro do horário)
    return datetime(2026, 12, 2, 10, 0, tzinfo=clinic_tz()).timestamp()


def closed_ts():
    return datetime(2026, 12, 6, 23, 0, tzinfo=clinic_tz()).timestamp()  # domingo à noite


# ---------- política: toda promessa vira item da fila
@pytest.mark.parametrize(
    "msg,reason,priority,pause",
    [
        ("a pele ficou branca e dói muito", "emergency", "urgente", True),
        ("estou com dor", "clinical", "alta", True),
        ("quero falar com uma pessoa", "human_requested", "alta", True),
        ("absurdo ninguém me responde", "complaint", "alta", True),
        ("quero cancelar", "cancellation", "normal", False),
        ("preciso remarcar", "reschedule", "normal", False),
        ("tem horário amanhã?", "availability_request", "normal", False),
        ("Vou confirmar minha consulta", "confirmation", "baixa", False),
        ("quanto custa o botox?", "unanswered", "normal", False),
        ("a dra está em Pato Branco?", "presence_question", "normal", False),
        ("minha consulta é que dia?", "own_appointment", "normal", False),
    ],
)
def test_every_promise_becomes_a_task(msg, reason, priority, pause):
    action = action_for(_turn(msg))
    assert action is not None, msg
    assert (action.reason, action.priority, action.pause_bot) == (reason, priority, pause)


@pytest.mark.parametrize("msg", ["oi", "obrigada", "ok", "é robô?", "parar"])
def test_small_talk_creates_no_task(msg):
    assert action_for(_turn(msg)) is None


def test_emergency_reply_points_to_192_and_gives_no_clinical_advice():
    turn = _turn("estou vendo embaçado depois do preenchimento")
    assert turn["escalation"]["urgency"] == "emergency"
    reply = turn["reply_text"].lower()
    assert "192" in reply and "encaminhar" in reply
    for word in ("tome", "remédio", "gelo", "pomada", "dipirona", "normal"):
        assert word not in reply


def test_business_hours():
    tz = clinic_tz()
    clinic = {"operation_hours": {"start": "08:00", "end": "20:00", "days": ["mon", "tue", "wed", "thu", "fri", "sat"]}}
    assert is_open(datetime(2026, 12, 2, 10, 0, tzinfo=tz), clinic)
    assert not is_open(datetime(2026, 12, 2, 21, 0, tzinfo=tz), clinic)
    assert not is_open(datetime(2026, 12, 6, 10, 0, tzinfo=tz), clinic)  # domingo


# ---------- FAQ aprovado pela dra
ENTRIES = [
    {"id": "pagamento", "approved": True, "triggers": ["parcela", "cartao"], "answer": "Aceitamos cartão em até 3x e Pix."},
    {"id": "convenio", "approved": False, "triggers": ["convenio"], "answer": "Não atendemos convênio."},
    {"id": "endereco", "approved": True, "triggers": ["endereco"], "answer": "<<preencher: endereço>>"},
]


def test_faq_only_uses_approved_entries_without_placeholder():
    assert faq.match("vcs parcelam no cartão?", ENTRIES)["id"] == "pagamento"
    assert faq.match("aceitam convênio?", ENTRIES) is None  # não aprovado
    assert faq.match("qual o endereço?", ENTRIES) is None  # ainda com <<preencher>>
    assert faq.pending_review(ENTRIES) == ["convenio", "endereco"]


def test_faq_answer_replaces_fallback_but_never_clinical(monkeypatch):
    monkeypatch.setattr(faq, "_entries", lambda: ENTRIES)
    turn = _turn("vocês parcelam no cartão?")
    assert turn["reply_text"].startswith("Aceitamos cartão") and turn["can_assert_facts"] is True
    assert action_for(turn) is None
    clinical = _turn("estou com dor, posso pagar no cartão?")
    assert clinical["escalation"]["needed"] is True


def test_default_faq_is_all_pending_review():
    assert set(faq.pending_review()) >= {"valores", "pagamento", "endereco"}


# ---------- atendimento ponta a ponta (sem rede)
def test_cancel_opens_case_and_notifies_once(store, notifier):
    t = attend("quero cancelar", NUM, name="Ana", store=store, notifier=notifier, now=open_hours_ts())
    assert t["case"]["reason"] == "cancellation" and t["case"]["created"]
    assert "equipe" in t["reply_text"]
    attend("obrigada", NUM, store=store, notifier=notifier, now=open_hours_ts() + 60)
    assert len(notifier.calls) == 1  # sem spam
    case = store.get(t["case"]["id"])
    assert [e["who"] for e in case["events"]] == ["paciente", "robo", "paciente", "robo"]


def test_human_request_pauses_bot_and_new_messages_wait_for_team(store, notifier):
    ts = open_hours_ts()
    first = attend("quero falar com uma pessoa", NUM, store=store, notifier=notifier, now=ts)
    assert first["case"]["priority"] == "alta" and store.paused(NUM, now=ts + 1)
    quiet = attend("oi? alguém?", NUM, store=store, notifier=notifier, now=ts + 120)
    assert quiet["intent"] == "HUMAN_TAKEOVER" and quiet["reply_text"] == ""
    later = attend("ainda aguardo", NUM, store=store, notifier=notifier, now=ts + 45 * 60)
    assert later["reply_text"]  # um aviso curto depois de 30 min sem resposta
    assert len(notifier.calls) == 2  # primeiro aviso + lembrete após 10 min


def test_emergency_during_pause_alerts_with_priority(store, notifier):
    ts = open_hours_ts()
    attend("quero falar com a dra", NUM, store=store, notifier=notifier, now=ts)
    urgent = attend("a pele ficou branca e dói muito", NUM, store=store, notifier=notifier, now=ts + 60)
    assert notifier.calls[-1][1] == "urgente"
    assert "192" in urgent["reply_text"]


def test_echo_from_app_pauses_bot_silently(store, notifier):
    ts = time.time()
    attend("quero remarcar", NUM, store=store, notifier=notifier, now=ts)
    on_business_echo("+55 46 9911-2233", "Oi Ana, pode ser quinta?", store=store, now=ts)  # sem o 9º dígito
    reply = attend("pode sim", NUM, store=store, notifier=notifier, now=ts + 30)
    assert reply["reply_text"] == "" and len(notifier.calls) == 1
    case = store.open_case(NUM)
    assert case["status"] == "em_atendimento"
    assert any(e["who"] == "equipe" for e in store.get(case["id"])["events"])


def test_after_hours_note_on_tasks(store, notifier):
    t = attend("quero cancelar", NUM, store=store, notifier=notifier, now=closed_ts())
    assert "fora do horário" in t["reply_text"]
    g = attend("obrigada", NUM, store=store, notifier=notifier, now=closed_ts())
    assert "fora do horário" not in g["reply_text"]


def test_media_always_goes_to_team(store, notifier):
    t = attend("", NUM, message_type="image", media_id="123", has_media=True, store=store, notifier=notifier, now=open_hours_ts())
    assert t["case"]["reason"] == "media"
    events = store.get(t["case"]["id"])["events"]
    assert "media_id=123" in events[0]["text"]


# ---------- persistência
def test_number_key_normalizes_brazilian_ninth_digit():
    assert number_key("5546999112233") == number_key("+55 46 9911-2233") == "554699112233"
    assert number_key("5516988887777") == "551688887777"


def test_dedup_and_purge(store):
    assert store.first_time("wamid.1") and not store.first_time("wamid.1")
    case = store.record(NUM, action_for(_turn("quero cancelar")), patient_text="quero cancelar")
    store.set_status(case["id"], "resolvido")
    with store._conn() as con:
        con.execute("UPDATE cases SET resolved_at = ?", (time.time() - 100 * 86400,))
    assert store.purge(90) == 1 and store.get(case["id"]) is None


# ---------- painel
from app.interfaces.http import painel  # noqa: E402


class FakeSender:
    token, base, version = "t", "http://x", "v26.0"

    def __init__(self):
        self.sent = []

    def send_text(self, to, body, reply_to=None, phone_number_id=None):
        self.sent.append((to, body))
        return "wamid.OUT"


def _auth(user="equipe", pwd="segredo"):
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{pwd}".encode()).decode(), "X-Painel": "1"}


SETTINGS = attend_mod.settings()


def test_painel_needs_password(store, monkeypatch):
    assert painel.route("GET", "/painel", {}, b"", store, None, SETTINGS)[0] == 503
    monkeypatch.setenv("PAINEL_PASSWORD", "segredo")
    assert painel.route("GET", "/painel", _auth(pwd="errada"), b"", store, None, SETTINGS)[0] == 401
    status, ctype, body = painel.route("GET", "/painel", _auth(), b"", store, None, SETTINGS)
    assert status == 200 and b"Painel da recep" in body


def test_painel_flow_assume_reply_resolve(store, notifier, monkeypatch):
    monkeypatch.setenv("PAINEL_PASSWORD", "segredo")
    t = attend("quero cancelar", NUM, name="Ana", store=store, notifier=notifier, now=time.time())
    cid = t["case"]["id"]
    listed = json.loads(painel.route("GET", "/painel/api/cases", _auth(), b"", store, None, SETTINGS)[2])
    assert listed[0]["id"] == cid and listed[0]["reason_labels"] == ["Cancelamento"]
    no_header = {"Authorization": _auth()["Authorization"]}
    assert painel.route("POST", f"/painel/api/cases/{cid}/assumir", no_header, b"{}", store, None, SETTINGS)[0] == 403  # CSRF
    assert painel.route("POST", f"/painel/api/cases/{cid}/responder", _auth(), b'{"text":"oi"}', store, None, SETTINGS)[0] == 409
    sender = FakeSender()
    status, _, body = painel.route("POST", f"/painel/api/cases/{cid}/responder", _auth(), '{"text":"Cancelado, Ana!","by":"Bia"}'.encode(), store, sender, SETTINGS)
    assert status == 200 and sender.sent == [(NUM, "Cancelado, Ana!")]
    assert store.paused(NUM) and json.loads(body)["status"] == "em_atendimento"
    painel.route("POST", f"/painel/api/cases/{cid}/resolver", _auth(), b"{}", store, sender, SETTINGS)
    assert not store.paused(NUM) and store.open_case(NUM) is None
