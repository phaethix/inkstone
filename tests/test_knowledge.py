"""Scene-knowledge store: Markdown front matter, keyword retrieval, explicit vectors."""

from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

import pytest

from core.knowledge import (
    ENV_KNOWLEDGE_DIR,
    KINDS,
    MAX_SCENE_NOTES_CHARS,
    KnowledgeError,
    KnowledgeStore,
    default_store,
    format_scene_notes,
    search_scene_notes,
)
from core.knowledge import store as knowledge_store
from core.knowledge.cli import add_parser, run


def _write(root: Path, name: str, front: str, body: str) -> Path:
    """Write one corpus file; ``front`` is the front matter without the ``---`` fences."""
    path = root / name
    path.write_text(f"---\n{front.strip()}\n---\n\n{body.strip()}\n", encoding="utf-8")
    return path


def _corpus(tmp_path: Path) -> Path:
    root = tmp_path / "corpus"
    root.mkdir()
    return root


def _front(doc_id: str, *, title: str, kind: str, genre: str, tags: str = "") -> str:
    lines = [f"id: {doc_id}", f"title: {title}", f"kind: {kind}", f"genre: {genre}"]
    if tags:
        lines.append(f"tags: {tags}")
    return "\n".join(lines)


def test_front_matter_is_parsed_into_the_document_fields(tmp_path):
    root = _corpus(tmp_path)
    body = "Ink wash sets the value ladder for a page."
    _write(
        root,
        "one.md",
        _front(
            "doc-one",
            title="A title",
            kind="style",
            genre="wuxia",
            tags="[ink, 水墨]",
        ),
        body,
    )

    docs = KnowledgeStore(root).list()

    assert [doc.id for doc in docs] == ["doc-one"]
    doc = docs[0]
    assert doc.title == "A title"
    assert doc.kind == "style"
    assert doc.genre == "wuxia"
    assert doc.tags == ("ink", "水墨")
    assert doc.text == body
    assert doc.chars == len(body)
    assert doc.path.name == "one.md" and doc.path.is_file()


def test_missing_id_and_title_fall_back_to_filename_and_heading(tmp_path):
    root = _corpus(tmp_path)
    _write(root, "derived-id.md", "kind: craft", "# Heading title\n\nBody text.")

    doc = KnowledgeStore(root).list()[0]

    assert doc.id == "derived-id"
    assert doc.title == "Heading title"
    assert doc.genre == "general"


def test_malformed_documents_are_skipped_with_a_warning(tmp_path, caplog):
    root = _corpus(tmp_path)
    _write(root, "good.md", _front("good", title="Good", kind="craft", genre="general"), "Body.")
    (root / "no-front.md").write_text("Just prose, no front matter.\n", encoding="utf-8")
    _write(root, "bad-kind.md", _front("bad-kind", title="B", kind="legend", genre="general"), "x")
    _write(root, "bad-id.md", _front("Bad Id", title="B", kind="craft", genre="general"), "x")
    (root / "unclosed.md").write_text("---\nid: unclosed\nkind: craft\n\nbody\n", encoding="utf-8")
    (root / "binary.md").write_bytes(b"---\nid: binary\nkind: craft\n---\n\xff\xfe\x00")

    with caplog.at_level(logging.WARNING, logger="core.knowledge.store"):
        docs = KnowledgeStore(root).list()

    assert [doc.id for doc in docs] == ["good"]
    assert caplog.text.count("skipping knowledge doc") >= 4


def test_corpus_readme_is_not_a_document_and_duplicate_ids_are_dropped(tmp_path, caplog):
    root = _corpus(tmp_path)
    (root / "README.md").write_text("# Corpus docs, not a document\n", encoding="utf-8")
    _write(root, "a.md", _front("same-id", title="First", kind="craft", genre="general"), "one")
    _write(root, "b.md", _front("same-id", title="Second", kind="craft", genre="general"), "two")

    with caplog.at_level(logging.WARNING, logger="core.knowledge.store"):
        docs = KnowledgeStore(root).list()

    assert [doc.id for doc in docs] == ["same-id"]
    assert docs[0].title == "First"
    assert "duplicate knowledge doc id" in caplog.text


def test_shipped_sample_corpus_parses():
    root = knowledge_store.DEFAULT_ROOT
    if not root.is_dir():
        pytest.skip("sample corpus only exists in a source checkout")
    docs = KnowledgeStore(root).list()

    assert docs, "the shipped sample corpus must contain documents"
    assert all(doc.kind in KINDS for doc in docs)
    assert all(doc.chars > 0 for doc in docs)
    assert all(doc.title for doc in docs)


