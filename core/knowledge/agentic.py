"""Agentic retrieval controller for comic scene knowledge.

Keyword retrieval is still the default. This controller adds a bounded
retrieve -> judge sufficiency -> reformulate/retrieve-again loop around the
existing store. It is deliberately not a free-form agent: the loop has a hard
round cap, deterministic defaults, and a recorded reason for every stop.

The controller is offline unless an embedding backend is passed. A missing or
failing embedding backend falls back to keyword retrieval for that round and
records the reason; it never turns a failure into a silent success.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from core.knowledge.embeddings import EmbeddingError
from core.knowledge.store import Embed, KnowledgeHit, KnowledgeStore

Judge = Callable[[str, Sequence[KnowledgeHit], int], tuple[bool, str]]
Reformulate = Callable[[str, int, Sequence[str]], str]


@dataclass
class RetrievalRound:
    """One measured retrieve attempt. Every field is inspectable evidence."""

    round: int
    query: str
    backend: str
    doc_ids: list[str] = field(default_factory=list)
    digests: list[str] = field(default_factory=list)
    scores: list[float] = field(default_factory=list)
    decision: str = ""
    reason: str = ""
    fallback: str = ""


@dataclass
class AgenticResult:
    """The merged hits, per-round record, and why the loop stopped."""

    hits: list[KnowledgeHit]
    rounds: list[RetrievalRound]
    stop_reason: str
    backend: str
    queries: list[str] = field(default_factory=list)


def _default_judge(
    query: str,
    hits: Sequence[KnowledgeHit],
    round_number: int,
    *,
    min_docs: int,
    min_score: float,
) -> tuple[bool, str]:
    if not hits:
        return False, "no document matched the query"
    top = max(float(hit.score) for hit in hits)
    if len(hits) >= min_docs and top >= min_score:
        return True, f"{len(hits)} hit(s), top score {top:.3f}"
    if top < min_score:
        return False, f"top score {top:.3f} is below {min_score:.3f}"
    return False, f"only {len(hits)} hit(s), need {min_docs}"


def _default_reformulate(query: str, round_number: int, context_terms: Sequence[str]) -> str:
    terms = [term.strip() for term in context_terms if term and term.strip()]
    # Keep the original scene words; add the production context exactly once.
    suffix = " ".join(dict.fromkeys(terms))
    if suffix:
        return f"{query} {suffix}"
    return f"{query} comic panel staging character setting"


class AgenticRetriever:
    """Bounded retrieve/decide/retrieve-again over one ``KnowledgeStore``.

    ``judge`` and ``reformulate`` are injection points for tests and specialised
    callers. Defaults are deterministic and need no model.
    """

    def __init__(
        self,
        store: KnowledgeStore,
        *,
        embed: Embed | None = None,
        backend: str | None = None,
        max_rounds: int = 2,
        min_docs: int = 2,
        min_score: float = 0.15,
        judge: Judge | None = None,
        reformulate: Reformulate | None = None,
    ) -> None:
        self.store = store
        self.embed = embed
        self.backend = backend or ("keyword" if embed is None else "embedding")
        self.max_rounds = max(1, int(max_rounds))
        self.min_docs = max(1, int(min_docs))
        self.min_score = float(min_score)
        self.judge = judge
        self.reformulate = reformulate or _default_reformulate

    def run(
        self,
        query: str,
        *,
        kind: str | None = None,
        genre: str | None = None,
        limit: int = 3,
        context_terms: Sequence[str] = (),
    ) -> AgenticResult:
        original = (query or "").strip()
        rounds: list[RetrievalRound] = []
        merged: dict[str, KnowledgeHit] = {}
        queries: list[str] = []
        if not original:
            return AgenticResult(
                hits=[],
                rounds=[],
                stop_reason="empty_query",
                backend=self.backend,
                queries=[],
            )

        embed = self.embed
        backend = self.backend
        stop_reason = "max_rounds"
        for round_number in range(1, self.max_rounds + 1):
            actual = (
                original
                if round_number == 1
                else self.reformulate(original, round_number, context_terms)
            )
            queries.append(actual)
            fallback = ""
            used_backend = "keyword" if embed is None else backend
            try:
                hits = self.store.search(
                    actual,
                    kind=kind,
                    genre=genre,
                    limit=limit,
                    embed=embed,
                )
            except EmbeddingError as exc:
                fallback = str(exc)
                embed = None
                backend = "keyword"
                used_backend = "keyword"
                hits = self.store.search(actual, kind=kind, genre=genre, limit=limit)
            for hit in hits:
                current = merged.get(hit.doc.id)
                if current is None or float(hit.score) > float(current.score):
                    merged[hit.doc.id] = hit
            ordered = sorted(merged.values(), key=lambda hit: (-float(hit.score), hit.doc.id))
            sufficient, reason = (
                self.judge(actual, ordered, round_number)
                if self.judge is not None
                else _default_judge(
                    actual,
                    ordered,
                    round_number,
                    min_docs=self.min_docs,
                    min_score=self.min_score,
                )
            )
            if sufficient:
                decision = "sufficient"
                stop_reason = "sufficient"
            elif round_number >= self.max_rounds:
                decision = "stopped"
                stop_reason = "max_rounds"
            else:
                decision = "retry"
                stop_reason = "retry"
            rounds.append(
                RetrievalRound(
                    round=round_number,
                    query=actual,
                    backend=used_backend,
                    doc_ids=[hit.doc.id for hit in hits],
                    digests=[
                        "sha256:"
                        + hashlib.sha256(getattr(hit.doc, "text", "").encode("utf-8")).hexdigest()
                        for hit in hits
                    ],
                    scores=[round(float(hit.score), 4) for hit in hits],
                    decision=decision,
                    reason=f"{reason}; fallback: {fallback}" if fallback else reason,
                    fallback=fallback,
                )
            )
            if sufficient or decision == "stopped":
                break

        hits = sorted(merged.values(), key=lambda hit: (-float(hit.score), hit.doc.id))
        return AgenticResult(
            hits=hits,
            rounds=rounds,
            stop_reason=stop_reason,
            backend=backend,
            queries=queries,
        )


__all__ = [
    "AgenticResult",
    "AgenticRetriever",
    "Judge",
    "Reformulate",
    "RetrievalRound",
]
