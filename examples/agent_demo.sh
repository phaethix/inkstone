#!/usr/bin/env bash
# Inkstone agent demo — reproducible Agent evidence in under 15 minutes.
#
# Offline (no key, no network, no GPU): reads the committed fixture, which was
#   recorded with a scripted chat provider and a fake image provider. It exercises
#   the actual loop, budget/gate accounting, CAS/review writer and eval; it is not
#   a live model run and not real multimodal generation.
#   ./examples/agent_demo.sh inspect
#   ./examples/agent_demo.sh gates
#
# Live (free AGNES_API_KEY, no GPU, <= 4 panel images and 20 chat calls):
#   ./examples/agent_demo.sh run
#   ./examples/agent_demo.sh status
#   ./examples/agent_demo.sh eval

set -euo pipefail

cd "$(dirname "$0")/.."
OUT="${INKSTONE_DEMO_OUT:-comic_out/agent-demo}"
BOOK="${INKSTONE_DEMO_BOOK:-examples/scene1.txt}"
FIXTURE="tests/fixtures/agent_run"
BLOCKED="tests/fixtures/agent_gate_blocked"

usage() {
  cat <<'USAGE'
usage: examples/agent_demo.sh [command]

  inspect  offline scripted fixture: eval + CAS verify + status + review evidence
  gates    offline: prove the clean fixture passes and the gate fixture fails
  run      live director run: 4 image calls, 20 chat calls, 16 turns
  status   read the resume checkpoint without a model call
  resume   resume the saved run with the same caps
  eval     offline metrics over the saved live run, strict
USAGE
}

inspect() {
  echo "== eval (committed scripted fixture; no model call, no network) =="
  uv run inkstone eval --run "$FIXTURE" --strict --format text
  echo
  echo "== CAS/index integrity =="
  uv run inkstone verify --out "$FIXTURE"
  echo
  echo "== resume checkpoint =="
  uv run inkstone agent --out "$FIXTURE" --status
  echo
  echo "== budgets and gates from the review manifest =="
  uv run python - "$FIXTURE" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
manifest = json.loads((root / "review" / "manifest.json").read_text(encoding="utf-8"))
agent = manifest.get("agent", {})
print("surface:", manifest.get("surface"))
print(
    "budgets:",
    f"images {agent.get('image_calls')}/{agent.get('image_budget')},",
    f"chat {agent.get('chat_calls')}/{agent.get('chat_budget')},",
    f"turns {agent.get('turns')}/{agent.get('max_turns')}",
)
print("gates:", json.dumps(agent.get("gates", {}), ensure_ascii=False))
print("cas panels:", agent.get("cas", {}).get("panels"))
print("export key:", manifest.get("export_cas_key"))
print("knowledge:", agent.get("knowledge", {}).get("doc_ids"))
PY
  echo
  echo "== first scripted trace turn (action + arguments + counters) =="
  head -1 "$FIXTURE/agent_trace.jsonl"
  echo
  echo "== panel prompt digest and manifest files =="
  uv run python - "$FIXTURE" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
prompt = json.loads((root / "review" / "prompts" / "panel.p1.json").read_text(encoding="utf-8"))
print("panel:", prompt["panel_id"], "prompt_digest:", prompt["prompt_digest"])
print("index manifests:", len(list((root / "index").glob("*.json"))))
print("cas objects:", len(list((root / "cas").rglob("*.bin"))))
PY
}

gates() {
  echo "== clean scripted fixture: strict must pass =="
  uv run inkstone eval --run "$FIXTURE" --strict --format text
  echo
  echo "== gate-blocked fixture: strict must FAIL (exit 1) =="
  set +e
  uv run inkstone eval --run "$BLOCKED" --strict --format text
  code=$?
  set -e
  echo
  if [[ $code -eq 1 ]]; then
    echo "OK: export_gate_clear failed under the unresolved alias gate."
  else
    echo "UNEXPECTED: strict exit code was $code, expected 1" >&2
    exit 1
  fi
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
  echo "  $OUT/agent_trace.jsonl     one line per turn, with arguments"
  echo "  $OUT/runs.jsonl            image calls, export and stops"
  echo "  $OUT/review/manifest.json  budgets, gates, CAS keys, knowledge digest"
  echo "  $OUT/review/prompts/       exact panel prompts"
  echo "  $OUT/index/ + $OUT/cas/    content-addressed panel and export bytes"
  echo "  $OUT/comic.pdf             the book (after a successful export)"
}

case "${1:-}" in
  inspect) inspect ;;
  gates) gates ;;
  run) run ;;
  status) uv run inkstone agent --out "$OUT" --status ;;
  resume) uv run inkstone agent --out "$OUT" --image-budget 4 --chat-budget 20 --max-turns 16 ;;
  eval) uv run inkstone eval --run "$OUT" --strict --format text ;;
  *) usage; exit 2 ;;
esac