def test_keyword_ranking_prefers_documents_with_more_overlap(tmp_path):
    root = _corpus(tmp_path)
    _write(root, "a.md", _front("doc-a", title="First", kind="craft", genre="general"), "ink wash")
    _write(
        root,
        "b.md",
        _front("doc-b", title="Second", kind="craft", genre="general"),
        "ink line weight",
    )
    _write(
        root,
        "c.md",
        _front("doc-c", title="Third", kind="craft", genre="general"),
        "ink wash lettering caption bubble rhythm panel page",
    )

    hits = KnowledgeStore(root).search("ink wash", genre="general")

    assert [hit.doc.id for hit in hits] == ["doc-a", "doc-b", "doc-c"]
    assert hits[0].score > hits[1].score > hits[2].score
    assert hits[0].matched == ("ink", "wash")
    assert all(hit.retrieval == "keyword" for hit in hits)


def test_cjk_query_matches_by_bigram(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root,
        "cjk.md",
        _front("cjk-ink", title="水墨样式", kind="style", genre="wuxia"),
        "留白是构图，不是空白。墨色分五层。",
    )
    _write(
        root,
        "other.md",
        _front("rain", title="Rain", kind="craft", genre="wuxia"),
        "Rain at night.",
    )

    hits = KnowledgeStore(root).search("留白 构图", genre="wuxia")

    assert [hit.doc.id for hit in hits] == ["cjk-ink"]
    assert "留白" in hits[0].matched
    assert "构图" in hits[0].matched
    assert KnowledgeStore(root).search("渡口", genre="wuxia") == []


def test_kind_and_genre_filters_with_the_general_fallback(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root,
        "wuxia.md",
        _front("d-wuxia", title="W", kind="style", genre="wuxia"),
        "ink wash ladder",
    )
    _write(
        root,
        "general.md",
        _front("d-general", title="G", kind="cast", genre="general"),
        "ink wash locks",
    )
    _write(
        root,
        "scifi.md",
        _front("d-scifi", title="S", kind="craft", genre="scifi"),
        "ink wash laser",
    )
    store = KnowledgeStore(root)

    def ids(**kwargs) -> list[str]:
        return sorted(hit.doc.id for hit in store.search("ink wash", **kwargs))

    assert ids() == ["d-general", "d-scifi", "d-wuxia"]
    assert ids(genre="wuxia") == ["d-general", "d-wuxia"]
    assert ids(genre="scifi") == ["d-general", "d-scifi"]
    # An explicit general query reads general documents only.
    assert ids(genre="general") == ["d-general"]
    assert ids(kind="cast") == ["d-general"]
    with pytest.raises(KnowledgeError, match="unknown knowledge kind"):
        store.search("ink wash", kind="legend")


def test_list_filters_exactly_and_rejects_an_unknown_kind(tmp_path):
    root = _corpus(tmp_path)
    _write(root, "wuxia.md", _front("d-wuxia", title="W", kind="style", genre="wuxia"), "one")
    _write(root, "general.md", _front("d-general", title="G", kind="cast", genre="general"), "two")
    store = KnowledgeStore(root)

    assert [doc.id for doc in store.list(kind="style")] == ["d-wuxia"]
    # list() is an exact filter; the general fallback belongs to search().
    assert [doc.id for doc in store.list(genre="wuxia")] == ["d-wuxia"]
    assert [doc.id for doc in store.list(genre="general")] == ["d-general"]
    with pytest.raises(KnowledgeError):
        store.list(kind="legend")


def test_empty_or_unrelated_queries_return_nothing(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root, "a.md", _front("doc-a", title="A", kind="craft", genre="general"), "ink wash ladder"
    )
    store = KnowledgeStore(root)

    assert store.search("quantum chromodynamics") == []
    assert store.search("") == []
    assert store.search("   ") == []
    assert store.search("ink wash", max_chars=0) == []
    assert store.search("ink wash", limit=0) == []


