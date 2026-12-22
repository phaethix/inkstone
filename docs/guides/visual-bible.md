# Visual Bible and character consistency

Inkstone keeps a character recognizable across panels without a GPU. The
director locks a Visual Bible, then draws with prompt hardening and reference
img2img. Free Agnes models cannot match GPU identity methods such as
IP-Adapter or InsightFace; the honest ceiling is medium consistency.

## What gets locked

`build_bible` calls the same reconcile stage as `generate`. The bible stores
cast rows with face / hair / outfit locks, aliases, era, and style. Appearance
claims should carry verbatim source quotes. A later reconcile must not
overwrite `face_lock`.

Alias pairs where one name contains the other (`祥子` / `骆驼祥子`) wait for a
human merge or keep. The director asks, then calls `resolve_alias`. A merge
marks affected panels stale for selective redraw.

Panel review judges the panel's own time and each person's stage. A present-day
age or face is not imposed on a flashback. When the bible gives an era and its
own `era_forbidden_wardrobe` list, the prompt carries that era.

## Consistency layers

| Layer | Strategy | Default |
|---|---|---|
| L1 | Appearance-derived prompt hard-description | on |
| L2 | Reference img2img from a frozen portrait / prior panel | on |
| L3 | PIL/OpenCV face overlay | off (`INKSTONE_L3=1`) |

Craft notes for operators live in
[`docs/knowledge/craft-consistency-l1-l2.md`](../knowledge/craft-consistency-l1-l2.md).
Cast-lock notes live in
[`docs/knowledge/cast-identity-locks.md`](../knowledge/cast-identity-locks.md).

## Cross-chapter `visual_bible.json`

A `--chapter N` run keeps its own `agent_state.json`. After a chapter run that
has bible rows, the director merges those rows into the book-level file:

```text
comic_out/book/
├── visual_bible.json          shared cast, era, style, era wardrobe bans
└── chapters/
    ├── chapter_0000/
    └── chapter_0001/
```

The next chapter seeds from that file (or, if the file is missing, from
earlier chapter checkpoints). Shared budgets and a combined PDF/CBZ bind are
still unreleased. See [multi-chapter.md](multi-chapter.md).

A single-director run without `--chapter` keeps the bible in that run's
`agent_state.json`.

## Related commands

```bash
uv run inkstone identity --view --out comic_out
uv run inkstone agent --out comic_out/book --chapter 1 --status
```

`generate` also stores project-level canon on `ProjectState.visual_bible`.
The Agent path writes the same reconcile results into the checkpoint and, for
chapter runs, into `visual_bible.json`.
