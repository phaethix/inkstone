#!/usr/bin/env bash
# Inkstone agent demo — a reproducible director run in under 15 minutes.
#
# Live path (needs a free AGNES_API_KEY, no GPU):
#   ./examples/agent_demo.sh run
# Offline path (no key, no network): inspect the recorded run and its eval:
#   ./examples/agent_demo.sh inspect
#
# The live path spends at most 4 panel image calls and 20 chat calls. The first
# run pauses on the alias gate if the sample text has an ambiguous name pair;
# the script shows the `--status` / `--answer` recovery instead of guessing.

set -euo pipefail

cd "$(dirname "$0")/.."
OUT="${INKSTONE_DEMO_OUT:-comic_out/agent-demo}"
BOOK="${INKSTONE_DEMO_BOOK:-examples/scene1.txt}"

usage() {
  cat <<'EOF'
usage: examples/agent_demo.sh [run|status|resume|eval|inspect]

  run      live director run: 4 image calls, 20 chat calls, 16 turns
  status   read the checkpoint without a model call
  resume   resume the saved run (use after a pause or a stopped turn budget)
  eval     offline metrics over the run, strict
  inspect  offline: evaluate the committed fixture and print its manifest
EOF
}

run() {
  if [[ -z "${AGNES_API_KEY:-}" ]]; then
    echo "AGNES_API_KEY is not set. Use './examples/agent_demo.sh inspect' for the offline path." >&2
    exit 2
  fi
  uv run inkstone plan --book "$BOOK"
  uv run inkstone agent \
    --book "$BOOK" \
    --out "$OUT" \
    --image-budget 4 \
    --chat-budget 20 \
    --max-turns 16 \
    --require-review
  echo
  echo "artifacts:"
  echo "  $OUT/agent_state.json      checkpoint (resume from here)"
  echo "  $OUT/agent_trace.jsonl     one line per turn"
  echo "  $OUT/runs.jsonl            image calls, export and stops"
  echo "  $OUT/review/manifest.json  review packet: budgets, gates, knowledge digest"
  echo "  $OUT/review/prompts/       exact panel prompts"
  echo "  $OUT/index/ + $OUT/cas/    content-addressed panel and export bytes"
  echo "  $OUT/comic.pdf             the book (after a successful export)"
}

case "${1:-}" in
  run) run ;;
  status) uv run inkstone agent --out "$OUT" --status ;;
  resume) uv run inkstone agent --out "$OUT" --image-budget 4 --chat-budget 20 --max-turns 16 ;;
  eval) uv run inkstone eval --run "$OUT" --strict --format text ;;
  inspect)
    uv run inkstone eval --run tests/fixtures/agent_run --strict --format text
    echo
    echo "review/manifest.json (committed happy path):"
    uv run python -c "import json;print(json.dumps(json.load(open('tests/fixtures/agent_run/review/manifest.json')), ensure_ascii=False, indent=2))"
    ;;
  *) usage; exit 2 ;;
esac