def test_max_chars_caps_the_summed_excerpt_budget(tmp_path):
    root = _corpus(tmp_path)
    body = "ink " * 100
    _write(root, "a.md", _front("doc-a", title="One", kind="craft", genre="general"), body)
    _write(root, "b.md", _front("doc-b", title="Two", kind="craft", genre="general"), body)
    store = KnowledgeStore(root)
    budget = knowledge_store.MAX_EXCERPT_CHARS

    assert len(store.search("ink", max_chars=budget)) == 1
    assert len(store.search("ink", max_chars=budget * 2)) == 2
    assert store.search("ink", max_chars=budget - 1) == []
    assert len(store.search("ink", limit=1, max_chars=budget * 4)) == 1


def test_add_writes_front_matter_and_round_trips_through_list_and_search(tmp_path):
    root = tmp_path / "corpus"  # deliberately missing: add() must create it
    store = KnowledgeStore(root)
    body = "Rain is a pale wash and two vertical lines on the paper."

    doc = store.add(
        title="Rain on the ferry",
        body=body,
        kind="style",
        genre="wuxia",
        tags=("rain", "wash"),
        doc_id="rain-ferry",
    )

    path = root / "rain-ferry.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    assert "kind: style" in text and "genre: wuxia" in text and "tags: rain, wash" in text

    assert doc.id == "rain-ferry" and doc.chars == len(body)
    listed = store.list(kind="style", genre="wuxia")
    assert [entry.id for entry in listed] == ["rain-ferry"]
    assert listed[0].tags == ("rain", "wash")

    hits = store.search("rain wash", genre="wuxia")
    assert [hit.doc.id for hit in hits] == ["rain-ferry"]

    index = json.loads(store.index_path.read_text(encoding="utf-8"))
    assert [entry["id"] for entry in index["docs"]] == ["rain-ferry"]


def test_add_rejects_bad_input_and_duplicate_ids(tmp_path):
    root = _corpus(tmp_path)
    store = KnowledgeStore(root)
    store.add(title="One", body="Body.", doc_id="dup", kind="craft")

    with pytest.raises(KnowledgeError, match="needs a title"):
        store.add(title="  ", body="Body.")
    with pytest.raises(KnowledgeError, match="needs a body"):
        store.add(title="Title", body="   ")
    with pytest.raises(KnowledgeError, match="unknown knowledge kind"):
        store.add(title="Title", body="Body.", kind="legend")
    with pytest.raises(KnowledgeError, match="knowledge doc id must be"):
        store.add(title="Title", body="Body.", doc_id="Not An Id")
    with pytest.raises(KnowledgeError, match="already exists"):
        store.add(title="Title", body="Body.", doc_id="dup")


def test_explicit_root_and_env_win_over_the_sample_corpus(tmp_path, monkeypatch):
    sample = tmp_path / "sample"
    sample.mkdir()
    monkeypatch.setattr(knowledge_store, "DEFAULT_ROOT", sample)
    explicit = tmp_path / "explicit"

    assert default_store(explicit).root == explicit
    assert KnowledgeStore(explicit).root == explicit

    monkeypatch.delenv(ENV_KNOWLEDGE_DIR, raising=False)
    assert KnowledgeStore().root == sample
    assert default_store().root == sample

    configured = tmp_path / "configured"
    monkeypatch.setenv(ENV_KNOWLEDGE_DIR, str(configured))
    assert KnowledgeStore().root == configured
    assert KnowledgeStore(explicit).root == explicit


def test_missing_sample_corpus_falls_back_to_a_writable_data_dir(tmp_path, monkeypatch):
    monkeypatch.delenv(ENV_KNOWLEDGE_DIR, raising=False)
    monkeypatch.setattr(knowledge_store, "DEFAULT_ROOT", tmp_path / "no-docs-knowledge")
    monkeypatch.setattr(knowledge_store, "data_dir", lambda: tmp_path / "data")
    store = KnowledgeStore()

    assert store.root == tmp_path / "data" / "knowledge"
    assert not store.root.exists()
    assert store.list() == []
    assert store.search("rain wash") == []

    doc = store.add(title="User note", body="Authored outside a checkout.")

    assert store.root.is_dir()
    assert store.search("authored checkout")[0].doc.id == doc.id


_DIMS = ("ink", "identity", "letter", "rhythm")


def _fake_embed(text: str) -> list[float]:
    """Deterministic, offline stand-in for a provider embedding."""
    low = (text or "").lower()
    return [float(low.count(term)) for term in _DIMS]


def test_keyword_search_is_the_default_and_writes_nothing(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root, "ink.md", _front("ink-wash", title="Ink", kind="style", genre="general"), "ink wash"
    )
    store = KnowledgeStore(root)

    hits = store.search("ink wash")

    assert hits and all(hit.retrieval == "keyword" for hit in hits)
    assert not store.index_path.exists()


