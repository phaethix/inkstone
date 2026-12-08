"""Agent artifacts share the CAS + review-packet path with ``generate``."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from core.agent.loop import run_comic_agent
from core.agent.state import AgentState
from tests.test_agent_production import FULL_RUN, FakeImage, ScriptedChat, _run


def _manifest(run_dir: Path) -> dict:
    return json.loads((run_dir / "review" / "manifest.json").read_text(encoding="utf-8"))


def test_completed_run_writes_a_review_packet_and_cas_manifests(tmp_path):
    chat = ScriptedChat(FULL_RUN)
    state, _image = _run(tmp_path, chat)

    assert state.status == "completed"
    root = tmp_path / "review"
    assert (root / "source.txt").read_text(encoding="utf-8") == state.source_text
    manifest = _manifest(tmp_path)
    assert manifest["surface"] == "agent"
    assert manifest["status"] == "completed"
    assert manifest["source_sha256"]
    assert manifest["model_snapshot"]["chat"]
    assert manifest["agent"]["image_budget"] == 4
    assert manifest["agent"]["gates"]["export_blocked"] is False
    assert (root / "plans" / "page_plan.json").is_file()
    assert (root / "plans" / "bible.json").is_file()
    assert (root / "pages.json").is_file()
    assert (root / "decisions.jsonl").is_file()
    assert (root / "structure_report.json").is_file()

    # Every drawn panel is a CAS object with a manifest under index/.
    assert state.panels
    for art in state.panels:
        assert art.cas_key.startswith("sha256:")
        assert art.prompt_digest.startswith("sha256:")
        assert (tmp_path / "index" / f"{art.cas_key.removeprefix('sha256:')}.json").is_file()
        assert (root / "prompts" / f"panel.{art.panel_id}.json").is_file()
    assert manifest["agent"]["cas"]["panels"] == [art.cas_key for art in state.panels]

    # The export is stored and bound to the page bytes.
    assert state.export_cas_key.startswith("sha256:")
    assert (tmp_path / "index" / f"{state.export_cas_key.removeprefix('sha256:')}.json").is_file()
    assert manifest["export_cas_key"] == state.export_cas_key

    # runs.jsonl is the cross-surface audit, not an agent-only file.
    runs = [
        json.loads(line)
        for line in (tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    kinds = {row["kind"] for row in runs}
    assert {"intent", "result", "export"} <= kinds
    assert any(row.get("source") == "agent" for row in runs if row["kind"] == "export")

    trace = [
        json.loads(line)
        for line in (tmp_path / "agent_trace.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    turns = [row for row in trace if row["kind"] == "turn"]
    assert turns and any("arguments" in row for row in turns)


def test_a_blocked_export_is_an_audited_gate(tmp_path):
    """A refused export must leave a gate row and a decision, not a silent no-op."""
    script = [
        {"action": "read_chapter", "chapter_index": 0},
        {"action": "extract_cast"},
        {"action": "plan_pages"},
        {"action": "export", "export_format": "pdf"},
        {"action": "ask_user", "question": "settle the aliases"},
    ]
    chat = ScriptedChat(
        script,
        cast=[
            {"name": "祥子", "l1_prompt": "a young rickshaw puller"},
            {"name": "骆驼祥子", "l1_prompt": "the same man after the camel trade"},
        ],
    )
    state, _image = _run(tmp_path, chat, budget=0)

    assert state.gates.export_blocked is True
    assert state.export_path == ""
    runs = [
        json.loads(line)
        for line in (tmp_path / "runs.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    gates = [row for row in runs if row["kind"] == "gate"]
    assert gates and "alias" in gates[0]["reason"]
    decisions = (tmp_path / "review" / "decisions.jsonl").read_text(encoding="utf-8")
    assert '"kind": "gate"' in decisions or '"kind":"gate"' in decisions
    assert _manifest(tmp_path)["status"] == "awaiting_user"


def test_a_paused_run_can_be_resumed_from_the_same_checkpoint(tmp_path):
    """agent_state + trace + review are one resume story, not three files."""
    first = [
        {"action": "read_chapter", "chapter_index": 0},
        {"action": "extract_cast"},
        {"action": "ask_user", "question": "continue?"},
    ]
    paused, _image = _run(tmp_path, ScriptedChat(first), budget=0)
    assert paused.status == "awaiting_user"
    assert _manifest(tmp_path)["status"] == "awaiting_user"

    checkpoint = AgentState.load(tmp_path / "agent_state.json")
    checkpoint.image_budget = 4  # the operator raises the image budget on resume
    resumed = asyncio.run(
        run_comic_agent(
            checkpoint,
            ScriptedChat(FULL_RUN),
            FakeImage(),
            state_path=tmp_path / "agent_state.json",
            answer="continue",
        )
    )
    assert resumed.status == "completed"
    manifest = _manifest(tmp_path)
    assert manifest["status"] == "completed"
    assert len(manifest["agent"]["cas"]["panels"]) == len(resumed.panels)
    trace = (tmp_path / "agent_trace.jsonl").read_text(encoding="utf-8")
    assert '"kind":"answer"' in trace


def test_retrieved_knowledge_has_a_recorded_provenance_digest(tmp_path):
    """The review manifest must let a human trace a plan back to the corpus."""
    import hashlib

    from core.eval.report import evaluate

    script = [
        {"action": "read_chapter", "chapter_index": 0},
        {"action": "retrieve_knowledge", "knowledge_query": "ink wash wuxia duel"},
        {"action": "ask_user", "question": "check the plan"},
    ]
    state, _image = _run(tmp_path, ScriptedChat(script), budget=0)
    assert state.knowledge_refs, "the bundled corpus should match this query"
    assert all(ref.digest.startswith("sha256:") for ref in state.knowledge_refs)

    manifest = _manifest(tmp_path)
    recorded = manifest["agent"]["knowledge"]
    assert recorded["doc_ids"] == [ref.doc_id for ref in state.knowledge_refs]
    digest = hashlib.sha256()
    for ref in state.knowledge_refs:
        digest.update(f"{ref.doc_id}:{ref.digest}".encode())
    assert recorded["digest"] == "sha256:" + digest.hexdigest()

    report = evaluate(tmp_path)
    assert report.metric("knowledge_provenance").status == "pass"


def test_the_agent_fixture_store_verifies_with_the_project_catalog():
    """Agent manifests use CAS/index too; `inkstone verify` must accept them."""
    from core.comic.cas import verify
    from core.pipelines.stage_registry import AGENT_MANIFEST_STAGES, manifest_stages

    fixture = Path(__file__).parent / "fixtures" / "agent_run"
    assert AGENT_MANIFEST_STAGES <= manifest_stages()
    assert verify(fixture, allowed_stages=manifest_stages()) == []
