"""Agentic retrieval controller and the optional local/offline embedder."""

from __future__ import annotations

import hashlib
from pathlib import Path

from core.knowledge.agentic import AgenticRetriever
from core.knowledge.embeddings import (
    ENV_BACKEND,
    ENV_EMBEDDINGS,
    EmbeddingError,
    LocalHashEmbedder,
    backend_status,
    embedder_from_env,
    settings_from_env,
)
from core.knowledge.store import KnowledgeDoc, KnowledgeHit


class FakeStore:
    """A store double that returns scripted hits and records queries."""

    def __init__(self, script):
        self.script = list(script)
        self.queries = []

    def search(self, query, **kwargs):
        self.queries.append((query, kwargs.get("embed")))
        if not self.script:
            return []
        value = self.script.pop(0)
        if isinstance(value, Exception):
            raise value
        return value


def _doc(doc_id: str, text: str = "text") -> KnowledgeDoc:
    return KnowledgeDoc(
        id=doc_id,
        title=doc_id,
        kind="craft",
        genre="general",
        tags=(),
        path=Path(f"{doc_id}.md"),
        text=text,
        chars=len(text),
    )


def _hit(doc_id: str, score: float, text: str = "text") -> KnowledgeHit:
    return KnowledgeHit(doc=_doc(doc_id, text), score=score, retrieval="keyword")


def test_local_backend_is_offline_and_deterministic():
    settings = settings_from_env({ENV_EMBEDDINGS: "local"})
    assert settings is not None
    assert settings.backend == "local"
    embedder = embedder_from_env({ENV_EMBEDDINGS: "local"})
    assert isinstance(embedder, LocalHashEmbedder)
    first = embedder("rain at the ferry")
    second = embedder("rain at the ferry")
    assert len(first) == 256
    assert list(first) == list(second)
    assert any(value > 0 for value in first)
    assert backend_status({ENV_BACKEND: "local"})["mode"] == "embedding"
    assert backend_status({ENV_BACKEND: "local"})["backend"] == "local"


def test_unknown_backend_is_a_configuration_error():
    try:
        settings_from_env({ENV_EMBEDDINGS: "mystery"})
    except EmbeddingError as exc:
        assert "unknown embedding backend" in str(exc)
    else:
        raise AssertionError("unknown backend must fail loudly")


def test_controller_retries_with_a_reformulated_query_then_stops_sufficient():
    store = FakeStore([[], [_hit("weather", 0.8), _hit("street", 0.7)]])

    def reformulate(query, round_number, context_terms):
        assert context_terms == ("rain",)
        return f"{query} rain"

    result = AgenticRetriever(
        store,
        max_rounds=2,
        min_docs=2,
        min_score=0.2,
        reformulate=reformulate,
    ).run("lonely weather", context_terms=("rain",))

    assert [row.query for row in result.rounds] == ["lonely weather", "lonely weather rain"]
    assert [row.decision for row in result.rounds] == ["retry", "sufficient"]
    assert result.stop_reason == "sufficient"
    assert [hit.doc.id for hit in result.hits] == ["weather", "street"]
    expected = "sha256:" + hashlib.sha256(b"text").hexdigest()
    assert [row.digests for row in result.rounds][1] == [expected, expected]


def test_controller_records_max_rounds_and_merges_unique_hits():
    store = FakeStore([[_hit("one", 0.3)], [_hit("one", 0.5), _hit("two", 0.4)]])

    result = AgenticRetriever(
        store,
        max_rounds=2,
        min_docs=3,
        min_score=0.2,
        reformulate=lambda query, round_number, terms: f"{query} more",
    ).run("scene")

    assert len(result.rounds) == 2
    assert result.rounds[-1].decision == "stopped"
    assert result.stop_reason == "max_rounds"
    assert [hit.doc.id for hit in result.hits] == ["one", "two"]
    assert result.hits[0].score == 0.5


def test_controller_falls_back_to_keyword_when_embedding_fails():
    store = FakeStore([EmbeddingError("server unavailable"), [_hit("weather", 0.9)]])

    result = AgenticRetriever(
        store,
        embed=lambda text: [1.0],
        backend="http",
        max_rounds=1,
        min_docs=1,
    ).run("rain")

    assert result.stop_reason == "sufficient"
    assert result.backend == "keyword"
    assert result.rounds[0].backend == "keyword"
    assert "server unavailable" in result.rounds[0].fallback
    assert result.rounds[0].doc_ids == ["weather"]


def test_controller_without_embeddings_matches_keyword_behavior():
    store = FakeStore([[_hit("ink", 0.8)]])

    result = AgenticRetriever(store, max_rounds=2, min_docs=1).run("ink wash")

    assert result.backend == "keyword"
    assert result.rounds[0].backend == "keyword"
    assert store.queries == [("ink wash", None)]
