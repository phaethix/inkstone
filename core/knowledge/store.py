"""core.knowledge.store — the local comic-scene knowledge corpus and its search.

A knowledge document is plain Markdown with a ``---`` front-matter block:

    ---
    id: style-wuxia-ink
    title: Wuxia ink-wash style guide
    kind: style
    genre: wuxia
    tags: ink-wash, palette
    ---

The Markdown file is the source of truth; ``index.json`` is generated and can be
deleted. Deleting it loses nothing except the cached vectors, which are
recomputed the next time a caller asks for embeddings.

Why this is not ``core.lessons``: a lesson is distilled from one human gate
decision and is written only by ``inkstone lesson add``. A knowledge document is
authored product knowledge a human edits directly — a style guide, a cast-bible
snippet, a lettering note — and it is retrieved per scene, not per decision.

Retrieval rules:

- keyword only by default: Latin words plus CJK bigrams (the same tokeniser as
  ``core.lessons._tokens``), scored by overlap normalised by document tokens;
- a query with no token overlap returns nothing, because injecting an unrelated
  note is worse than injecting none;
- a ``general`` document is a fallback for any requested genre; asking for
  ``genre="general"`` reads general documents only;
- vectors are opt-in: ``search(..., embed=callable)`` is the only way to ask for
  them, and the resulting vectors are cached in ``index.json``;
- a malformed document or index is skipped with a logged warning, never a crash.

Where the corpus lives, in order: an explicit ``root`` argument, then
``$INKSTONE_KNOWLEDGE_DIR``, then the repo's ``docs/knowledge`` sample corpus when
it exists, then ``core.config.data_dir()/"knowledge"``. A source checkout
therefore reads the shipped samples, while an installed wheel — which has no
``docs/`` — falls back to the user's data directory, and ``add`` creates it.

The index is a pure function of the corpus: re-indexing an unchanged corpus
rewrites identical bytes, so a local diff shows only real corpus changes.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import uuid
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from core.config import data_dir

logger = logging.getLogger(__name__)

ENV_KNOWLEDGE_DIR = "INKSTONE_KNOWLEDGE_DIR"
REPO_ROOT = Path(__file__).resolve().parents[2]
# The shipped sample corpus. Present in a source checkout, absent from a wheel.
DEFAULT_ROOT = REPO_ROOT / "docs" / "knowledge"
USER_CORPUS_NAME = "knowledge"
INDEX_NAME = "index.json"
INDEX_VERSION = 1
KINDS = ("style", "cast", "craft")
STATUSES = ("draft", "approved", "expired")
DEFAULT_KIND = "craft"
DEFAULT_GENRE = "general"
DEFAULT_STATUS = "approved"
AUDIT_NAME = "audit.jsonl"
DEFAULT_REVIEWER = "human:cli"
# A corpus README documents the directory; it is not itself a document.
CORPUS_README = "readme.md"
MAX_EXCERPT_CHARS = 240
MAX_SCENE_NOTES_CHARS = 1500

Kind = Literal["style", "cast", "craft"]
DocStatus = Literal["draft", "approved", "expired"]
Retrieval = Literal["keyword", "embedding"]
Embed = Callable[[str], Sequence[float]]

_CJK = re.compile(r"[\u4e00-\u9fff]+")
_LATIN = re.compile(r"[A-Za-z0-9_]+")
_DOC_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,80}")


class KnowledgeError(ValueError):
    """A knowledge document, query, or index is malformed."""


@dataclass(frozen=True)
class KnowledgeDoc:
    """One parsed Markdown document. ``text`` is the body, without front matter."""

    id: str
    title: str
    kind: Kind
    genre: str
    tags: tuple[str, ...]
    path: Path
    text: str
    chars: int
    # Lifecycle metadata. A document without front-matter status is treated as
    # approved: the shipped corpus was reviewed before lifecycle fields existed.
    status: DocStatus = "approved"
    reviewed_by: str = ""
    reviewed_at: str = ""
    expires_at: str = ""
    supersedes: str = ""
    digest: str = ""


@dataclass(frozen=True)
class KnowledgeHit:
    """One ranked document, with the reason it was retrieved kept auditable."""

    doc: KnowledgeDoc
    score: float
    matched: tuple[str, ...] = ()
    retrieval: Retrieval = "keyword"


def _new_id() -> str:
    return "k-" + datetime.now(timezone.utc).strftime("%Y%m%d") + "-" + uuid.uuid4().hex[:6]


def _digest(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _tokens(text: str) -> set[str]:
    """Latin words plus CJK bigrams: enough for scene matching without embeddings."""
    low = (text or "").lower()
    out = set(_LATIN.findall(low))
    for run in _CJK.findall(low):
        if len(run) == 1:
            out.add(run)
        else:
            out.update(run[index : index + 2] for index in range(len(run) - 1))
    return out


def _one_line(value: str) -> str:
    return " ".join((value or "").split())


def _plain_text(text: str) -> str:
    """Flatten Markdown onto one line: prompt input, so markers are noise."""
    parts: list[str] = []
    for line in (text or "").splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        stripped = re.sub(r"^#{1,6}\s+", "", stripped)
        stripped = re.sub(r"^[-*+]\s+", "", stripped)
        stripped = re.sub(r"^\d+[.)]\s+", "", stripped)
        stripped = re.sub(r"^>\s*", "", stripped)
        parts.append(stripped)
    return " ".join(parts)


def _excerpt(text: str, limit: int = MAX_EXCERPT_CHARS) -> str:
    """Flatten a body onto one line and cut it, so a prompt block stays bounded."""
    flat = _plain_text(text)
    if len(flat) <= limit:
        return flat
    return flat[: max(0, limit - 1)].rstrip() + "…"


def _strip_title_heading(body: str, title: str) -> str:
    """Drop a leading H1 that only repeats the title; the bullet already says it."""
    lines = (body or "").splitlines()
    if not lines:
        return ""
    first = lines[0].strip()
    if first.startswith("#") and _one_line(first.lstrip("#")) == _one_line(title):
        return "\n".join(lines[1:]).lstrip()
    return body


def _doc_excerpt(doc: KnowledgeDoc, limit: int = MAX_EXCERPT_CHARS) -> str:
    return _excerpt(_strip_title_heading(doc.text, doc.title), limit)


def _coerce_vector(raw: object) -> tuple[float, ...] | None:
    """Accept only a non-empty, finite numeric vector; anything else means "no vector"."""
    if not isinstance(raw, (list, tuple)) or not raw:
        return None
    values: list[float] = []
    for item in raw:
        if isinstance(item, bool):
            return None
        try:
            value = float(item)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(value):
            return None
        values.append(value)
    return tuple(values)


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / (left_norm * right_norm)


def _filter_kind(kind: str | None) -> str | None:
    if kind is None:
        return None
    name = str(kind).strip().lower()
    if name not in KINDS:
        raise KnowledgeError(f"unknown knowledge kind {kind!r}; expected one of {', '.join(KINDS)}")
    return name


def _normalize_genre(genre: str | None) -> str | None:
    if genre is None:
        return None
    name = str(genre).strip().lower()
    return name or None


def _parse_tags(raw: str) -> tuple[str, ...]:
    text = (raw or "").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    tags: list[str] = []
    for part in re.split(r"[,\u3001]", text):
        tag = part.strip().strip("\"'")
        if tag and tag not in tags:
            tags.append(tag)
    return tuple(tags)


def _heading(body: str) -> str:
    """The first Markdown heading, used when front matter omits ``title``."""
    for line in (body or "").splitlines():
        text = line.strip()
        if text.startswith("#"):
            title = text.lstrip("#").strip()
            if title:
                return title
        elif text:
            break
    return ""


def _split_front_matter(source: str) -> tuple[dict[str, str], str] | None:
    """Split ``---`` front matter from the body; ``None`` means malformed."""
    lines = source.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    meta: dict[str, str] = {}
    for index, line in enumerate(lines[1:], start=1):
        stripped = line.strip()
        if stripped == "---":
            return meta, "\n".join(lines[index + 1 :]).strip()
        if not stripped or stripped.startswith("#"):
            continue
        key, separator, value = line.partition(":")
        if not separator or not key.strip():
            return None
        meta[key.strip().lower()] = value.strip()
    return None


def _parse_doc_source(source: str, *, fallback_id: str, path: Path) -> KnowledgeDoc | None:
    """Parse one document's text; a malformed document is warned about, not raised."""
    split = _split_front_matter(source)
    if split is None:
        logger.warning("skipping knowledge doc without valid front matter: %s", path)
        return None
    meta, body = split
    kind = (meta.get("kind") or DEFAULT_KIND).strip().lower()
    if kind not in KINDS:
        logger.warning("skipping knowledge doc %s: unknown kind %r", path, kind)
        return None
    doc_id = (meta.get("id") or fallback_id).strip()
    if not _DOC_ID.fullmatch(doc_id):
        logger.warning("skipping knowledge doc %s: invalid id %r", path, doc_id)
        return None
    title = _one_line(meta.get("title") or "") or _heading(body) or doc_id
    genre = _normalize_genre(meta.get("genre")) or DEFAULT_GENRE
    status = (meta.get("status") or DEFAULT_STATUS).strip().lower()
    if status not in STATUSES:
        logger.warning("skipping knowledge doc %s: unknown status %r", path, status)
        return None
    return KnowledgeDoc(
        id=doc_id,
        title=title,
        kind=kind,
        genre=genre,
        tags=_parse_tags(meta.get("tags") or ""),
        path=path,
        text=body,
        chars=len(body),
        status=status,  # type: ignore[arg-type]
        reviewed_by=_one_line(meta.get("reviewed_by") or ""),
        reviewed_at=_one_line(meta.get("reviewed_at") or ""),
        expires_at=_one_line(meta.get("expires_at") or ""),
        supersedes=_one_line(meta.get("supersedes") or ""),
        digest=_digest(body),
    )


