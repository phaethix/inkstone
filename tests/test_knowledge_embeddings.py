"""Optional embedding retrieval: explicit config, fake provider, keyword default."""

from __future__ import annotations

import json

import pytest

from core.agent.state import AgentState
from core.agent.tools import Decision, _retrieve_knowledge
from core.knowledge.embeddings import (
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_EMBEDDINGS,
    ENV_MODEL,
    EmbeddingError,
    OpenAICompatibleEmbedder,
    backend_status,
    embedder_from_env,
    settings_from_env,
)
from core.knowledge.store import KnowledgeStore


def _env(**values: str) -> dict[str, str]:
    return {key: value for key, value in values.items()}


def test_embeddings_are_off_by_default():
    assert settings_from_env({}) is None
    assert embedder_from_env({}) is None
    assert backend_status({})["mode"] == "keyword"


def test_enabled_but_incomplete_configuration_is_an_error():
    with pytest.raises(EmbeddingError, match=ENV_BASE_URL):
        settings_from_env({ENV_EMBEDDINGS: "1", ENV_MODEL: "embed"})
    with pytest.raises(EmbeddingError, match=ENV_MODEL):
        settings_from_env({ENV_EMBEDDINGS: "1", ENV_BASE_URL: "http://local/v1"})


def test_openai_compatible_embedder_posts_and_parses(monkeypatch):
    posted: dict = {}

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"data": [{"embedding": [0.25, 1, 0.5]}]}

    def fake_post(url, **kwargs):
        posted.update({"url": url, **kwargs})
        return Response()

    monkeypatch.setattr("core.knowledge.embeddings.requests.post", fake_post)
    settings = settings_from_env(
        {
            ENV_EMBEDDINGS: "1",
            ENV_BASE_URL: "https://example.test/v1",
            ENV_MODEL: "embed-small",
            ENV_API_KEY: "secret",
        }
    )
    assert settings is not None
    embedder = OpenAICompatibleEmbedder(settings)
    vector = embedder("a rainy ferry")

    assert vector == [0.25, 1.0, 0.5]
    assert posted["url"] == "https://example.test/v1/embeddings"
    assert posted["json"] == {"model": "embed-small", "input": "a rainy ferry"}
    assert posted["headers"]["Authorization"] == "Bearer secret"


def _corpus(tmp_path):
    root = tmp_path / "knowledge"
    root.mkdir()
    (root / "weather.md").write_text(
        "---\n"
        "id: weather\n"
        "title: Weather and wet streets\n"
        "kind: style\n"
        "genre: general\n"
        "status: approved\n"
        "---\n\n"
        "Rain makes the paper grey and the street reflective; keep the palette cold.\n",
        encoding="utf-8",
    )
    (root / "draft.md").write_text(
        "---\n"
        "id: draft\n"
        "title: Unreviewed rain note\n"
        "kind: craft\n"
        "genre: general\n"
        "status: draft\n"
        "---\n\n"
        "draft rain note that must not be retrieved\n",
        encoding="utf-8",
    )
    return root


def _fake_embed(text: str) -> list[float]:
    low = text.lower()
    if any(word in low for word in ("rain", "wet", "storm", "lonely", "melancholy")):
        return [1.0, 0.0]
    if "face" in low or "hair" in low:
        return [0.0, 1.0]
    return [0.1, 0.1]


def test_embedding_search_can_find_a_document_without_keyword_overlap(tmp_path, monkeypatch):
    root = _corpus(tmp_path)
    monkeypatch.setenv("INKSTONE_KNOWLEDGE_DIR", str(root))
    store = KnowledgeStore(root)

    keyword = store.search("lonely melancholy")
    assert [hit.doc.id for hit in keyword] == []
    hits = store.search("lonely melancholy", embed=_fake_embed)

    assert [hit.doc.id for hit in hits] == ["weather"]
    assert hits[0].retrieval == "embedding"
    # Drafts are excluded on the vector path exactly as on the keyword path.
    assert all(hit.doc.id != "draft" for hit in hits)


def _agent_state(tmp_path) -> AgentState:
    return AgentState(
        source_text="She waits at the rail.",
        source_path="story.txt",
        out_dir=str(tmp_path),
    )


