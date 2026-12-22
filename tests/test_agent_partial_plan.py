"""Partial plan recovery must preserve accepted art on the same page."""

import asyncio
import json
from collections import Counter

import pytest
from PIL import Image

from core.agent import tools
from core.agent.budget import CountingChat
from core.agent.state import AgentState, ChapterRef
from core.schemas import CharacterAsset
from tests.agent_responses import shot_response

SCENES = {
    "orbit": "Yara deploys the solar sail.",
    "dock": "Yara signals the orbital tug.",
    "spin": "Yara rotates the habitat.",
    "grow": "Yara harvests the first radish.",
}


class Voyage:
    def __init__(self, recover):
        self.recover = recover
        self.calls = Counter()
        self.batches = []
        self.draws = []

    async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
        step = tool_choice["function"]["name"]
        self.calls[step] += 1
        if step == "plan_comic_pages":
            panels = [dict(panel_id=k, action=v) for k, v in SCENES.items()]
            return dict(unit_id="arc", pages=[dict(page_id="mission", panels=panels)])
        if step == "review_panel":
            return dict(
                consistent=True,
                visible_action=SCENES["dock"],
                visible_people=[dict(name="Yara", apparent_stage="adult")],
            )
        if step == "inspect_panel":
            return shot_response(step, "Yara")
        ids = [row["panel_id"] for row in json.loads(messages[1]["content"])["panels"]]
        self.batches.append((step, ids))
        rows = []
        for key in ids:
            index = list(SCENES).index(key) + 1
            row = shot_response(step, "Yara", panel_id=key, sentence=index)["shots"][0]
            if (
                step == "locate_shots"
                and key == "orbit"
                and (not self.recover or self.calls[step] == 1)
            ):
                row.update(first=0, last=0, binding=None)
            rows.append(row)
        return dict(shots=rows)

    async def generate_single_image(self, prompt, **kwargs):
        self.draws.append(prompt)
        return Image.new("RGB", (40, 60), "navy")


@pytest.mark.parametrize("recover", [False, True])
def test_one_targeted_repair_leaves_other_decisions_and_reviews_untouched(tmp_path, recover):
    source = " ".join(SCENES.values())
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chapters=[ChapterRef(index=0, read=True, text=source)],
        characters=[CharacterAsset(name="Yara")],
        chat_budget=40,
    )
    provider = Voyage(recover)

    def execute(action, **kwargs):
        return asyncio.run(
            tools.execute(
                state,
                tools.Decision(action=action, **kwargs),
                CountingChat(provider, state),
                provider,
            )
        )

    message = execute("plan_pages")
    assert "dock" in message and "orbit" in message and "render" in message
    assert not state.pages.pages[0].panels[0].shot_decision.complete
    execute("render_panel", panel_id="orbit")
    assert state.image_calls == 0
    assert execute("export").startswith("export refused:") and not state.export_path
    execute("render_panel")
    assert provider.draws and SCENES["dock"].replace("Yara", "person A") in provider.draws[0]
    art = state.panel("dock")
    assert art.consistent and art.reviewed_shot
    snapshot = art.model_dump()
    originals = [spec.model_dump() for spec in state.pages.pages[0].panels[1:]]
    provider.batches.clear()
    execute("plan_pages", replan=True)
    assert provider.calls["plan_comic_pages"] == 1
    assert provider.batches and all(ids == ["orbit"] for _, ids in provider.batches)
    assert state.panel("dock").model_dump() == snapshot
    remaining = {spec.panel_id: spec.model_dump() for spec in state.pages.pages[0].panels}
    assert remaining["dock"] == originals[0]
    assert remaining["spin"] == originals[1]
    assert remaining["grow"] == originals[2]
    if recover:
        assert state.pages.pages[0].panels[0].shot_decision.complete
        assert [s.model_dump() for s in state.pages.pages[0].panels[1:]] == originals
    else:
        assert "orbit" not in state.planned_panel_ids()
        path = tmp_path / "checkpoint.json"
        state.save(path)
        state = AgentState.load(path)
        spent = state.chat_calls
        for replan in (False, True):
            execute("plan_pages", replan=replan)
        assert state.chat_calls == spent
        assert "orbit" not in state.planned_panel_ids()
        # Ready first draws chain after a keep; the ungrounded panel is gone.
        assert state.image_calls == 3
        assert state.panel("orbit") is None