def _parse_doc(path: Path) -> KnowledgeDoc | None:
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        logger.warning("skipping unreadable knowledge doc %s (%s)", path, exc)
        return None
    return _parse_doc_source(source, fallback_id=path.stem, path=path)


def _render_doc(
    doc_id: str,
    title: str,
    kind: str,
    genre: str,
    tags: tuple[str, ...],
    body: str,
    *,
    status: str = DEFAULT_STATUS,
    reviewed_by: str = "",
    reviewed_at: str = "",
    expires_at: str = "",
    supersedes: str = "",
) -> str:
    lines = [
        "---",
        f"id: {doc_id}",
        f"title: {_one_line(title)}",
        f"kind: {kind}",
        f"genre: {genre}",
        f"status: {status}",
    ]
    if tags:
        lines.append("tags: " + ", ".join(_one_line(tag) for tag in tags))
    if reviewed_by:
        lines.append(f"reviewed_by: {_one_line(reviewed_by)}")
    if reviewed_at:
        lines.append(f"reviewed_at: {_one_line(reviewed_at)}")
    if expires_at:
        lines.append(f"expires_at: {_one_line(expires_at)}")
    if supersedes:
        lines.append(f"supersedes: {_one_line(supersedes)}")
    lines.extend(["---", "", body.rstrip()])
    return "\n".join(lines) + "\n"


