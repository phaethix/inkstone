"""Knowledge and lesson lifecycle: draft / approve / expire, with an audit log.

Retrieval must not quietly read an unreviewed or expired note. Every write is
an explicit, audited action, and the agent records the retrieved document
digests in the review manifest.
"""

from __future__ import annotations

import json

import pytest

from core.knowledge import KnowledgeError, KnowledgeStore
from core.lessons import LessonError, LessonStore


def _store(tmp_path) -> KnowledgeStore:
    return KnowledgeStore(tmp_path / "corpus")


def test_a_draft_is_not_retrieved_until_it_is_approved(tmp_path):
    store = _store(tmp_path)
    doc = store.add(
        title="Rain wash",
        body="Rain is a pale wash and two vertical ink lines.",
        doc_id="rain-wash",
        status="draft",
        reviewer="",
    )

    assert doc.status == "draft"
    assert store.search("rain wash") == []
    assert store.list() == []
    assert [hit.doc.id for hit in store.search("rain wash", include_draft=True)] == ["rain-wash"]

    approved = store.approve("rain-wash", reviewer="human:alice", note="reviewed sample")
    assert approved.status == "approved"
    assert approved.reviewed_by == "human:alice"
    assert [hit.doc.id for hit in store.search("rain wash")] == ["rain-wash"]


def test_expire_removes_a_document_from_retrieval_and_keeps_the_file(tmp_path):
    store = _store(tmp_path)
    store.add(title="Ink accents", body="Ink accents for a duel.", doc_id="ink-accents")
    doc = store.expire("ink-accents", actor="human:bob", reason="superseded")

    assert doc.status == "expired"
    assert doc.path.is_file()
    assert store.search("ink accents") == []
    assert [hit.doc.id for hit in store.search("ink accents", include_expired=True)] == [
        "ink-accents"
    ]


def test_expires_at_hides_a_document_without_rewriting_it(tmp_path):
    store = _store(tmp_path)
    store.add(
        title="Old palette",
        body="Old palette rule.",
        doc_id="old-palette",
        expires_at="2020-01-01T00:00:00+00:00",
    )
    assert store.search("old palette") == []
    assert [hit.doc.id for hit in store.search("old palette", include_expired=True)] == [
        "old-palette"
    ]


def test_every_lifecycle_write_appends_an_audit_row(tmp_path):
    store = _store(tmp_path)
    store.add(title="Audited", body="Audited body.", doc_id="audited", status="draft")
    store.approve("audited", reviewer="human:alice", note="ok")
    store.expire("audited", actor="human:bob", reason="old")

    rows = store.audit_log()
    assert [row["action"] for row in rows] == ["add", "approve", "expire"]
    assert rows[0]["actor"] == "human:cli"
    assert rows[1]["actor"] == "human:alice"
    assert rows[2]["reason"] == "old"
    assert all(row["ts"] and row["doc_id"] == "audited" for row in rows)


def test_unknown_document_is_a_clean_error(tmp_path):
    store = _store(tmp_path)
    with pytest.raises(KnowledgeError, match="no knowledge document"):
        store.approve("missing")


def test_lesson_audit_and_expiry(tmp_path):
    store = LessonStore(tmp_path)
    lesson = store.add(
        cue="a wide establishing panel",
        lesson="Put the figure small and low in the frame.",
        run="comic_out/demo",
        decision="redraw",
        pages=["c0000-p0000"],
        genre="general",
        approved_by="human:alice",
        expires_at="2020-01-01T00:00:00+00:00",
    )
    assert [row["action"] for row in store.audit_log()] == ["add"]
    assert store.retrieve(genre="general", query="wide establishing panel") == []

    lesson.expires_at = ""
    path = store.path_for(lesson.genre, lesson.id)
    path.write_text(json.dumps(lesson.model_dump(mode="json")), encoding="utf-8")
    assert store.retrieve(genre="general", query="wide establishing panel")

    store.retire(lesson.id, actor="human:bob", reason="no longer true")
    assert [row["action"] for row in store.audit_log()] == ["add", "retire"]
    assert store.audit_log()[-1]["reason"] == "no longer true"
    assert store.retrieve(genre="general", query="wide establishing panel") == []


def test_lesson_retire_of_a_missing_id_is_clean(tmp_path):
    with pytest.raises(LessonError, match="not found"):
        LessonStore(tmp_path).retire("missing")
