import json
from datetime import UTC, datetime

import httpx
import pytest

from app.core.config import settings
from app.models import AuditLog, Department
from app.models.enums import Role
from app.services import assistant_service as a
from app.services import llm
from tests.test_bottlenecks import NOW, make_surge

QUESTIONS = {
    "Which department currently has the highest waiting time?": {"waiting"},
    "Why is emergency waiting time high today?": {"waiting", "bottleneck"},
    "How many beds are likely to be required tomorrow?": {"beds", "forecast"},
    "Which department is most overloaded?": {"bottleneck"},
    "Which patients are at high risk of excessive waiting?": {"risk"},
    "What is the hospital policy for emergency bed allocation?": {"policy"},
    "Emergency waiting time is high today. What are the likely reasons and what does hospital "
    "policy recommend?": {"waiting", "bottleneck", "policy"},
    "What is the forecast for the next 3 days?": {"forecast"},
    "tell me a joke": set(),
}


@pytest.mark.parametrize("question,expected", QUESTIONS.items())
def test_intent_routing(question, expected):
    assert set(a.detect_intents(question)) == expected


def test_patient_intent_and_department_lookup(db, department):
    assert "patient" in a.detect_intents("How long will patient 1024 wait?")
    assert a.find_department(db, "how is the emergency ward").id == department.id
    assert a.find_department(db, "how is the ER doing").id == department.id
    assert a.find_department(db, "how is cardiology") is None


def fake_llm(monkeypatch, replies):
    replies = list(replies)
    calls = []

    def post(path, payload, timeout):
        calls.append(path)
        if path == "/api/embed":
            raise httpx.ConnectError("no embeddings")
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(reply, Exception):
            raise reply
        return {"message": {"content": reply}}

    monkeypatch.setattr(llm, "_post", post)
    return calls


@pytest.fixture
def surge(db, department, doctor, make_patient, advance):
    make_surge(db, department, make_patient, advance)
    return db


def test_tools_return_calculated_facts(surge, department):
    facts = a.get_department_metrics(surge, NOW)
    emergency = facts["departments"][0]
    assert emergency["queue_length"] == 8 and emergency["current_wait_min"] >= 60
    assert facts["highest_wait_department"] == "Emergency"
    bottlenecks = a.get_bottlenecks(surge, NOW)
    assert bottlenecks["most_overloaded"] == "Emergency"
    assert bottlenecks["bottlenecks"][0]["suggested_actions"]
    waiting = a.get_longest_waiting(surge, NOW, limit=3)
    assert len(waiting["patients"]) == 3 and waiting["total_waiting"] == 8
    assert all(set(p) == {"patient_id", "department", "priority", "waiting_minutes"}
               for p in waiting["patients"])          # ids only: no names or contact details


def test_llm_down_returns_calculated_metrics(surge):
    out = a.answer_question(surge, "Which department has the highest waiting time?", NOW)
    assert not out["llm_used"] and "AI explanation is currently unavailable" in out["answer"]
    assert "Emergency" in out["answer"] and "queue 8" in out["answer"]
    assert out["tools_used"] == ["get_department_metrics", "get_bottlenecks"]
    assert out["data"]["get_department_metrics"]["highest_wait_department"] == "Emergency"


def test_grounded_llm_answer_is_used(surge, monkeypatch):
    waits = a.get_department_metrics(surge, NOW)["departments"][0]["current_wait_min"]
    fake_llm(monkeypatch, [json.dumps({"answer": f"Emergency has the longest wait at {waits} minutes "
                                                  f"with 8 patients queued."})])
    out = a.answer_question(surge, "Which department has the highest waiting time?", NOW)
    assert out["llm_used"] and str(waits) in out["answer"] and out["note"] is None


def test_invented_numbers_are_rejected(surge, monkeypatch):
    fake_llm(monkeypatch, [json.dumps({"answer": "Emergency waits are 87 minutes, up 233% on normal."})])
    out = a.answer_question(surge, "Which department has the highest waiting time?", NOW)
    assert not out["llm_used"] and "figures not in the data" in out["note"]
    assert "AI explanation is currently unavailable" in out["answer"]


def test_ungrounded_number_helper():
    facts = {"x": {"wait": 51.0, "pct": 75.9, "n": 54, "doctors": 3}}
    assert a.ungrounded_numbers("Wait is 51 min, +75.9%, 54 patients, 3 doctors", facts) == []
    assert a.ungrounded_numbers("Wait is 52 min", facts) == ["52"]


def test_small_numbers_are_checked_too():
    facts = {"x": {"doctors": 3, "queue": 8}}
    assert a.ungrounded_numbers("There are 9 doctors for 8 patients", facts) == ["9"]
    assert a.ungrounded_numbers("There are 3 doctors for 8 patients", facts) == []
    assert a.ungrounded_numbers("There are 0 beds", facts) == ["0"]