def _visible(
    doc: KnowledgeDoc,
    include_draft: bool,
    include_expired: bool,
    now: datetime | None,
) -> bool:
    """Approved and unexpired by default; draft/expired are explicit opt-ins."""
    if doc.status == "expired" or _is_expired(doc, now):
        return include_expired
    if doc.status == "draft":
        return include_draft
    return doc.status == "approved"


def _doc_allowed(doc: KnowledgeDoc, kind: str | None, genre: str | None) -> bool:
    """Kind is an exact filter; a genre falls back to ``general`` unless it *is* general."""
    if kind is not None and doc.kind != kind:
        return False
    if genre is None:
        return True
    if genre == DEFAULT_GENRE:
        return doc.genre == DEFAULT_GENRE
    return doc.genre in (genre, DEFAULT_GENRE)


def _rank_keyword(query: str, docs: Sequence[KnowledgeDoc]) -> list[KnowledgeHit]:
    """Overlap normalised by document token count; no overlap means no hit."""
    query_tokens = _tokens(query)
    if not query_tokens:
        return []
    hits: list[KnowledgeHit] = []
    for doc in docs:
        doc_tokens = _tokens(f"{doc.title} {' '.join(doc.tags)} {doc.text}")
        overlap = query_tokens & doc_tokens
        if not overlap:
            continue
        score = len(overlap) / max(1, len(doc_tokens))
        hits.append(
            KnowledgeHit(
                doc=doc,
                score=score,
                matched=tuple(sorted(overlap)),
                retrieval="keyword",
            )
        )
    hits.sort(key=lambda hit: (-hit.score, hit.doc.id))
    return hits


