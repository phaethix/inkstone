"""``inkstone knowledge`` — inspect and extend the local scene-knowledge corpus.

The corpus is Markdown under ``docs/knowledge`` (or ``$INKSTONE_KNOWLEDGE_DIR``)
and every command here is offline: nothing calls a model, and ``search`` uses
keyword retrieval only. Vectors are opt-in from Python, never from this CLI.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from core.knowledge import (
    DEFAULT_GENRE,
    DEFAULT_KIND,
    KINDS,
    KnowledgeDoc,
    KnowledgeError,
    KnowledgeHit,
    KnowledgeStore,
)

FORMATS = ("text", "json")


def _add_output_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--root",
        default=None,
        help=(
            "Corpus directory (default: $INKSTONE_KNOWLEDGE_DIR, else docs/knowledge "
            "in a checkout, else <data dir>/knowledge)"
        ),
    )
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="text",
        help="Output format (default: text)",
    )


def add_parser(sub) -> argparse.ArgumentParser:
    """Register ``inkstone knowledge`` and its subcommands on ``sub``."""
    parser = sub.add_parser(
        "knowledge",
        help="Inspect the local comic-scene knowledge corpus",
        description=(
            "Local-first comic-scene knowledge: style guides, cast-bible snippets, "
            "and craft notes. Markdown files are the source of truth; retrieval is "
            "keyword-based and offline."
        ),
    )
    k_sub = parser.add_subparsers(dest="knowledge_command", required=True)

    p_list = k_sub.add_parser("list", help="List the documents in the corpus")
    _add_output_flags(p_list)
    p_list.add_argument("--kind", choices=KINDS, default=None, help="Only this kind")
    p_list.add_argument("--genre", default=None, help="Only this genre (exact match)")
    p_list.add_argument("--limit", type=int, default=None, help="Show at most N documents")
    p_list.add_argument("--include-draft", action="store_true", help="Also list unreviewed drafts")
    p_list.add_argument(
        "--include-expired", action="store_true", help="Also list expired documents"
    )

    p_search = k_sub.add_parser("search", help="Keyword-search the corpus for one scene")
    p_search.add_argument("query", nargs="+", help="Scene words to look for")
    _add_output_flags(p_search)
    p_search.add_argument("--kind", choices=KINDS, default=None, help="Only this kind")
    p_search.add_argument(
        "--genre",
        default=None,
        help="Genre to search; general documents are the fallback for any genre",
    )
    p_search.add_argument("--limit", type=int, default=3, help="Keep at most N hits")
    p_search.add_argument(
        "--embeddings",
        action="store_true",
        help="Use the configured optional embedding backend instead of keyword retrieval",
    )
    p_search.add_argument(
        "--include-draft", action="store_true", help="Also search unreviewed drafts"
    )
    p_search.add_argument(
        "--include-expired", action="store_true", help="Also search expired documents"
    )

    p_index = k_sub.add_parser("index", help="Rebuild index.json from the Markdown files")
    _add_output_flags(p_index)

    p_add = k_sub.add_parser("add", help="Write one new Markdown document and reindex")
    _add_output_flags(p_add)
    p_add.add_argument("--title", required=True, help="Document title")
    p_add.add_argument("--body", default=None, help="Document body (Markdown text)")
    p_add.add_argument("--body-file", default=None, help="Read the body from this file")
    p_add.add_argument(
        "--kind",
        choices=KINDS,
        default=DEFAULT_KIND,
        help=f"Document kind (default: {DEFAULT_KIND})",
    )
    p_add.add_argument(
        "--genre",
        default=DEFAULT_GENRE,
        help=f"Document genre (default: {DEFAULT_GENRE})",
    )
    p_add.add_argument("--tag", action="append", default=[], help="Tag (repeatable)")
    p_add.add_argument("--id", default=None, help="Override the generated document id")
    p_add.add_argument(
        "--draft",
        action="store_true",
        help="Write a draft that retrieval ignores until `knowledge approve`",
    )
    p_add.add_argument(
        "--reviewer",
        default="human:cli",
        help="Who approved this document (default: human:cli)",
    )
    p_add.add_argument(
        "--expires-at",
        default="",
        help="Optional ISO date/time after which retrieval ignores this document",
    )

    p_approve = k_sub.add_parser(
        "approve", help="Record a human review; the document becomes retrievable"
    )
    _add_output_flags(p_approve)
    p_approve.add_argument("doc_id", help="Document id to approve")
    p_approve.add_argument("--reviewer", default="human:cli", help="Reviewer identity")
    p_approve.add_argument("--note", default="", help="Why it was approved (audited)")

    p_expire = k_sub.add_parser(
        "expire", help="Retire a document from retrieval; the Markdown stays on disk"
    )
    _add_output_flags(p_expire)
    p_expire.add_argument("doc_id", help="Document id to expire")
    p_expire.add_argument("--reviewer", default="human:cli", help="Who retired it")
    p_expire.add_argument("--reason", default="", help="Why it was retired (audited)")

    p_audit = k_sub.add_parser("audit", help="Show the append-only lifecycle log")
    _add_output_flags(p_audit)

    p_backend = k_sub.add_parser(
        "backend", help="Show whether optional embedding retrieval is configured"
    )
    _add_output_flags(p_backend)
    return parser


def run(args: argparse.Namespace) -> int:
    """Execute one ``inkstone knowledge`` invocation and return its exit code."""
    store = KnowledgeStore(getattr(args, "root", None))
    command = getattr(args, "knowledge_command", None)
    try:
        if command == "list":
            return _run_list(store, args)
        if command == "search":
            return _run_search(store, args)
        if command == "index":
            return _run_index(store, args)
        if command == "add":
            return _run_add(store, args)
        if command == "approve":
            return _run_lifecycle(store, args, "approve")
        if command == "expire":
            return _run_lifecycle(store, args, "expire")
        if command == "audit":
            return _run_audit(store, args)
        if command == "backend":
            return _run_backend(store, args)
    except (KnowledgeError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(f"unknown knowledge command: {command!r}", file=sys.stderr)
    return 2


def _doc_json(doc: KnowledgeDoc) -> dict:
    return {
        "id": doc.id,
        "title": doc.title,
        "kind": doc.kind,
        "genre": doc.genre,
        "tags": list(doc.tags),
        "path": str(doc.path),
        "chars": doc.chars,
        "status": doc.status,
        "reviewed_by": doc.reviewed_by,
        "reviewed_at": doc.reviewed_at,
        "expires_at": doc.expires_at,
        "digest": doc.digest,
    }


def _hit_json(hit: KnowledgeHit) -> dict:
    return {
        "doc": _doc_json(hit.doc),
        "score": round(hit.score, 6),
        "matched": list(hit.matched),
        "retrieval": hit.retrieval,
    }


def _print_json(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def _run_list(store: KnowledgeStore, args: argparse.Namespace) -> int:
    docs = store.list(
        kind=args.kind,
        genre=args.genre,
        include_draft=args.include_draft,
        include_expired=args.include_expired,
    )
    if args.limit is not None:
        docs = docs[: max(0, args.limit)]
    if args.format == "json":
        _print_json({"root": str(store.root), "docs": [_doc_json(doc) for doc in docs]})
        return 0
    for doc in docs:
        print(f"{doc.id}  {doc.kind:5}  {doc.genre:12}  {doc.title}")
    if not docs:
        print("no knowledge documents")
    return 0


def _run_search(store: KnowledgeStore, args: argparse.Namespace) -> int:
    query = " ".join(args.query)
    embedder = None
    if getattr(args, "embeddings", False):
        from core.knowledge.embeddings import EmbeddingError, embedder_from_env

        try:
            embedder = embedder_from_env()
        except EmbeddingError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if embedder is None:
            print(
                "embeddings are off; set INKSTONE_KNOWLEDGE_EMBEDDINGS=1, "
                "INKSTONE_EMBEDDINGS_BASE_URL and INKSTONE_EMBEDDINGS_MODEL",
                file=sys.stderr,
            )
            return 2
    hits = store.search(
        query,
        kind=args.kind,
        genre=args.genre,
        limit=args.limit,
        include_draft=args.include_draft,
        include_expired=args.include_expired,
        embed=embedder,
    )
    if args.format == "json":
        _print_json({"root": str(store.root), "hits": [_hit_json(hit) for hit in hits]})
        return 0
    for hit in hits:
        print(f"{hit.doc.id}  {hit.score:.3f}  {hit.doc.kind:5}  {hit.doc.title}")
    if not hits:
        print("no knowledge hits")
    return 0


def _run_index(store: KnowledgeStore, args: argparse.Namespace) -> int:
    path = store.reindex()
    count = len(store.list())
    if args.format == "json":
        _print_json({"root": str(store.root), "index": str(path), "count": count})
        return 0
    print(f"indexed {count} documents -> {path}")
    return 0


def _run_backend(store: KnowledgeStore, args: argparse.Namespace) -> int:
    from core.knowledge.embeddings import backend_status

    status = backend_status()
    if args.format == "json":
        _print_json({"root": str(store.root), "embedding_backend": status})
        return 0
    if not status.get("enabled"):
        print("embedding backend: off (keyword retrieval is the default)")
        return 0
    if not status.get("configured"):
        print(f"embedding backend: enabled but not configured: {status.get('error')}")
        return 0
    print(
        "embedding backend: configured "
        f"(backend {status.get('backend')}, model {status.get('model')}"
        + (f", base {status.get('base_url')}" if status.get("base_url") else "")
        + ")"
    )
    return 0


def _run_lifecycle(store: KnowledgeStore, args: argparse.Namespace, action: str) -> int:
    """Approve or expire one document and print the resulting lifecycle row."""
    if action == "approve":
        doc = store.approve(args.doc_id, reviewer=args.reviewer, note=args.note)
    else:
        doc = store.expire(args.doc_id, actor=args.reviewer, reason=args.reason)
    if args.format == "json":
        _print_json({"root": str(store.root), "doc": _doc_json(doc)})
        return 0
    print(f"{action}d {doc.id}: status={doc.status} reviewer={doc.reviewed_by}")
    return 0


def _run_audit(store: KnowledgeStore, args: argparse.Namespace) -> int:
    rows = store.audit_log()
    if args.format == "json":
        _print_json({"root": str(store.root), "rows": rows})
        return 0
    for row in rows:
        print(
            f"{row.get('ts', '-')}  {row.get('action', '-'):8}  "
            f"{row.get('doc_id', '-'):24}  {row.get('actor', '-')}  {row.get('reason', '')}"
        )
    if not rows:
        print("no knowledge lifecycle rows")
    return 0


def _run_add(store: KnowledgeStore, args: argparse.Namespace) -> int:
    body = args.body
    if body is None and args.body_file:
        try:
            body = Path(args.body_file).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            print(f"could not read {args.body_file}: {exc}", file=sys.stderr)
            return 2
    if body is None:
        print("pass --body or --body-file", file=sys.stderr)
        return 2
    doc = store.add(
        title=args.title,
        body=body,
        kind=args.kind,
        genre=args.genre,
        tags=args.tag,
        doc_id=args.id,
        status="draft" if args.draft else "approved",
        reviewer=args.reviewer,
        expires_at=args.expires_at,
    )
    if args.format == "json":
        _print_json({"root": str(store.root), "doc": _doc_json(doc)})
        return 0
    print(f"added {doc.id} ({doc.kind}, {doc.genre}) -> {doc.path}")
    return 0