def test_spelled_out_numbers_are_checked():
    facts = {"x": {"doctors": 3}}
    assert a.ungrounded_numbers("Seven doctors are on duty", facts) == ["seven"]
    assert a.ungrounded_numbers("Three doctors are on duty", facts) == []
    assert a.ungrounded_numbers("No one is waiting, one of them is critical", facts) == []


def test_date_fragments_do_not_ground_numbers():
    facts = {"x": {"as_of": "2026-12-10T09:30:00+05:30", "queue": 8}}
    assert a.ungrounded_numbers("12 patients are waiting", facts) == ["12"]
    assert a.ungrounded_numbers("As of 2026-12-10T09:30:00+05:30, 8 patients wait", facts) == []


def test_rounding_and_list_markers_are_allowed():
    facts = {"x": {"wait": 51.6, "policy": "Escalate after 30 minutes."}}
    assert a.ungrounded_numbers("About 52 minutes; policy says 30 minutes.", facts) == []
    assert a.ungrounded_numbers("1. Check the queue\n2. Escalate after 30 minutes", facts) == []
    assert a.ungrounded_numbers("Waits are 99 minutes.", facts) == ["99"]


def test_a_real_figure_on_the_wrong_thing_is_not_caught():
    # Documented limit: the check looks for invented figures, not for real ones used wrongly.
    facts = {"x": {"emergency_wait": 51, "cardiology_wait": 12}}
    assert a.ungrounded_numbers("Cardiology waits 51 minutes.", facts) == []


def test_malformed_llm_output_falls_back(surge, monkeypatch):
    fake_llm(monkeypatch, ["not json at all"])
    out = a.answer_question(surge, "Which department has the highest waiting time?", NOW)
    assert not out["llm_used"] and "invalid response" in out["note"]


def test_llm_timeout_falls_back(surge, monkeypatch):
    fake_llm(monkeypatch, [httpx.ReadTimeout("slow")])
    out = a.answer_question(surge, "Which department has the highest waiting time?", NOW)
    assert not out["llm_used"] and "unavailable" in out["note"]


def test_unknown_question_gets_help_and_no_llm_call(db, monkeypatch):
    calls = fake_llm(monkeypatch, ["{}"])
    out = a.answer_question(db, "tell me a joke", NOW)
    assert out["answer"] == a.HELP and calls == []


def test_missing_data_does_not_crash(db, department):
    out = a.answer_question(db, "How many beds are likely to be required tomorrow?", NOW)
    assert "unavailable" in out["answer"] and "get_forecast" in out["answer"]
    out = a.answer_question(db, "How long will patient 999 wait?", NOW)
    assert "get_patient_wait_time: unavailable" in out["answer"]


def test_a_crashing_tool_is_contained(db, department, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(a, "get_department_metrics", boom)
    out = a.answer_question(db, "Which department has the highest waiting time?", NOW)
    assert "secret internal detail" not in json.dumps(out)
    assert "could not be calculated" in out["answer"]


def test_policy_question_uses_documents(db, monkeypatch):
    from pathlib import Path

    from app.services import rag_service as rag
    monkeypatch.setattr(settings, "documents_dir", str(Path(__file__).resolve().parents[1] / "hospital_documents"))
    rag.load_seed_documents(db)
    rag.ingest_pending(db)
    out = a.answer_question(db, "What is the hospital policy for emergency bed allocation?", NOW)
    assert out["tools_used"] == ["search_hospital_policy"]
    assert out["sources"] and out["sources"][0]["filename"] == "bed_allocation_policy.md"


def test_chat_api_rbac_validation_and_audit(client, login, db, department):
    assert client.post("/api/assistant/chat", json={"question": "How are the queues?"}).status_code == 401
    for role in (Role.DOCTOR, Role.STAFF):
        r = client.post("/api/assistant/chat", json={"question": "How are the queues?"},
                        headers=login(role))
        assert r.status_code == 403
    admin = login(Role.ADMIN)
    for bad in ({}, {"question": ""}, {"question": "x" * 501}, {"question": 5}):
        assert client.post("/api/assistant/chat", json=bad, headers=admin).status_code == 422
    r = client.post("/api/assistant/chat", json={"question": "How are the queues for patient 777?"},
                    headers=admin)
    assert r.status_code == 200 and set(r.json()) == {"answer", "intents", "tools_used", "data",
                                                       "sources", "llm_used", "note"}
    entry = db.query(AuditLog).filter_by(action="ASSISTANT_QUERY").one()
    assert "777" not in json.dumps(entry.details)            # the question text is never logged
    assert db.query(Department).count() == 1
    assert datetime.now(UTC).year >= 2026