def test_embedding_search_is_explicit_and_reuses_its_cache(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root,
        "ink.md",
        _front("ink-wash", title="Ink", kind="style", genre="general"),
        "ink wash value",
    )
    _write(
        root,
        "cast.md",
        _front("cast-locks", title="Cast", kind="cast", genre="general"),
        "identity scar hair",
    )
    store = KnowledgeStore(root)
    calls: list[str] = []

    def embed(text: str) -> list[float]:
        calls.append(text)
        return _fake_embed(text)

    hits = store.search("ink wash", embed=embed)

    assert [hit.doc.id for hit in hits] == ["ink-wash"]
    assert hits[0].retrieval == "embedding"
    assert hits[0].matched == ()
    assert hits[0].score == pytest.approx(1.0)
    assert calls[0] == "ink wash"
    cache = json.loads(store.index_path.read_text(encoding="utf-8"))["embeddings"]
    assert set(cache) == {"ink-wash", "cast-locks"}

    calls.clear()
    again = store.search("ink wash", embed=embed)
    assert [hit.doc.id for hit in again] == ["ink-wash"]
    # Only the query is embedded; both document vectors came from the cache.
    assert calls == ["ink wash"]


def test_malformed_index_is_rebuilt_instead_of_crashing(tmp_path, caplog):
    root = _corpus(tmp_path)
    _write(
        root, "ink.md", _front("ink-wash", title="Ink", kind="style", genre="general"), "ink wash"
    )
    _write(
        root,
        "cast.md",
        _front("cast-locks", title="Cast", kind="cast", genre="general"),
        "identity scar",
    )
    store = KnowledgeStore(root)
    store.index_path.write_text("{not json at all", encoding="utf-8")

    with caplog.at_level(logging.WARNING, logger="core.knowledge.store"):
        hits = store.search("ink wash", embed=_fake_embed)

    assert [hit.doc.id for hit in hits] == ["ink-wash"]
    rebuilt = json.loads(store.index_path.read_text(encoding="utf-8"))
    assert rebuilt["embeddings"]
    assert "unreadable knowledge index" in caplog.text


def test_reindex_drops_vectors_whose_document_text_changed(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root, "ink.md", _front("ink-wash", title="Ink", kind="style", genre="general"), "ink wash"
    )
    _write(
        root,
        "cast.md",
        _front("cast-locks", title="Cast", kind="cast", genre="general"),
        "identity scar",
    )
    store = KnowledgeStore(root)
    store.search("ink wash", embed=_fake_embed)
    assert set(json.loads(store.index_path.read_text(encoding="utf-8"))["embeddings"]) == {
        "ink-wash",
        "cast-locks",
    }

    _write(
        root,
        "cast.md",
        _front("cast-locks", title="Cast", kind="cast", genre="general"),
        "identity lock",
    )
    path = store.reindex()
    embeddings = json.loads(path.read_text(encoding="utf-8"))["embeddings"]

    assert set(embeddings) == {"ink-wash"}


def test_reindex_on_a_malformed_index_writes_a_clean_one(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root, "ink.md", _front("ink-wash", title="Ink", kind="style", genre="general"), "ink wash"
    )
    store = KnowledgeStore(root)
    store.index_path.write_text("[]", encoding="utf-8")

    path = store.reindex()

    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["docs"][0]["id"] == "ink-wash"
    assert payload["embeddings"] == {}


def test_reindex_is_a_pure_function_of_the_corpus(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root, "ink.md", _front("ink-wash", title="Ink", kind="style", genre="general"), "ink wash"
    )
    store = KnowledgeStore(root)

    first = store.reindex().read_text(encoding="utf-8")
    second = store.reindex().read_text(encoding="utf-8")

    assert first == second


def test_format_scene_notes_empty_and_non_empty(tmp_path):
    assert format_scene_notes([]) == ""

    root = _corpus(tmp_path)
    body = "# Ink wash style\n\nink wash value"
    _write(
        root,
        "ink.md",
        _front("ink-wash", title="Ink wash style", kind="style", genre="general"),
        body,
    )
    hits = KnowledgeStore(root).search("ink wash")

    block = format_scene_notes(hits)

    assert block.startswith("Scene knowledge (comic craft reference; apply only when relevant):")
    bullet_lines = block.splitlines()[1:]
    assert len(bullet_lines) == len(hits)
    assert bullet_lines[0].startswith("- Ink wash style [ink-wash]: ")
    # The leading heading that repeats the title is not repeated in the excerpt.
    assert bullet_lines[0].endswith(": ink wash value")


