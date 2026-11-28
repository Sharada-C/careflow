import json
from pathlib import Path

import httpx
import pytest

from app.core.config import settings
from app.models import AuditLog, Document, DocumentChunk
from app.models.enums import Role
from app.services import embeddings, llm
from app.services import rag_service as rag

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def seeded(db, monkeypatch):
    monkeypatch.setattr(settings, "documents_dir", str(ROOT / "hospital_documents"))
    rag.load_seed_documents(db)
    rag.ingest_pending(db)
    db.commit()
    return db


def fake_llm(monkeypatch, reply, calls=None):
    def post(path, payload, timeout):
        if calls is not None:
            calls.append(path)
        if path == "/api/embed":
            raise httpx.ConnectError("no embeddings")
        return {"message": {"content": reply if isinstance(reply, str) else reply.pop(0)}}

    monkeypatch.setattr(llm, "_post", post)


# ------------------------------------------------------------------ chunking and cleaning


def test_chunks_keep_their_heading_and_drop_type_line():
    text = ("# Title\nType: policy. Synthetic.\n\n## Rules\nFirst paragraph.\n\nSecond paragraph.\n\n"
            "## Other\nThird.")
    chunks = rag.chunk_text(text)
    assert [c["heading"] for c in chunks] == ["Title", "Rules", "Other"] or \
        [c["heading"] for c in chunks][-2:] == ["Rules", "Other"]
    assert all("Type:" not in c["content"] for c in chunks)
    rules = next(c for c in chunks if c["heading"] == "Rules")
    assert rules["content"].startswith("Rules\n") and "Second paragraph." in rules["content"]


def test_long_text_is_split_and_nothing_lost():
    sentence = "The ward manager reviews discharge plans every morning. "
    chunks = rag.chunk_text("## Long\n" + sentence * 80)
    assert len(chunks) > 1
    assert all(len(c["content"]) <= rag.CHUNK_TARGET_CHARS * 2 + 50 for c in chunks)
    total = sum(c["text"].count("discharge plans") for c in chunks)
    assert total == 80


def test_clean_text_removes_control_characters():
    assert rag.clean_text("a\x00b\r\n\r\n\r\n\r\nc  d") == "ab\n\nc d"


@pytest.mark.parametrize("name,expected", [("../../etc/passwd.md", "passwd.md"),
                                           ("my policy (v2).txt", "my_policy__v2_.txt")])
def test_filenames_are_sanitised(name, expected):
    assert rag.safe_filename(name) == expected


@pytest.mark.parametrize("name", ["evil.exe", "report.pdf", ".hidden.md", "", "noext"])
def test_bad_filenames_rejected(name):
    from app.services.errors import BusinessError
    with pytest.raises(BusinessError):
        rag.safe_filename(name)


# ------------------------------------------------------------------ ingestion and retrieval


def test_ingestion_creates_chunks_with_metadata(seeded):
    docs = seeded.query(Document).all()
    assert len(docs) == 5 and all(d.status == "INGESTED" and d.ingested_at for d in docs)
    chunk = seeded.query(DocumentChunk).first()
    assert chunk.embedding_model == embeddings.HASH_MODEL and len(chunk.embedding) == embeddings.DIM
    assert chunk.meta["heading"] is not None


def test_reingest_is_idempotent_and_detects_changes(seeded):
    before = seeded.query(DocumentChunk).count()
    assert rag.load_seed_documents(seeded) == 0
    assert rag.ingest_pending(seeded)["documents_ingested"] == 0
    doc = seeded.query(Document).first()
    doc.content = doc.content + "\n\n## New\nA brand new rule about visiting hours."
    doc.content_hash, doc.status = "changed", "PENDING"
    seeded.commit()
    assert rag.ingest_pending(seeded)["documents_ingested"] == 1
    assert seeded.query(DocumentChunk).count() >= before


def test_retrieval_quality_on_eval_set(seeded):
    cases = json.loads((ROOT / "eval" / "rag_eval.json").read_text())
    top1 = top3 = 0
    for case in cases:
        files = [h["filename"] for h in rag.search(seeded, case["q"], k=3, min_score=0)]
        top1 += files[:1] == [case["doc"]]
        top3 += case["doc"] in files
    assert top3 / len(cases) >= 0.9, f"hit@3 {top3}/{len(cases)}"
    assert top1 / len(cases) >= 0.7, f"hit@1 {top1}/{len(cases)}"


def test_empty_retrieval(db, seeded):
    assert rag.search(seeded, "kubernetes cluster configuration", k=3) == []
    assert rag.search(seeded, "   ") == []
    out = rag.ask(seeded, "kubernetes cluster configuration")
    assert out["answer"] == rag.NO_ANSWER and out["sources"] == [] and not out["llm_used"]


def test_search_with_no_documents(db):
    assert rag.search(db, "emergency bed allocation") == []


def test_ollama_embeddings_are_used_when_available_and_query_falls_back(db, monkeypatch):
    monkeypatch.setattr(settings, "embedding_model", "fake-embed")

    def post(path, payload, timeout):
        assert path == "/api/embed"
        return {"embeddings": [[1.0, 0.0, 0.0] if "bed" in t.lower() else [0.0, 1.0, 0.0]
                               for t in payload["input"]]}

    monkeypatch.setattr(llm, "_post", post)
    rag.add_document(db, "beds.md", b"# Beds\nBed allocation rules for the emergency ward here.", None)
    rag.ingest_pending(db)
    assert db.query(DocumentChunk).first().embedding_model == "fake-embed"
    assert rag.search(db, "bed allocation", min_score=0.5)[0]["score"] == pytest.approx(1.0)

    def down(path, payload, timeout):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(llm, "_post", down)         # same chunks, but the query cannot be embedded
    hits = rag.search(db, "emergency bed allocation", min_score=0.3)
    assert hits and hits[0]["filename"] == "beds.md"      # lexical fallback still finds it


