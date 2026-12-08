# Comic-scene knowledge

Local-first craft reference for Inkstone: style guides, cast-bible snippets, and
craft notes that the director loop can retrieve for the scene it is about to
draw. Everything here is plain Markdown in the repo, so it is readable, diffable,
editable by hand, and works with no network and no model.

## Where the corpus lives

The store resolves its directory in this order:

1. an explicit `--root` / `KnowledgeStore(root=...)` argument;
2. `$INKSTONE_KNOWLEDGE_DIR`, for a corpus kept somewhere else (a shared team
   directory, a project checkout, a mounted volume);
3. this directory, `docs/knowledge`, when it exists — a source checkout reads
   the shipped sample corpus below;
4. `<data dir>/knowledge`, i.e. `$INKSTONE_DATA_DIR/knowledge` or
   `~/.inkstone/knowledge`, when there is no `docs/knowledge`. A wheel install
   has no `docs/`, so this is the user's own corpus.

`inkstone knowledge add` creates the directory if it is missing, so an installed
user can author documents without a repo checkout. The Markdown files are always
the source of truth; there is no database and nothing is uploaded.

## Lifecycle

A document is not retrievable just because a file exists. It carries an explicit
review state:

- **draft** — written but not reviewed; retrieval ignores it unless
  `--include-draft` is passed;
- **approved** — reviewed by a named human at a recorded time; retrieval sees it;
- **expired** — retired; the Markdown stays on disk for the diff and the audit,
  but retrieval ignores it.

A document without a `status` field (the shipped samples) is treated as
approved: it was reviewed before the lifecycle field existed. `expires_at` is an
ISO date/time; after it, retrieval ignores the document even if its status is
still `approved`.

Every transition appends one line to `audit.jsonl` in the corpus root: time,
action, document id, actor, reason, and the body digest. The log is append-only
and is never rewritten by `index`.

The director stores the retrieved document ids and their content digests on its
checkpoint, and the run's `review/manifest.json` records the combined provenance
digest. A page plan can therefore be traced back to the exact corpus state that
fed it.

## How it is used

The director asks for notes about one scene and gets back the few documents that
share words with it. Those notes are then injected into the planning prompt as a
short block, so a wuxia page can be told the house ink-wash rules without any of
that text living in the prompt harness.

Retrieval rules worth knowing:

- **Keyword retrieval by default.** Tokens are lowercase Latin words plus CJK
  bigrams. A document scores by how much of the query it shares, normalised by
  its own length. A query with no word in common returns nothing — an unrelated
  note is worse than no note.
- **Genre fallback.** A document with `genre: general` is a fallback for any
  requested genre. Asking explicitly for `general` reads general documents only.
- **Bounded output.** Retrieval keeps at most three documents and about 1,500
  characters of body excerpts by default, and the rendered prompt block is
  capped at 1,500 characters.
- **Embeddings are opt-in and explicit.** The default corpus read generates
  nothing and calls no provider. A caller that configures the optional
  OpenAI-compatible backend gets cosine similarity over cached document vectors
  in `index.json`; a caller that configures nothing gets keyword retrieval and
  no vector code runs. There is no default vector index or implicit paid call.
- **Files are the truth.** `index.json` is a generated cache of document
  metadata plus any caller-computed vectors. Delete it freely; the next
  `inkstone knowledge index` rebuilds it. A malformed document or a malformed
  index is skipped with a logged warning, never a crash.

## This is not the lessons library

`core/lessons.py` stores *lessons*: a note distilled from one human gate
decision (a redraw, an alias merge), written only by `inkstone lesson add`, and
retrieved by cue keyword against that decision's genre. Lessons are evidence
about what a human chose on this book.

A knowledge document is authored product knowledge — how to draw the house ink
style, how to keep a face consistent, how to letter a page. It is edited
directly by a human, it does not come from a run, and it applies to every book
of its genre. Keep them separate: a style rule does not belong in a lesson, and
a redraw decision does not belong here.

## Document format

One Markdown file per document, flat in this directory, with a small front
matter block:

```markdown
---
id: craft-panel-rhythm
title: Panel rhythm and page turns
kind: craft
genre: general
tags: pacing, layout, page-turn
---

# Panel rhythm and page turns

A page is one beat. ...
```

