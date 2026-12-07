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
    docs = store.list(kind=args.kind, genre=args.genre)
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
    hits = store.search(query, kind=args.kind, genre=args.genre, limit=args.limit)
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
    )
    if args.format == "json":
        _print_json({"root": str(store.root), "doc": _doc_json(doc)})
        return 0
    print(f"added {doc.id} ({doc.kind}, {doc.genre}) -> {doc.path}")
    return 0