def _cap_hits(hits: list[KnowledgeHit], limit: int, max_chars: int) -> list[KnowledgeHit]:
    """Keep the ranking order while bounding the summed body-excerpt cost."""
    kept: list[KnowledgeHit] = []
    used = 0
    for hit in hits:
        if len(kept) >= limit:
            break
        cost = len(_doc_excerpt(hit.doc))
        if used + cost > max_chars:
            continue
        kept.append(hit)
        used += cost
    return kept


def _cached_vector(entry: object, doc: KnowledgeDoc | None) -> tuple[float, ...] | None:
    """A cache entry counts only when it is a dict for this exact document text."""
    if doc is None or not isinstance(entry, dict):
        return None
    if entry.get("digest") != _digest(doc.text):
        return None
    return _coerce_vector(entry.get("vector"))


def format_scene_notes(hits: Sequence[KnowledgeHit]) -> str:
    """Render retrieved documents as a bounded, plainly-scoped prompt block."""
    if not hits:
        return ""
    lines = ["Scene knowledge (comic craft reference; apply only when relevant):"]
    for hit in hits:
        line = f"- {hit.doc.title} [{hit.doc.id}]: {_doc_excerpt(hit.doc)}"
        if len("\n".join([*lines, line])) > MAX_SCENE_NOTES_CHARS:
            break
        lines.append(line)
    return "\n".join(lines)