| Key | Required | Notes |
| --- | --- | --- |
| `id` | no | Lowercase letters, digits, `_`, `-`. Falls back to the filename. |
| `title` | no | Falls back to the first Markdown heading, then the id. |
| `kind` | yes | `style`, `cast`, or `craft`. |
| `genre` | no | Defaults to `general`; a genre-specific document only serves that genre. |
| `tags` | no | Comma separated; free text, useful for future filtering. |
| `status` | no | `draft`, `approved` (default), or `expired`. |
| `reviewed_by` | no | Who approved it; empty for drafts. |
| `reviewed_at` | no | When it was approved (ISO timestamp). |
| `expires_at` | no | ISO date/time after which retrieval ignores it. |
| `supersedes` | no | Optional id of the document this one replaces. |

A file without valid front matter, with an unknown `kind`, or with an illegal id
is skipped with a warning. `README.md` is documentation, not a document, and is
always ignored. Keep a document under about 150 lines: it is prompt input, and a
long document crowds out the others.

## Commands

```bash
inkstone knowledge list                      # ids, kinds, genres, titles
inkstone knowledge list --kind cast --genre wuxia
inkstone knowledge search "rain on the ferry at night" --genre wuxia
inkstone knowledge search "identity lock" --kind cast --format json
inkstone knowledge index                     # rebuild index.json
inkstone knowledge add --title "Rain scenes" --kind craft --genre wuxia \
    --body "Rain is a pale wash and two vertical lines. ..."
inkstone knowledge add --draft --title "Night market" --kind style --body "..."
inkstone knowledge approve night-market --reviewer human:alice --note "reviewed"
inkstone knowledge expire old-palette --reviewer human:alice --reason "superseded"
inkstone knowledge audit                     # append-only lifecycle log
inkstone knowledge list --include-draft      # only when reviewing
inkstone knowledge search "rain ferry" --include-expired
```

`--root DIR` points any command at another corpus (see *Where the corpus lives*
above). `--format json` prints stable JSON: `docs` for `list`, `hits` for
`search`, `root` for every command.

### Optional embedding retrieval

Keyword retrieval is the default. To enable the optional vector path, point the
CLI at an OpenAI-compatible `/embeddings` endpoint:

```bash
export INKSTONE_KNOWLEDGE_EMBEDDINGS=1
export INKSTONE_EMBEDDINGS_BASE_URL=https://your-host/v1
export INKSTONE_EMBEDDINGS_MODEL=your-embedding-model
# optional for a local server:
export INKSTONE_EMBEDDINGS_API_KEY=...

# Or deterministic local/offline embeddings (no HTTP, no model, no training):
export INKSTONE_KNOWLEDGE_EMBEDDINGS=local

inkstone knowledge backend                 # non-secret status
inkstone knowledge search "lonely rain" --embeddings
```

The director's `retrieve_knowledge` calls the bounded controller in
`core/knowledge/agentic.py`: retrieve → judge sufficiency → reformulate and
retrieve again, up to `--knowledge-rounds` (default 2). Each round’s query,
backend, doc ids and stop reason are in `knowledge_rounds`, the trace and the
review manifest. A failed HTTP request falls back to keyword for that round and
records why.

Only approved, unexpired documents are ranked. Vectors are cached by document
text digest in `index.json`; a malformed or stale vector is recomputed. The
director uses the same backend in `retrieve_knowledge`; a failed request is
reported and falls back to keyword retrieval, with the failed round recorded.

## What a good document looks like

- One craft concern per document. "Ink wash palette" and "lettering" are two
  documents, not one.
- Imperative and concrete. "Keep 30% of the page as untouched paper" is usable
  in a prompt; "make it atmospheric" is not.
- Positive phrasing. Say what to draw, not only what to avoid.
- Short sentences and short sections, because the text is pasted into a prompt
  and truncated at the excerpt.
- Put the genre in front matter, not in the prose. A document that only applies
  to wuxia should not outrank a general one in a general book.

## Current corpus

These six documents ship as the sample corpus for a source checkout.

| Document | Kind | Genre | Covers |
| --- | --- | --- | --- |
| `style-wuxia-ink.md` | style | wuxia | Ink-wash value ladder, palette, line, negative space |
| `cast-identity-locks.md` | cast | general | The five identity locks, aliases, per-page checks |
| `craft-lettering-captions.md` | craft | general | Reading order, bubble budget, captions, SFX |
| `craft-panel-rhythm.md` | craft | general | Panel count, size rhythm, page turns, webtoon |
| `craft-consistency-l1-l2.md` | craft | general | L1 anchors vs L2 state, redraw rules |
| `craft-scene-blocking.md` | craft | general | Blocking, screen direction, dialogue coverage |
