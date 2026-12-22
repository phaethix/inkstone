# Configuration

Ordinary users need one free [Agnes](https://agnes-ai.com) key. Copy
`.env.example` to `.env` and set `AGNES_API_KEY`. A source checkout loads that
file automatically; an already-exported environment variable wins.

```bash
cp .env.example .env
# AGNES_API_KEY=sk-xxx
```

Single-run CLI overrides (`--chat-model`, `--image-model`, `--provider`,
`--base-url`) beat `.env` and are never written back.

## Default Agnes path

| Variable | Required | Default | Description |
|---|:---:|---|---|
| `AGNES_API_KEY` | yes | — | Free Access tier key; the only secret ordinary users need |
| `AGNES_BASE_URL` | | `https://apihub.agnes-ai.com/v1` | Agnes API root |
| `AGNES_CHAT_MODEL` | | `agnes-3.0-flash` | Text / tool-calling model |
| `AGNES_IMAGE_I2I_MODEL` | | `agnes-image-2.5-flash` | Consistency img2img model; unset uses the t2i default |
| `AGNES_RATE_LIMIT` | | `20` | Free-tier text + image-1K RPM ceiling (×0.8 safety factor in code) |
| `AGNES_IMAGE_2K_RPM` | | `10` | Free-tier 2K image RPM ceiling |
| `AGNES_IMAGE_3K_RPM` | | `1` | Free-tier 3K/4K image RPM ceiling |
| `AGNES_IMAGE_MAX_RETRIES` | | `5` | Image retry attempts |
| `AGNES_IMAGE_RETRY_BASE_DELAY` | | `5.0` | Image retry base delay in seconds |

The Free Access tier is subject to fair-use quotas. See `.env.example`.

## OpenAI-compatible providers

`PROVIDER=openai_compat` routes chat and image calls to configured
OpenAI-style base URLs. The image client follows the **Agnes image protocol**:
img2img references are sent as `extra_body.image=[data_uri]`. A vanilla
OpenAI or Gemini endpoint ignores or rejects that field; subclass
`OpenAICompatProvider` and override `_build_payload` for those hosts.

| Variable | Required when `PROVIDER=openai_compat` | Default | Description |
|---|:---:|---|---|
| `PROVIDER` | | `agnes` | `agnes` or `openai_compat` (`openai` / `gemini` aliases also select the compat path) |
| `OPENAI_COMPAT_BASE_URL` | yes | — | Image API root |
| `OPENAI_COMPAT_API_KEY` | yes | — | Image API key |
| `OPENAI_COMPAT_MODEL_T2I` | | `gemini-2.0-flash-exp-image-generation` | Text-to-image model |
| `OPENAI_COMPAT_MODEL_I2I` | | same as t2i when unset | Img2img model |
| `OPENAI_COMPAT_CHAT_BASE_URL` | yes | — | Chat API root |
| `OPENAI_COMPAT_CHAT_API_KEY` | yes | — | Chat API key |
| `OPENAI_COMPAT_CHAT_MODEL` | | `gpt-4o-mini` | Chat / tool-calling model |

Missing Agnes credentials print:

```text
AGNES_API_KEY is not set. Export it (e.g. `export AGNES_API_KEY=sk-xxx`) first.
```

Incomplete compat credentials print the four required `OPENAI_COMPAT_*` names.

## Render, lettering, consistency

| Variable | Default | Description |
|---|---|---|
| `INKSTONE_RENDER_MODE` | `panel_compose` | `finished_page` and `storyboard` are explicit alternatives |
| `INKSTONE_PANEL_SIZE` | `1024x1024` | Panel canvas; falls back once if the provider rejects the size |
| `INKSTONE_PAGE_SIZE` | `1024x1536` | Finished-page canvas; same fallback |
| `INKSTONE_LETTERING` | `0` | `generate` publishes art-only pages unless this is `1` or `--export-lettered` |
| `INKSTONE_FONT_PATH` | auto | TrueType/OpenType font for bubbles |
| `INKSTONE_L3` | `0` | Experimental PIL/OpenCV face overlay |
| `INKSTONE_GENRE` | `general` | Planning notes: `general` or `wuxia` |
| `INKSTONE_PANEL_CONTINUITY` | `1` | Feed the previous panel as a continuity reference |
| `INKSTONE_IMAGE_CONCURRENCY` | `3` | Parallel image workers |
| `INKSTONE_PAGE_SCRIPT` | `0` | Write legacy PageScript fields |
| `INKSTONE_WEBTOON_MAX_PIXELS` | `200000000` | Refuse a single-strip webtoon above this budget |
| `INKSTONE_WEBTOON_WARN_MB` | `50` | Webtoon size warning threshold |
| `INKSTONE_PDF_BATCH` | `8` | Peak resident RGB pages per PDF batch |

## Agent, knowledge, review

| Variable | Default | Description |
|---|---|---|
| `INKSTONE_REVIEW_PACKET` | `1` | Write the local `review/` evidence packet |
| `INKSTONE_LESSONS` | `1` | Inject active craft lessons into page planning |
| `INKSTONE_HARNESS` | `1` | `0` forces the builtin prompt tree |
| `INKSTONE_HARNESS_DIR` | — | Run with this validated harness tree |
| `INKSTONE_EXPERIMENTS_DIR` | `comic_out/experiments` | Root the Web A/B tab lists |
| `INKSTONE_DATA_DIR` | `~/.inkstone` | Shared quota, budget, lesson, and data files |
| `INKSTONE_KNOWLEDGE_DIR` | `docs/knowledge` in a checkout, else `<data>/knowledge` | Markdown corpus |
| `INKSTONE_KNOWLEDGE_EMBEDDINGS` | `0` | `1` = HTTP embeddings; `local` = deterministic offline hashing backend |
| `INKSTONE_EMBEDDINGS_BACKEND` | — | Explicit selector; `local` is equivalent to `INKSTONE_KNOWLEDGE_EMBEDDINGS=local` |
| `INKSTONE_EMBEDDINGS_BASE_URL` | — | Required for the HTTP embeddings backend |
| `INKSTONE_EMBEDDINGS_MODEL` | — | Required for the HTTP embeddings backend |
| `INKSTONE_EMBEDDINGS_API_KEY` | — | Optional for a local embeddings server |
| `INKSTONE_EMBEDDINGS_TIMEOUT` | `20` | HTTP embeddings timeout in seconds |

Keyword retrieval is the default and needs no network. The local hashing
backend is a lexical baseline, not a trained semantic model.

```bash
uv run inkstone knowledge backend
```

## Runtime, Web UI, downloads

| Variable | Default | Description |
|---|---|---|
| `INKSTONE_UI_HOST` | `127.0.0.1` | Web bind address |
| `INKSTONE_UI_PORT` | `8000` | Web bind port |
| `INKSTONE_UI_ALLOW_LAN` | `0` | Required, with token and origin, before a non-loopback bind |
| `INKSTONE_UI_TOKEN` | — | Shared secret for `/api` and `/files` when the UI is not loopback-only |
| `INKSTONE_UI_ORIGIN` | — | Exact browser origin allowed to receive the UI token cookie |
| `INKSTONE_UI_MAX_BODY_BYTES` | `8388608` | Cap for novel-paste / JSON POSTs |
| `INKSTONE_JOB_TTL_SECONDS` | `3600` | How long a finished job id stays queryable |
| `INKSTONE_IMAGE_DOWNLOAD_HOSTS` | empty | Optional allowlist for provider image URLs; empty means any public https host |
| `INKSTONE_HTTP_PROXY` | empty | Explicit upstream proxy; shell `HTTP(S)_PROXY` is ignored |
| `INKSTONE_ERROR_LOG` | — | Optional error-log filename |
| `INKSTONE_RUN_DEADLINE_HOURS` | `24` | Batch supervisor wall-clock pause |
| `INKSTONE_SUPERVISOR_BACKOFF_BASE` | `30` | Seconds between pipeline attempts after a transient failure |
| `INKSTONE_SUPERVISOR_BACKOFF_CAP` | `300` | Maximum supervisor sleep |

A non-loopback Web bind refuses to start until `INKSTONE_UI_ALLOW_LAN=1`,
`INKSTONE_UI_TOKEN`, and `INKSTONE_UI_ORIGIN` are all set. See
[web.md](web.md).
