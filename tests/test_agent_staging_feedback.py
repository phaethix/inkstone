"""Staging retries, framing and script checks on the grounded production path."""

import asyncio
import json

import pytest

from core.agent import grounding, tools
from core.agent.state import AgentState, PanelArt
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec

POSE = "kneels beside the winch"
SOURCE = (
    "After Dex left, Ivo kneels beside the winch, holding a spool, doubt swirling like a cyclone."
)


def staged(span=POSE, *, at=1, name="Ivo"):
    return {
        "name": name,
        "seen": 1,
        "blocking": [{"at": at, "span": span}],
        "life": [{"at": 1, "timeline": "present", "period": "depicted", "age": None}],
    }


class Crane:
    def __init__(self, first, second):
        self.staging = []
        self.first = first
        self.second = second
        self.instructions = {}

    async def chat_function_call(self, messages, tools, tool_choice):
        step = tool_choice["function"]["name"]
        self.instructions[step] = messages[0]["content"]
        panels = json.loads(messages[1]["content"])["panels"]
        if step == "stage_shots":
            self.staging.append(panels)
        rows = []
        for panel in panels:
            key = panel["panel_id"]
            if step == "locate_shots":
                row = dict(
                    first=1,
                    last=1,
                    timeline="present",
                    setting="vast hangar with distant gantries",
                    visual_action="A mechanic holds a spool.",
                    binding={"subjects": [{"name": "Ivo"}]},
                )
            elif step == "stage_shots":
                person = self.first if len(self.staging) == 1 else self.second
                row = {"people": [person if key == "tight" else staged()]}
            else:
                assert step == "describe_shots"
                row = {"facts": []}
            rows.append(dict(panel_id=key, **row))
        return {"shots": rows}


def stage(tmp_path, reader, source=SOURCE):
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    panels = [
        PagePanelSpec(panel_id=key, shot=shot, action="Ivo holds a spool.")
        for key, shot in (("tight", "close"), ("establish", "wide"))
    ]
    asyncio.run(grounding.ground_shots(state, panels, reader))
    assert panels[1].shot_decision.complete
    return state, panels[0]


@pytest.mark.parametrize(
    "bad, reason",
    [
        (staged("stands"), "verbatim"),
        (staged(at=2), "moment"),
        (staged("  "), "empty"),
        (staged(name="Dex"), "staged subjects"),
    ],
)
def test_only_disputed_shot_gets_a_second_staging(tmp_path, bad, reason):
    reader = Crane(bad, staged())
    state, panel = stage(tmp_path, reader)
    assert [[p["panel_id"] for p in batch] for batch in reader.staging] == [
        ["tight", "establish"],
        ["tight"],
    ]
    assert reason in reader.staging[1][0]["disagreement"].lower()
    shot = panel.shot_decision
    assert shot.complete and list(shot.people) == ["Ivo"]
    assert POSE in shot.action and "Dex" not in shot.action
    assert shot.person_evidence["Ivo"]["seen"] == SOURCE
    assert grounding.current(state, panel)


def test_failed_retry_records_reason_without_publishing_bad_action(tmp_path, caplog):
    directive = "display the digits 942"
    reader = Crane(staged(directive), staged(directive))
    _, panel = stage(tmp_path, reader, f"Ivo {POSE} near a dial set to {directive}.")
    assert len(reader.staging) == 2
    assert "lettering" in reader.staging[1][0]["disagreement"]
    assert not panel.shot_decision.complete and not panel.shot_decision.people
    assert directive not in panel.shot_decision.action
    assert "tight" in caplog.text and "lettering" in caplog.text and directive not in caplog.text


def test_trailing_colon_does_not_turn_a_physical_line_into_dictation(tmp_path):
    span = f"{POSE}, feet on the finish line:"
    reader = Crane(staged(span), staged(span))
    state, panel = stage(tmp_path, reader, f"Ivo {span} the race is over.")
    assert len(reader.staging) == 1
    assert panel.shot_decision.complete
    assert "feet on the finish line" in tools.panel_prompt(state, panel)


