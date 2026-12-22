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
  <a href="#30-second-quickstart">Quickstart</a> ·
  <a href="docs/INDEX.md">Docs</a> ·
  <a href="docs/guides/agent-demo.md">15-minute demo</a>
</p>

**Local-first vertical comic-production Agent:** turn a raw `txt` novel into
consistent, lettered comic PDFs — free and no GPU required by default.

Give Inkstone a novel and a free [Agnes](https://agnes-ai.com) API key. A
model-directed, budgeted, gated, recoverable director reads the book, locks a
Visual Bible, plans pages, draws panels, reviews and redraws them, letters the
pages, and exports **PDF / CBZ / PNG**. The comic pipeline is the tool set.
`inkstone generate` is the batch shortcut over the same stages.

This is a vertical Agent, not a framework. There is no dynamic tool creation,
no general multi-agent runtime, and no plugin marketplace.

## See what it makes

<p align="center">
  <img src="assets/samples/P01.png" width="32%" alt="Generated comic panel 1" />
  <img src="assets/samples/P04.png" width="32%" alt="Generated comic panel 4" />
  <img src="assets/samples/P07.png" width="32%" alt="Generated comic panel 7" />
</p>

<p align="center">
  <img src="assets/samples/webtoon_preview.png" width="42%" alt="Webtoon strip preview from the same sample novel" />
</p>

These panels were generated from [`examples/scene1.txt`](examples/scene1.txt)
with the default L1+L2 path — no L3, straight from the model. Consistency here
is medium by design: the honest ceiling of a free, no-GPU model. The committed
samples are unlettered panel art. More samples:
[phaethix.github.io/inkstone](https://phaethix.github.io/inkstone/).

## Why Inkstone

- **Director loop.** `inkstone agent` lets the model choose one production
  step per turn: plan → cast / Visual Bible → draw → VLM critique / redraw →
  letter → export → structural verification. The loop owns budgets, gates,
  stops, and the checkpoint.
- **Cross-chapter cast and era locks.** Chapter runs merge face, hair, outfit,
  era, and wardrobe bans into book-level [`visual_bible.json`](docs/guides/visual-bible.md).
  Later chapters seed from that file.
- **Budgeted, gated, resumable.** `--image-budget` is a hard stop. Human gates
  can refuse export. Re-running the same `--out` resumes; `--fresh` starts over;
  `--status` inspects without a model call.
- **Free / no-GPU default.** One `AGNES_API_KEY`; `agnes-3.0-flash` for
  scripting and `agnes-image-2.5-flash` for panels and img2img. Swap in an
  Agnes-protocol OpenAI-compatible gateway with `PROVIDER=openai_compat`.
- **19-metric offline eval.** `inkstone eval --strict` reads the run's own
  files. Missing evidence is `absent`, never a pass. CI scores a committed
  fixture and a gate regression.

| The model decides | The loop decides |
|---|---|
| which stage runs next | image, chat, turn, and wall-clock caps |
| which panel to redraw | when a gate refuses export |
| when it has enough evidence to stop | what is written to the checkpoint and trace |
| how to react to a failed draw or review | whether a resume is legal |

## 30-second quickstart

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

**No API key?** Exercise the real loop, CAS, review packet, and eval on the
committed scripted fixture:

```bash
uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
./examples/agent_demo.sh inspect
```

That fixture uses a scripted chat provider and a fake image provider. It proves
the plumbing, not live comic art. Full walkthrough:
[docs/guides/agent-demo.md](docs/guides/agent-demo.md).

Batch shortcut, one fixed pass:

```bash
uv run inkstone generate examples/scene1.txt --out comic_out/batch --format cbz
```

`generate` publishes art-only pages unless you pass `--export-lettered`.

## Director loop

```mermaid
flowchart TD
    Novel["txt novel"] --> Read["read_chapter"]
    Read --> Cast["extract_cast"]
    Cast --> Bible["build_bible<br/>Visual Bible"]
    Bible --> Plan["plan_pages"]
    Plan --> Draw["render_panel"]
    Draw --> Review["review_panel<br/>VLM critique"]
    Review -->|redraw_panel| Draw
    Review --> Letter["letter_pages"]
    Letter --> Check["check_structure"]
    Check --> Export["export PDF / CBZ / PNG"]
    Export --> Finish["finish"]
    Draw -.-> Store["cas/ + index/<br/>review/ + agent_state.json"]
    Export -.-> Store
    Store --> Eval["inkstone eval --strict"]
```

The model chooses the next tool. The loop enforces `--image-budget`,
`--chat-budget`, `--max-turns`, `--deadline-minutes`, human gates, and the
resume checkpoint. Optional `--team` delegates bounded work to fixed
screenwriter / painter / letterer / reviewer roles; the supervisor still owns
budgets, gates, and export.

## Documentation

| Need | Go here |
|---|---|
| Docs home | [docs/INDEX.md](docs/INDEX.md) |
| Provider setup and env vars | [docs/configuration.md](docs/configuration.md) |
| Full CLI reference | [docs/cli.md](docs/cli.md) |
| Web UI and MCP server | [docs/web.md](docs/web.md) · [docs/mcp.md](docs/mcp.md) |
| Visual Bible and consistency | [docs/guides/visual-bible.md](docs/guides/visual-bible.md) |
| Offline eval and CI gates | [docs/eval.md](docs/eval.md) |
| Troubleshooting | [docs/troubleshooting.md](docs/troubleshooting.md) |
| Architecture, ADRs, onboarding | [docs/guides/agent-production.md](docs/guides/agent-production.md) · [docs/ONBOARDING.md](docs/ONBOARDING.md) · [docs/adr/](docs/adr/) |
| Release status | [docs/ROADMAP.md](docs/ROADMAP.md) · [CHANGELOG.md](CHANGELOG.md) |

`v0.2.0` is the tagged release. Specialist workers, chapter checkpoints, the
Web Agent skeleton, MCP plan/draw, and the newer eval metrics are on `main`
and unreleased until the next tag. Known limits are listed in the
[roadmap](docs/ROADMAP.md).

## Follow, star, contribute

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