# ------------------------------------------------------------------ answering and LLM robustness


def test_extract_json_variants():
    assert llm.extract_json('{"a": 1}') == {"a": 1}
    assert llm.extract_json('```json\n{"a": "x"}\n```') == {"a": "x"}
    assert llm.extract_json('Sure! Here you go: {"a": {"b": "}"}} hope that helps') == {"a": {"b": "}"}}
    for junk in ("", "no json here", "{broken", "[1, 2]"):
        with pytest.raises(llm.LlmBadOutput):
            llm.extract_json(junk)


def test_answer_with_valid_llm_output_and_source(seeded, monkeypatch):
    fake_llm(monkeypatch, '{"answer": "Emergency patients get the first free bed.", "sources_used": [1]}')
    out = rag.ask(seeded, "What is the emergency bed allocation policy?")
    assert out["llm_used"] and out["answer"].startswith("Emergency patients")
    assert out["sources"][0]["filename"] == "bed_allocation_policy.md"


def test_malformed_then_valid_output_is_recovered_by_retry(seeded, monkeypatch):
    fake_llm(monkeypatch, ["total nonsense", '```json\n{"answer": "ok answer", "sources_used": [9]}\n```'])
    out = rag.ask(seeded, "What is the emergency bed allocation policy?")
    assert out["llm_used"] and out["answer"] == "ok answer"
    assert len(out["sources"]) == 1                       # invalid source number ignored


def test_persistently_malformed_output_falls_back_to_the_passage(seeded, monkeypatch):
    fake_llm(monkeypatch, "I refuse to use JSON")
    out = rag.ask(seeded, "What is the emergency bed allocation policy?")
    assert not out["llm_used"] and "unavailable" in out["answer"].lower()
    assert out["sources"][0]["filename"] == "bed_allocation_policy.md"


def test_ollama_down_falls_back_to_the_passage(seeded):
    out = rag.ask(seeded, "What is the emergency bed allocation policy?")
    assert not out["llm_used"] and out["sources"] and "Bed Allocation" in out["answer"]


# ------------------------------------------------------------------ API


def test_document_api_rbac_and_upload_flow(client, login, db, monkeypatch):
    monkeypatch.setattr(settings, "documents_dir", str(ROOT / "hospital_documents"))
    admin, staff = login(Role.ADMIN), login(Role.STAFF)
    files = {"file": ("visiting_hours.md", b"# Visiting hours\nVisitors are welcome from 4pm to 6pm.", "text/markdown")}
    assert client.post("/api/documents/upload", files=files, headers=staff).status_code == 403
    assert client.post("/api/documents/ingest", headers=staff).status_code == 403
    up = client.post("/api/documents/upload", files=files, headers=admin)
    assert up.status_code == 201 and up.json()["status"] == "PENDING"
    assert client.post("/api/documents/upload", files=files, headers=admin).status_code == 409

    ing = client.post("/api/documents/ingest", headers=admin).json()
    assert ing["documents_ingested"] == 6 and ing["seed_documents_registered"] == 5
    assert len(client.get("/api/documents", headers=staff).json()) == 6
    hits = client.post("/api/documents/search", json={"query": "visitors 4pm"}, headers=staff).json()
    assert hits[0]["filename"] == "visiting_hours.md"
    ask = client.post("/api/documents/ask", json={"question": "When can visitors come?"}, headers=staff)
    assert ask.status_code == 200 and ask.json()["sources"]
    actions = {a.action for a in db.query(AuditLog).all()}
    assert {"UPLOAD_DOCUMENT", "INGEST_DOCUMENTS"} <= actions


@pytest.mark.parametrize("name,content,status", [
    ("big.md", b"x" * 200_001, 413),
    ("binary.md", b"\xff\xfe\x00bad", 422),
    ("empty.md", b"   ", 422),
    ("script.exe", b"hello world this is not a document", 422),
])
def test_upload_rejections(client, login, name, content, status):
    r = client.post("/api/documents/upload", files={"file": (name, content, "text/plain")},
                    headers=login(Role.ADMIN))
    assert r.status_code == status


def test_document_endpoints_require_login(client):
    assert client.get("/api/documents").status_code == 401
    assert client.post("/api/documents/search", json={"query": "bed"}).status_code == 401
    assert client.post("/api/documents/ask", json={"question": "bed policy"}).status_code == 401


def test_search_validation(client, login):
    h = login(Role.STAFF)
    assert client.post("/api/documents/search", json={"query": "a"}, headers=h).status_code == 422
    assert client.post("/api/documents/search", json={"query": "ok query", "limit": 99},
                       headers=h).status_code == 422
def test_stale_chunker_version_triggers_reingest(seeded):
    chunk = seeded.query(DocumentChunk).first()
    chunk.meta = {**chunk.meta, 'chunker': 0}
    seeded.commit()
    assert rag.mark_stale_documents(seeded) == 1
    assert rag.ingest_pending(seeded)['documents_ingested'] == 1