def test_agent_retrieve_records_embedding_rounds_and_provenance(tmp_path, monkeypatch):
    root = _corpus(tmp_path)
    monkeypatch.setenv("INKSTONE_KNOWLEDGE_DIR", str(root))
    monkeypatch.setattr(
        "core.knowledge.embeddings.embedder_from_env", lambda environ=None: _fake_embed
    )

    state = _agent_state(tmp_path)
    observation = _retrieve_knowledge(
        state, Decision(action="retrieve_knowledge", knowledge_query="lonely weather")
    )

    assert "via embedding" in observation
    assert [ref.doc_id for ref in state.knowledge_refs] == ["weather"]
    assert state.knowledge_refs[0].retrieval == "embedding"
    assert state.knowledge_mode == "embedding"
    assert state.knowledge_rounds[-1].retrieval == "embedding"
    assert state.knowledge_rounds[-1].doc_ids == ["weather"]
    assert state.knowledge_rounds[-1].digest.startswith("sha256:")
    assert "Weather and wet streets" in state.knowledge_notes


def test_agent_retrieve_falls_back_to_keyword_when_embeddings_fail(tmp_path, monkeypatch):
    root = _corpus(tmp_path)
    monkeypatch.setenv("INKSTONE_KNOWLEDGE_DIR", str(root))

    def failing(environ=None):
        raise EmbeddingError("server unavailable")

    monkeypatch.setattr("core.knowledge.embeddings.embedder_from_env", failing)
    state = _agent_state(tmp_path)
    observation = _retrieve_knowledge(
        state, Decision(action="retrieve_knowledge", knowledge_query="rain paper")
    )

    assert "keyword fallback" in observation
    assert state.knowledge_refs and state.knowledge_refs[0].retrieval == "keyword"
    round_row = state.knowledge_rounds[-1]
    assert round_row.retrieval == "keyword_fallback"
    assert round_row.error == "server unavailable"


def test_retrieve_again_keeps_prior_provenance_and_appends_a_round(tmp_path, monkeypatch):
    root = _corpus(tmp_path)
    monkeypatch.setenv("INKSTONE_KNOWLEDGE_DIR", str(root))
    monkeypatch.setattr(
        "core.knowledge.embeddings.embedder_from_env", lambda environ=None: _fake_embed
    )
    state = _agent_state(tmp_path)

    _retrieve_knowledge(
        state,
        Decision(
            action="retrieve_knowledge",
            knowledge_query="lonely weather",
            knowledge_max_rounds=1,
        ),
    )
    _retrieve_knowledge(
        state,
        Decision(
            action="retrieve_knowledge",
            knowledge_query="character face hair",
            knowledge_max_rounds=1,
        ),
    )

    assert len(state.knowledge_rounds) == 2
    assert [entry.round for entry in state.knowledge_rounds] == [1, 2]
    # The first document remains in the merged provenance set; the second
    # query's notes are the latest plan input.
    assert "weather" in [ref.doc_id for ref in state.knowledge_refs]
    assert state.knowledge_rounds[-1].query == "character face hair"


def test_backend_status_never_prints_the_key(monkeypatch):
    status = backend_status(
        {
            ENV_EMBEDDINGS: "1",
            ENV_BASE_URL: "https://example.test/v1",
            ENV_MODEL: "embed-small",
            ENV_API_KEY: "super-secret",
        }
    )
    assert status["configured"] is True
    assert "super-secret" not in json.dumps(status)


def test_agent_can_use_the_local_offline_backend(tmp_path, monkeypatch):
    root = _corpus(tmp_path)
    monkeypatch.setenv("INKSTONE_KNOWLEDGE_DIR", str(root))
    monkeypatch.setenv("INKSTONE_KNOWLEDGE_EMBEDDINGS", "local")
    state = _agent_state(tmp_path)

    _retrieve_knowledge(
        state,
        Decision(
            action="retrieve_knowledge",
            knowledge_query="rain paper street",
            knowledge_max_rounds=1,
        ),
    )

    assert state.knowledge_mode == "local"
    assert state.knowledge_refs
    assert state.knowledge_rounds[-1].backend == "local"
    assert state.knowledge_rounds[-1].retrieval == "local"
