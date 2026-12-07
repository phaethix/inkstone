# Agent-run fixture

`agent_state.json` and `agent_trace.jsonl` here are a small synthetic completed
director run, kept only so `inkstone eval` and the offline `Eval` workflow have a
stable checkpoint to read. No page images, PDFs, or provider calls are part of
this fixture, and the `out_dir` paths inside the JSON are not shipped files.

The JSON loads through `core.agent.state.AgentState`, and every agent metric in
`core/eval` computes from it without a network call.
