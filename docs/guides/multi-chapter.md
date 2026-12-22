# Multi-chapter workflow (scaffolding)

This is the **minimum runnable multi-chapter workflow** on `main`, not a
combined-book planner. Each chapter gets its own checkpoint and evidence packet
under one project directory. Binding the chapters into one book is the next
release item.

## Commands

```bash
# Chapter 0: its own state, CAS/review packet, budgets and export.
uv run inkstone agent --book novel.txt --out comic_out/book \
  --chapter 0 --image-budget 4 --chat-budget 20 --max-turns 16 --require-review

# Chapter 1: a separate checkpoint; resume with the same --chapter.
uv run inkstone agent --book novel.txt --out comic_out/book \
  --chapter 1 --image-budget 4 --chat-budget 20 --max-turns 16 --require-review

# Read one chapter checkpoint without a model call.
uv run inkstone agent --out comic_out/book --chapter 1 --status

# List the chapter index.
uv run inkstone agent --out comic_out/book --chapter-list
```

## Layout

```text
comic_out/book/
├── visual_bible.json              shared cast, era, style, era wardrobe bans
└── chapters/
    ├── index.json                 small status index, not a checkpoint
    ├── chapter_0000/
    │   ├── agent_state.json       schema 6: chapter_index / chapter_heading
    │   ├── agent_trace.jsonl
    │   ├── runs.jsonl
    │   ├── review/...
    │   ├── cas/ + index/
    │   └── comic.pdf
    └── chapter_0001/
        └── ...
```

Why separate directories: `plan_pages` replaces the current plan. Running two
chapters in one `AgentState` would either drop chapter N's pages or mix both
chapters into one plan. Separate chapter runs keep resume, budgets, gates and
the review packet honest per chapter. The parent `index.json` is an index only;
the chapter's `agent_state.json` remains the authority.

## Resume and checkpoints

- A chapter checkpoint is ordinary `agent_state.json`; `--chapter N --status`,
  `--answer`, stop-file and deadline behavior are unchanged.
- Re-running a chapter resumes it. `--fresh` on that path discards only that
  chapter's checkpoint.
- The chapter index is updated after a fresh, paused, awaiting-user, error or
  completed run, and before a missing-credentials return. It records status,
  state path, export path, turn/image/chat counts and stop reason.
- The source slice is selected with `core.comic.segmentation.source_units`; the
  chapter text is the only text the director reads, so a later chapter cannot
  silently plan over an earlier chapter.
- Human gates and budgets stay per chapter. There is no shared cross-chapter
  image/chat budget yet; each chapter has its own caps.
- After a chapter run that has bible rows, the director merges cast, era,
  style, and `era_forbidden_wardrobe` into the parent `visual_bible.json`.
  The next chapter seeds from that file. `--fresh` on a chapter clears only
  that chapter directory; the shared bible and sibling chapters stay.
  Details: [visual-bible.md](visual-bible.md).

## What is intentionally not shipped

- **Combined-book binding**: no single PDF/CBZ across chapters yet. Each chapter
  exports its own book. The next milestone is a deterministic bind step over
  chapter exports with an order manifest.
- **Cross-chapter continuity enforcement**: chapter runs share
  `visual_bible.json`, but there is still no combined-book planner and no
  automatic redraw of earlier chapters when a later chapter changes a lock.
- **A one-command "run all chapters" loop**: the CLI exposes `--chapter N`; a
  host or shell loop can run N, N+1, but there is no scheduler/worker daemon.
- **Web chapter orchestration**: the Web Agent tab plan covers status/gates,
  not a chapter scheduler.

These are honest limits, not hidden behavior. See
[`ROADMAP.md`](../ROADMAP.md) milestone G for the acceptance checks.
