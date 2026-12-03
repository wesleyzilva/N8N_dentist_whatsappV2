"""Fase 6 · opt-out persistente: depois de "parar", silêncio até o paciente pedir para voltar."""

from app.infrastructure.memory.opt_out_store import OptOutStore, default_opt_out_store, is_opt_in
from app.infrastructure.memory.patient_cache import reset_default_patient_cache
from app.interfaces.http.intent_service import run_turn

NUM = "5546999112233"


def test_store_hashes_and_persists(tmp_path):
    path = tmp_path / "o.sqlite3"
    s = OptOutStore(path)
    s.add("+55 (46) 99911-2233")
    assert OptOutStore(path).contains(NUM)  # sobrevive a "reinício"
    assert NUM not in path.read_bytes().decode("latin-1")  # só o hash fica no arquivo
    s.remove(NUM)
    assert not s.contains(NUM)


def test_opt_out_then_silence_then_opt_in():
    reset_default_patient_cache()
    first = run_turn("turn", "parar", NUM)
    assert first["intent"] == "OPT_OUT" and first["reply_text"]
    reset_default_patient_cache()  # sessão expirou (TTL)
    again = run_turn("turn", "oi, tudo bem?", NUM)
    assert again["intent"] == "OPT_OUT_SILENT" and again["reply_text"] == ""
    back = run_turn("turn", "quero receber mensagens de novo", NUM)
    assert back["intent"] != "OPT_OUT_SILENT" and back["reply_text"]
    assert not default_opt_out_store().contains(NUM)


def test_simulation_never_persists():
    run_turn("simulate", "parar", NUM)
    assert not default_opt_out_store().contains(NUM)


def test_is_opt_in_phrases():
    assert is_opt_in("Quero voltar a receber")
    assert not is_opt_in("oi")
    assert not is_opt_in("não quero receber")


def test_sessions_survive_restart_and_expire(tmp_path):
    from app.infrastructure.memory.patient_cache import SQLitePatientCache

    path = str(tmp_path / "s.sqlite3")
    first = SQLitePatientCache(path, ttl_seconds=60)
    first.put(NUM, {"unit_id": "pato-branco", "unit_confirmed": True})
    again = SQLitePatientCache(path, ttl_seconds=60)  # serviço reiniciou
    assert again.get(NUM) == {"unit_id": "pato-branco", "unit_confirmed": True}
    assert NUM not in open(path, "rb").read().decode("latin-1")  # só o hash do número
    expired = SQLitePatientCache(path, ttl_seconds=0)
    assert expired.get(NUM) is None
    again.put(NUM, {"x": 1})
    again.delete(NUM)
    assert again.get(NUM) is None
