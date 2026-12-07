# Candidate harness: beat self-check

An A/B candidate for the page planner. It is a full harness tree (copy of the
builtin one) with one change: `stages/page_plan.md` ends with a short
"Before you answer" pass that makes the model name the turns in the excerpt
before it emits pages, and cut pages that repeat work.

Use it as an experiment candidate; it never replaces the builtin tree:

```bash
uv run inkstone experiment plan \
  --book examples/sample_novel.txt \
  --out comic_out/exp-beat-selfcheck \
  --candidate base \
  --candidate examples/harness_candidates/beat_coverage \
  --shared-evidence
```

Then `inkstone experiment pick --run ... --choice A --why "..."`. A candidate
only becomes the default after a human picks it and `experiment compose` writes
it somewhere new.