def _default_root() -> Path:
    """Explicit root → env → shipped samples → the user's data directory."""
    configured = os.environ.get(ENV_KNOWLEDGE_DIR, "").strip()
    if configured:
        return Path(configured).expanduser()
    if DEFAULT_ROOT.is_dir():
        return DEFAULT_ROOT
    return data_dir() / USER_CORPUS_NAME


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_stamp(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp


def _is_expired(doc: KnowledgeDoc, now: datetime | None = None) -> bool:
    stamp = _parse_stamp(doc.expires_at)
    if stamp is None:
        return False
    return stamp <= (now or datetime.now(timezone.utc))


class KnowledgeStore:
    """The Markdown corpus on disk. Files are the truth; ``index.json`` is a cache."""

    def __init__(self, root: str | Path | None = None) -> None:
        if root is not None and str(root).strip():
            self.root = Path(root).expanduser()
        else:
            self.root = _default_root()

    @property
    def index_path(self) -> Path:
        return self.root / INDEX_NAME

    def _docs(self) -> list[KnowledgeDoc]:
        """Parse every ``*.md`` in the corpus root; skip and warn on a bad file."""
        if not self.root.is_dir():
            return []
        docs: list[KnowledgeDoc] = []
        seen: set[str] = set()
        for path in sorted(self.root.glob("*.md")):
            if path.name.lower() == CORPUS_README:
                continue
            doc = _parse_doc(path)
            if doc is None:
                continue
            if doc.id in seen:
                logger.warning("skipping duplicate knowledge doc id %s (%s)", doc.id, path)
                continue
            seen.add(doc.id)
            docs.append(doc)
        return docs

    def list(
        self,
        kind: str | None = None,
        genre: str | None = None,
        *,
        include_draft: bool = False,
        include_expired: bool = False,
    ) -> list[KnowledgeDoc]:
        """Documents in the corpus. Unlike ``search``, genre is an exact filter here.

        Retrieval and listing see approved, unexpired documents by default.
        Drafts and expired documents are explicit opt-ins, so an unreviewed note
        never reaches a page plan by accident.
        """
        kind_name = _filter_kind(kind)
        genre_name = _normalize_genre(genre)
        now = datetime.now(timezone.utc)
        docs = [
            doc
            for doc in self._docs()
            if (kind_name is None or doc.kind == kind_name)
            and (genre_name is None or doc.genre == genre_name)
            and _visible(doc, include_draft, include_expired, now)
        ]
        return sorted(docs, key=lambda doc: (doc.kind, doc.id))

    def search(
        self,
        query: str,
        *,
        kind: str | None = None,
        genre: str | None = None,
        limit: int = 3,
        max_chars: int = 1500,
        embed: Embed | None = None,
        include_draft: bool = False,
        include_expired: bool = False,
    ) -> list[KnowledgeHit]:
        """Rank documents for one scene.

        Keyword retrieval unless ``embed`` is passed; then cosine similarity over
        the document vectors wins, and the cache in ``index.json`` is kept. An
        empty query, no keyword overlap, or a non-positive ``max_chars`` returns
        ``[]`` rather than injecting an unrelated note.
        """
        text = (query or "").strip()
        if not text or limit < 1 or max_chars < 1:
            return []
        kind_name = _filter_kind(kind)
        genre_name = _normalize_genre(genre)
        now = datetime.now(timezone.utc)
        docs = [
            doc
            for doc in self._docs()
            if _doc_allowed(doc, kind_name, genre_name)
            and _visible(doc, include_draft, include_expired, now)
        ]
        if not docs:
            return []
        if embed is None:
            ranked = _rank_keyword(text, docs)
        else:
            ranked = self._rank_embedding(text, docs, embed)
        return _cap_hits(ranked, limit, max_chars)

    def add(
        self,
        *,
        title: str,
        body: str,
        kind: str = DEFAULT_KIND,
        genre: str = DEFAULT_GENRE,
        tags: Iterable[str] = (),
        doc_id: str | None = None,
        status: str = DEFAULT_STATUS,
        reviewer: str = DEFAULT_REVIEWER,
        expires_at: str = "",
    ) -> KnowledgeDoc:
        """Write one Markdown document (front matter included), then reindex."""
        title_text = _one_line(title)
        body_text = (body or "").strip()
        if not title_text:
            raise KnowledgeError("a knowledge document needs a title")
        if not body_text:
            raise KnowledgeError("a knowledge document needs a body")
        kind_name = _filter_kind(kind) or DEFAULT_KIND
        genre_name = _normalize_genre(genre) or DEFAULT_GENRE
        status_name = (status or DEFAULT_STATUS).strip().lower()
        if status_name not in STATUSES:
            raise KnowledgeError(f"unknown knowledge status: {status}")
        if expires_at and _parse_stamp(expires_at) is None:
            raise KnowledgeError(f"expires_at is not an ISO date/time: {expires_at}")
        clean_tags: list[str] = []
        for raw in tags:
            tag = _one_line(str(raw))
            if tag and tag not in clean_tags:
                clean_tags.append(tag)
        name = (doc_id or _new_id()).strip().lower()
        if not _DOC_ID.fullmatch(name):
            raise KnowledgeError(
                "knowledge doc id must be lowercase letters, digits, '_' or '-' (max 81 chars)"
            )
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{name}.md"
        if path.exists():
            raise KnowledgeError(f"knowledge doc id already exists: {name}")
        reviewed_by = reviewer.strip() if status_name == "approved" else ""
        reviewed_at = _now_iso() if status_name == "approved" else ""
        source = _render_doc(
            name,
            title_text,
            kind_name,
            genre_name,
            tuple(clean_tags),
            body_text,
            status=status_name,
            reviewed_by=reviewed_by,
            reviewed_at=reviewed_at,
            expires_at=expires_at.strip(),
        )
        doc = _parse_doc_source(source, fallback_id=name, path=path)
        if doc is None or doc.id != name:
            raise KnowledgeError(f"could not render a readable knowledge doc: {name}")
        try:
            path.write_text(source, encoding="utf-8")
        except OSError as exc:
            raise KnowledgeError(f"could not write {path}: {exc}") from exc
        self.reindex()
        self._append_audit(
            "add",
            doc_id=name,
            actor=reviewed_by or reviewer.strip() or "human:cli",
            reason=f"status={status_name}",
            digest=doc.digest if doc is not None else "",
        )
        return doc

    # -- lifecycle ---------------------------------------------------------

    def approve(
        self, doc_id: str, *, reviewer: str = DEFAULT_REVIEWER, note: str = ""
    ) -> KnowledgeDoc:
        """Mark one document reviewed and retrievable. A human action, audited."""
        doc = self.require(doc_id, include_draft=True, include_expired=True)
        updated = self._rewrite(
            doc,
            status="approved",
            reviewed_by=reviewer.strip() or DEFAULT_REVIEWER,
            reviewed_at=_now_iso(),
        )
        self._append_audit(
            "approve",
            doc_id=doc.id,
            actor=reviewer or DEFAULT_REVIEWER,
            reason=note,
            digest=updated.digest,
        )
        return updated

    def expire(
        self, doc_id: str, *, actor: str = DEFAULT_REVIEWER, reason: str = ""
    ) -> KnowledgeDoc:
        """Retire one document from retrieval without deleting its text."""
        doc = self.require(doc_id, include_draft=True, include_expired=True)
        updated = self._rewrite(
            doc, status="expired", reviewed_by=actor.strip() or DEFAULT_REVIEWER
        )
        self._append_audit(
            "expire",
            doc_id=doc.id,
            actor=actor or DEFAULT_REVIEWER,
            reason=reason,
            digest=updated.digest,
        )
        return updated

    def require(
        self,
        doc_id: str,
        *,
        include_draft: bool = False,
        include_expired: bool = False,
    ) -> KnowledgeDoc:
        for doc in self._docs():
            if doc.id == doc_id and _visible(doc, include_draft, include_expired, None):
                return doc
        raise KnowledgeError(f"no knowledge document with id {doc_id!r}")

    def audit_log(self) -> list[dict]:
        path = self.root / AUDIT_NAME
        if not path.is_file():
            return []
        rows: list[dict] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def _rewrite(self, doc: KnowledgeDoc, **changes: str) -> KnowledgeDoc:
        source = _render_doc(
            doc.id,
            doc.title,
            doc.kind,
            doc.genre,
            doc.tags,
            doc.text,
            status=changes.get("status", doc.status),
            reviewed_by=changes.get("reviewed_by", doc.reviewed_by),
            reviewed_at=changes.get("reviewed_at", doc.reviewed_at),
            expires_at=changes.get("expires_at", doc.expires_at),
            supersedes=changes.get("supersedes", doc.supersedes),
        )
        try:
            doc.path.write_text(source, encoding="utf-8")
        except OSError as exc:
            raise KnowledgeError(f"could not write {doc.path}: {exc}") from exc
        self.reindex()
        updated = _parse_doc(doc.path)
        if updated is None:
            raise KnowledgeError(f"could not re-read {doc.path}")
        return updated

    def _append_audit(
        self, action: str, *, doc_id: str, actor: str, reason: str, digest: str
    ) -> None:
        """Append one lifecycle row and fsync it; the write stays reviewable."""
        path = self.root / AUDIT_NAME
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "ts": _now_iso(),
            "action": action,
            "doc_id": doc_id,
            "actor": actor,
            "reason": reason,
            "digest": digest,
        }
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def reindex(self) -> Path:
        """Rewrite ``index.json`` from the Markdown files; valid vectors are kept."""
        cache = self._embedding_cache()
        kept: dict[str, dict] = {}
        for doc in self._docs():
            vector = _cached_vector(cache.get(doc.id), doc)
            if vector is not None:
                kept[doc.id] = {"digest": _digest(doc.text), "vector": list(vector)}
        return self._write_index(kept)

    def _read_index(self) -> dict | None:
        path = self.index_path
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("ignoring unreadable knowledge index %s (%s)", path, exc)
            return None
        if not isinstance(data, dict):
            logger.warning("ignoring malformed knowledge index %s (not an object)", path)
            return None
        return data

    def _embedding_cache(self) -> dict[str, dict]:
        data = self._read_index()
        if not data:
            return {}
        raw = data.get("embeddings")
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            logger.warning("ignoring malformed embeddings in %s", self.index_path)
            return {}
        return {str(key): entry for key, entry in raw.items() if isinstance(entry, dict)}

    def _write_index(self, embeddings: dict[str, dict]) -> Path:
        payload = {
            "version": INDEX_VERSION,
            "docs": [self._doc_entry(doc) for doc in self._docs()],
            "embeddings": {
                doc_id: {"digest": entry["digest"], "vector": list(entry["vector"])}
                for doc_id, entry in sorted(embeddings.items())
            },
        }
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.index_path
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return path

    def _doc_entry(self, doc: KnowledgeDoc) -> dict:
        try:
            shown = str(doc.path.relative_to(self.root))
        except ValueError:
            shown = str(doc.path)
        return {
            "id": doc.id,
            "title": doc.title,
            "kind": doc.kind,
            "genre": doc.genre,
            "tags": list(doc.tags),
            "path": shown,
            "chars": doc.chars,
        }

    def _rank_embedding(
        self,
        query: str,
        docs: Sequence[KnowledgeDoc],
        embed: Embed,
    ) -> list[KnowledgeHit]:
        """Cosine similarity over document vectors; vectors are cached by text digest."""
        query_vector = _coerce_vector(embed(query))
        if query_vector is None:
            logger.warning("the embed callable returned no usable query vector")
            return []
        cache = self._embedding_cache()
        vectors: dict[str, tuple[float, ...]] = {}
        fresh: dict[str, tuple[float, ...]] = {}
        for doc in docs:
            vector = _cached_vector(cache.get(doc.id), doc)
            if vector is not None and len(vector) != len(query_vector):
                vector = None
            if vector is None:
                vector = _coerce_vector(embed(doc.text))
                if vector is None:
                    logger.warning("skipping knowledge doc %s: no usable vector", doc.id)
                    continue
                fresh[doc.id] = vector
            vectors[doc.id] = vector
        hits: list[KnowledgeHit] = []
        for doc in docs:
            vector = vectors.get(doc.id)
            if vector is None:
                continue
            score = _cosine(query_vector, vector)
            if score <= 0.0:
                continue
            hits.append(KnowledgeHit(doc=doc, score=score, retrieval="embedding"))
        hits.sort(key=lambda hit: (-hit.score, hit.doc.id))
        if fresh:
            self._remember_vectors(fresh)
        return hits

    def _remember_vectors(self, fresh: dict[str, tuple[float, ...]]) -> Path:
        """Merge newly computed vectors into ``index.json``, keeping still-valid ones."""
        cache = self._embedding_cache()
        docs = {doc.id: doc for doc in self._docs()}
        merged: dict[str, dict] = {}
        for doc_id, entry in cache.items():
            vector = _cached_vector(entry, docs.get(doc_id))
            if vector is not None:
                merged[doc_id] = {"digest": _digest(docs[doc_id].text), "vector": list(vector)}
        for doc_id, vector in fresh.items():
            doc = docs.get(doc_id)
            if doc is None:
                continue
            merged[doc_id] = {"digest": _digest(doc.text), "vector": list(vector)}
        return self._write_index(merged)


def default_store(path: str | Path | None = None) -> KnowledgeStore:
    """Open the store at ``path``, or the local-first default corpus."""
    return KnowledgeStore(path)


def search_scene_notes(
    query: str,
    *,
    genre: str = DEFAULT_GENRE,
    limit: int = 3,
    max_chars: int = 1500,
    store: KnowledgeStore | None = None,
    embed: Embed | None = None,
) -> list[KnowledgeHit]:
    """Retrieve scene knowledge for one scene from the default (or given) store.

    ``embed`` is the explicit optional vector path. Omitting it keeps keyword
    retrieval and never touches a provider.
    """
    target = store if store is not None else default_store()
    return target.search(query, genre=genre, limit=limit, max_chars=max_chars, embed=embed)