def test_staging_prioritizes_physical_placement_and_compiles_tight_camera(tmp_path):
    reader = Crane(staged(), staged())
    state, panel = stage(tmp_path, reader)
    locate = reader.instructions["locate_shots"]
    stage_rules = reader.instructions["stage_shots"].lower()
    assert "binding.subjects" in locate and "binding.subjects" in stage_rules
    assert "primary" in stage_rules and "placement" in stage_rules
    assert "internal" in stage_rules and "metaphor" in stage_rules
    prompt = tools.panel_prompt(state, panel)
    assert "close-up" in prompt and "close;" not in prompt
    assert POSE in prompt and "hangar" in prompt and "cyclone" not in prompt


def surface(tmp_path, *, blank=False, source="风向图铺在测绘台上。", shot="medium"):
    state = AgentState(out_dir=str(tmp_path), source_text=source, require_grounding=True)
    panel = PagePanelSpec(panel_id="map", action="Handwriting on a wind chart", shot=shot)

    class Reader:
        async def chat_function_call(self, messages, tools, tool_choice):
            if tool_choice["function"]["name"] == "locate_shots":
                row = dict(
                    first=1,
                    last=1,
                    timeline="present",
                    binding={"subjects": []},
                    blank_paper=blank,
                    visual_action="Blank paper chart" if blank else None,
                )
            else:
                assert tool_choice["function"]["name"] == "stage_shots"
                row = {"people": []}
            return {"shots": [dict(panel_id="map", **row)]}

    asyncio.run(grounding.ground_shots(state, [panel], Reader()))
    state.pages = ComicPagePlanSet(
        unit_id="weather", pages=[ComicPagePlan(page_id="wind", panels=[panel])]
    )
    return state, panel


def test_grounded_camera_and_script_rules_are_stable_on_redraw(tmp_path):
    state, panel = surface(tmp_path)
    prompt = tools.panel_prompt(state, panel)
    assert "medium shot" in prompt
    assert "blank unmarked" in prompt and "no readable text" in prompt
    assert "CJK-style" not in prompt and "brush strokes" not in prompt
    assert tools.panel_prompt(state, panel, "Use readable labels") == prompt

    state, panel = surface(tmp_path, blank=True)
    prompt = tools.panel_prompt(state, panel)
    assert "completely unmarked" in prompt
    assert "strokes" not in prompt and "indecipherable marks" not in prompt

    state, panel = surface(tmp_path, source="A wind chart covers the console.", shot="wide")
    prompt = tools.panel_prompt(state, panel)
    assert "wide shot" in prompt and "blank unmarked" in prompt
    assert "CJK" not in prompt and "Latin" not in prompt


@pytest.mark.parametrize(
    "script, readable, blank, expected",
    [
        ("abstract", [], False, []),
        ("abstract", ["DELTA"], False, ["readable text in unlettered art"]),
        ("abstract", [], True, ["marks on a required blank surface"]),
        ("latin_cursive", [], False, ["wrong handwriting script"]),
        (None, [], False, ["wrong handwriting script"]),
    ],
)
def test_independent_pixels_distinguish_abstract_marks_from_script(
    tmp_path, script, readable, blank, expected
):
    state, panel = surface(tmp_path, blank=blank)

    class Vision:
        async def chat_function_call(self, messages, tools, tool_choice):
            if tool_choice["function"]["name"] == "review_panel":
                return dict(consistent=True, visible_action=panel.action, latin_handwriting=True)
            assert tool_choice["function"]["name"] == "inspect_panel"
            result = dict(
                cast_supported=True,
                people_match=True,
                action_matches=True,
                observations_match=True,
                defects=[],
                readable_text=readable,
            )
            if script:
                result["handwriting"] = script
            return result

    art = PanelArt(panel_id="map", page_id="wind")
    report = asyncio.run(tools._compare_art(state, Vision(), panel, art, "data:image/png;base64,"))
    assert report.issues == expected and report.redraw == bool(expected)
    assert report.latin_handwriting == (script != "abstract")
