"""core.knowledge — local-first comic-scene knowledge (style, cast, craft).

Markdown is the source of truth and a human edits it directly. The directory is
``$INKSTONE_KNOWLEDGE_DIR`` when set, else the repo's ``docs/knowledge`` sample
corpus, else ``<data dir>/knowledge`` for an installed copy. Retrieval is
keyword-based by default; embeddings are opt-in per call and never claimed
otherwise.

This is a different corpus from ``core.lessons``: a lesson is distilled from one
human gate decision, a knowledge document is authored craft reference — a style
guide, a cast-bible snippet, a lettering or panel-rhythm note.

The director loop calls ``search_scene_notes`` for the scene it is about to
draw, then ``format_scene_notes`` to render the hits as one bounded prompt block.
"""

from core.knowledge.store import (
    DEFAULT_GENRE,
    DEFAULT_KIND,
    DEFAULT_ROOT,
    ENV_KNOWLEDGE_DIR,
    KINDS,
    MAX_EXCERPT_CHARS,
    MAX_SCENE_NOTES_CHARS,
    KnowledgeDoc,
    KnowledgeError,
    KnowledgeHit,
    KnowledgeStore,
    default_store,
    format_scene_notes,
    search_scene_notes,
)

__all__ = [
    "DEFAULT_GENRE",
    "DEFAULT_KIND",
    "DEFAULT_ROOT",
    "ENV_KNOWLEDGE_DIR",
    "KINDS",
    "MAX_EXCERPT_CHARS",
    "MAX_SCENE_NOTES_CHARS",
    "KnowledgeDoc",
    "KnowledgeError",
    "KnowledgeHit",
    "KnowledgeStore",
    "default_store",
    "format_scene_notes",
    "search_scene_notes",
]