def test_format_scene_notes_stays_bounded(tmp_path):
    root = _corpus(tmp_path)
    for index in range(8):
        _write(
            root,
            f"doc-{index}.md",
            _front(f"doc-{index}", title=f"Note {index}", kind="craft", genre="general"),
            "ink " * 100,
        )
    hits = KnowledgeStore(root).search("ink", limit=8, max_chars=100_000)
    assert len(hits) == 8

    block = format_scene_notes(hits)

    assert len(block) <= MAX_SCENE_NOTES_CHARS
    assert len(block.splitlines()) < 8


def test_search_scene_notes_uses_the_default_general_genre(tmp_path):
    root = _corpus(tmp_path)
    _write(
        root,
        "general.md",
        _front("note-general", title="G", kind="craft", genre="general"),
        "ink wash",
    )
    _write(
        root, "wuxia.md", _front("note-wuxia", title="W", kind="craft", genre="wuxia"), "ink wash"
    )
    store = KnowledgeStore(root)

    assert [hit.doc.id for hit in search_scene_notes("ink wash", store=store)] == ["note-general"]
    hits = search_scene_notes("ink wash", genre="wuxia", store=store)
    assert sorted(hit.doc.id for hit in hits) == ["note-general", "note-wuxia"]
    assert search_scene_notes("ink wash", store=KnowledgeStore(tmp_path / "empty")) == []


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    add_parser(parser.add_subparsers(dest="command", required=True))
    return parser


def test_cli_list_and_search_json(tmp_path, capsys):
    root = _corpus(tmp_path)
    _write(
        root,
        "ink.md",
        _front("ink-wash", title="Ink wash", kind="style", genre="general"),
        "ink wash",
    )
    parser = _parser()

    args = parser.parse_args(["knowledge", "list", "--root", str(root), "--format", "json"])
    assert run(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["root"] == str(root)
    assert [doc["id"] for doc in payload["docs"]] == ["ink-wash"]
    assert set(payload["docs"][0]) == {
        "id",
        "title",
        "kind",
        "genre",
        "tags",
        "path",
        "chars",
        "status",
        "reviewed_by",
        "reviewed_at",
        "expires_at",
        "digest",
    }

    args = parser.parse_args(
        ["knowledge", "search", "ink", "wash", "--root", str(root), "--format", "json"]
    )
    assert run(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert set(payload) == {"root", "hits"}
    hit = payload["hits"][0]
    assert set(hit) == {"doc", "score", "matched", "retrieval"}
    assert hit["doc"]["id"] == "ink-wash"
    assert hit["retrieval"] == "keyword"
    assert hit["matched"] == ["ink", "wash"]


def test_cli_add_then_index_json(tmp_path, capsys):
    root = tmp_path / "corpus"
    parser = _parser()

    args = parser.parse_args(
        [
            "knowledge",
            "add",
            "--root",
            str(root),
            "--format",
            "json",
            "--title",
            "A note",
            "--body",
            "Ink wash is a value ladder.",
            "--kind",
            "craft",
            "--genre",
            "wuxia",
            "--tag",
            "ink",
        ]
    )
    assert run(args) == 0
    payload = json.loads(capsys.readouterr().out)
    doc = payload["doc"]
    assert doc["title"] == "A note"
    assert doc["genre"] == "wuxia"
    assert doc["tags"] == ["ink"]
    assert (root / f"{doc['id']}.md").is_file()

    args = parser.parse_args(["knowledge", "index", "--root", str(root), "--format", "json"])
    assert run(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert Path(payload["index"]).is_file()


def test_cli_reports_errors_on_stderr_without_a_traceback(tmp_path, capsys):
    root = _corpus(tmp_path)
    parser = _parser()
    base = ["knowledge", "add", "--root", str(root), "--title", "T", "--body", "B", "--id", "dup"]
    assert run(parser.parse_args(base)) == 0
    capsys.readouterr()

    assert run(parser.parse_args(base)) == 2
    assert "already exists" in capsys.readouterr().err

    missing = parser.parse_args(["knowledge", "add", "--root", str(root), "--title", "T"])
    assert run(missing) == 2
    assert "pass --body or --body-file" in capsys.readouterr().err
