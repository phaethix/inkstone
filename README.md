<p align="center">
  <img src="assets/readme/hero.svg" width="100%" alt="Inkstone — a comic-production Agent" />
</p>

<p align="center">
  <a href="https://github.com/phaethix/inkstone/releases/tag/v0.2.0"><img src="https://img.shields.io/badge/release-v0.2.0-blue" alt="Release v0.2.0" /></a>
  <a href="./LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License" /></a>
  <a href="https://github.com/phaethix/inkstone/actions/workflows/ci.yml"><img src="https://github.com/phaethix/inkstone/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI" /></a>
  <a href="https://github.com/phaethix/inkstone/stargazers"><img src="https://img.shields.io/github/stars/phaethix/inkstone?style=flat" alt="GitHub stars" /></a>
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs welcome" />
</p>

<p align="center">
  <a href="https://phaethix.github.io/inkstone/">Live demo</a> ·
  <a href="#quickstart">Quickstart</a> ·
  <a href="docs/INDEX.md">Docs</a> ·
  <a href="docs/guides/agent-demo.md">15-minute demo</a>
</p>

> *"Grind your novel into comics."*

**Inkstone is a local-first vertical comic-production Agent.** Give it a raw
`txt` novel and a free [Agnes](https://agnes-ai.com) API key; a
model-directed, budgeted, gated, recoverable director reads the book, locks a
Visual Bible, plans pages, draws panels, reviews and redraws them, letters the
pages, and exports consistent **PDF / CBZ / PNG**. Free and no GPU required by
default. This is a vertical Agent, not a framework — the pipeline is the
runtime, and the Agent is the product.

<a id="gallery"></a>

<p align="center">
  <img src="assets/readme/section-gallery.svg" width="100%" alt="Gallery — see what Inkstone makes" />
</p>

<p align="center">
  <img src="assets/samples/P01.png" width="32%" alt="Generated comic panel 1" />
  <img src="assets/samples/P04.png" width="32%" alt="Generated comic panel 4" />
  <img src="assets/samples/P07.png" width="32%" alt="Generated comic panel 7" />
</p>

Panels generated from [`examples/scene1.txt`](examples/scene1.txt). More at the [live gallery](https://phaethix.github.io/inkstone/).

<a id="features"></a>

<p align="center">
  <img src="assets/readme/section-features.svg" width="100%" alt="What Inkstone does" />
</p>

- **Director loop.** `inkstone agent` lets the model choose one production
  step per turn: plan → cast / Visual Bible → draw → VLM critique / redraw →
  letter → export → structural verification. The loop owns budgets, gates,
  stops, and the checkpoint.
- **Cross-chapter Visual Bible.** Chapter runs merge face, hair, outfit, era,
  and wardrobe bans into book-level [`visual_bible.json`](docs/guides/visual-bible.md).
  Later chapters seed from that file.
- **Budgeted, gated, resumable.** `--image-budget` is a hard stop. Human gates
  can refuse export. Re-running the same `--out` resumes; `--fresh` starts
  over; `--status` inspects without a model call.
- **Free / no-GPU Agnes default.** One `AGNES_API_KEY`; `agnes-3.0-flash` for
  scripting and `agnes-image-2.5-flash` for panels and img2img. Swap in an
  Agnes-protocol OpenAI-compatible gateway with `PROVIDER=openai_compat`.
- **19-metric offline eval.** `inkstone eval --strict` reads the run's own
  files. Missing evidence is `absent`, never a pass. CI scores a committed
  fixture and a gate regression.
- **Optional `--team` specialist workers.** Fixed screenwriter / painter /
  letterer / reviewer roles over the same checkpoint; the supervisor still
  owns budgets, gates, and export.

<a id="why"></a>

<p align="center">
  <img src="assets/readme/section-why.svg" width="100%" alt="Why Inkstone" />
</p>

Most novel-to-comic tools are a fixed pipeline: one pass, one order, and no
honest answer when a panel fails halfway through a long book. Inkstone is an
**Agent around a comic pipeline**:

| The model decides | The loop decides |
|---|---|
| which stage runs next | image, chat, turn, and wall-clock caps |
| which panel to redraw | when a gate refuses export |
| when it has enough evidence to stop | what is written to the checkpoint and trace |
| how to react to a failed draw or review | whether a resume is legal |

**This is a vertical Agent, not a framework.** The pipeline is the runtime; the Agent is the product.

<a id="how"></a>

<p align="center">
  <img src="assets/readme/section-how.svg" width="100%" alt="How it works" />
</p>

<p align="center">
  <img src="assets/readme/pipeline.svg" width="100%" alt="Pipeline: Split → Extract → Board → Paint → Export" />
</p>

```
                         inkstone agent
                               │
                 tool(name, args)  ← one production tool per turn
                 decide(action, args) on a legacy provider
                               │
   read ─ extract ─ bible ─ plan ─ render ─ review ─ redraw
                               │
                 letter ─ check_structure ─ export ─ finish
                               │
        cas/ + index/   review/   agent_state.json   runs.jsonl
```

The model chooses the next production tool; the loop enforces image, chat,
turn, and wall-clock caps, human gates, and the resume checkpoint. Optional
`--team` delegates bounded work to four fixed comic roles while the supervisor
keeps budgets, gates, and export.

<a id="quickstart"></a>

<p align="center">
  <img src="assets/readme/section-quickstart.svg" width="100%" alt="Quick Start" />
</p>

**Prereqs:** Python 3.10+, a clone of this repo, and either [uv](https://docs.astral.sh/uv/)
or pip. A live draw also needs a free Agnes key.

```bash
git clone https://github.com/phaethix/inkstone.git
cd inkstone

# uv (same path CI uses)
uv sync --extra dev

# or pip, editable so the repo-root .env is loaded
python -m pip install -e .

cp .env.example .env
# set AGNES_API_KEY=sk-xxx
```

Run the director on the bundled scene:

```bash
uv run inkstone agent --book examples/scene1.txt --out comic_out/agent \
  --image-budget 4 --chat-budget 20 --max-turns 16 --require-review
```

Inspect, resume, or score the same run:

```bash
uv run inkstone agent --out comic_out/agent --status
uv run inkstone eval --run comic_out/agent --strict
```

**No API key?** Score the committed offline fixture:

```bash
uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
./examples/agent_demo.sh inspect
```

Full walkthrough: [docs/guides/agent-demo.md](docs/guides/agent-demo.md).

Batch shortcut: `uv run inkstone generate examples/scene1.txt --out comic_out/batch --format cbz`

## Documentation

| Need | Go here |
|---|---|
| Docs home | [docs/INDEX.md](docs/INDEX.md) |
| Full CLI reference | [docs/cli.md](docs/cli.md) |
| Provider setup and env vars | [docs/configuration.md](docs/configuration.md) |
| Web UI and MCP server | [docs/web.md](docs/web.md) · [docs/mcp.md](docs/mcp.md) |
| Visual Bible and consistency | [docs/guides/visual-bible.md](docs/guides/visual-bible.md) |
| Offline eval and CI gates | [docs/eval.md](docs/eval.md) |
| Troubleshooting | [docs/troubleshooting.md](docs/troubleshooting.md) |
| Architecture, ADRs, onboarding | [docs/guides/agent-production.md](docs/guides/agent-production.md) · [docs/ONBOARDING.md](docs/ONBOARDING.md) · [docs/adr/](docs/adr/) |
| Release status | [docs/ROADMAP.md](docs/ROADMAP.md) · [CHANGELOG.md](CHANGELOG.md) |

## Star, Follow & Contribute

If Inkstone is useful, [star the repo](https://github.com/phaethix/inkstone)
and follow [@phaethix](https://github.com/phaethix).

- Bugs and questions: [GitHub Issues](https://github.com/phaethix/inkstone/issues)
- Code, docs, and commit style: [CONTRIBUTING.md](CONTRIBUTING.md)
- Help: [SUPPORT.md](SUPPORT.md)

All code, docs, and commit messages are in English; commits follow
[Conventional Commits](https://www.conventionalcommits.org/).

---

<p align="center">
  MIT License — <a href="./LICENSE">LICENSE</a>
</p>
