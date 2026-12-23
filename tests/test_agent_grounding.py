"""Exercise the production boundary with scripted language and vision providers."""

import asyncio
import base64
import io
import json
import os
import re

import pytest
from PIL import Image

from core.agent import grounding, tools
from core.agent.state import AgentState, BibleCharacter, ChapterRef, PanelArt
from core.api import get_chat_provider
from core.schemas import CharacterAsset, ComicPagePlan, ComicPagePlanSet, PagePanelSpec, PanelPerson

LINES = [
    "芮岚在山顶校准了风速仪。",
    "沐禾十一岁，穿着橙色滑翔连体服。",
    "沐禾和一名领航员从悬崖跃入上升气流。",
    "沐禾眨了眨眼睛。",
    "“当心风刮伤脸！”",
    "领航员的头发卷曲，下巴有一颗痣。",
    "领航员将双手按在护膝上。",
    "沐禾十七岁时穿着银色竞速装。",
]
ACTION = "A young flyer and a navigator launch together into a thermal."


def setup_plan(tmp_path, monkeypatch, action=ACTION):
    source = "".join(LINES)
    state = AgentState(
        out_dir=str(tmp_path),
        source_text=source,
        chapters=[ChapterRef(index=0, read=True, text=source)],
        characters=[CharacterAsset(name="芮岚", l1_prompt="weather observer")],
        bible={
            "沐禾": BibleCharacter(
                name="沐禾",
                face_lock=LINES[3],
                hair_lock="卷曲",
                stage_evidence={"hair": {"child": LINES[5]}},
            )
        },
    )
    spec = PagePanelSpec(
        panel_id="jump",
        action=action,
        source_beat=LINES[0],
        caption=LINES[0],
        characters=["芮岚", "沐禾@adult"],
        resolved_cast={"芮岚": PanelPerson(timeline="present", outfit=LINES[6])},
    )

    async def plan(*args, **kwargs):
        return ComicPagePlanSet(
            unit_id="ridge", pages=[ComicPagePlan(page_id="ridge", panels=[spec])]
        )

    monkeypatch.setattr(tools, "plan_comic_pages", plan)
    return state, spec


class Flights:
    def __init__(self):
        self.calls = []
        self.moment = 3
        self.look_checks = [dict(index=0, verdict="literal", span="橙色滑翔连体服")]
        self.check = {
            "cast_supported": True,
            "action_matches": True,
            "people_match": True,
            "observations_match": True,
            "defects": [],
            "readable_text": [],
        }
        self.inventory = {
            "consistent": False,
            "redraw": True,
            "appearance_consistent": False,
            "issues": ["沐禾: visible clothing contradicts the clothing decided for this time"],
            "visible_action": "Two gliders taking off from a cliff",
            "visible_people": [
                {
                    "name": "沐禾",
                    "apparent_stage": "child",
                    "apparent_age": 11,
                    "outfit": "orange flying suit",
                },
                {"name": "领航员", "apparent_stage": "adult"},
            ],
        }

    async def chat_function_call(self, messages, tools, tool_choice):
        name = tool_choice["function"]["name"]
        self.calls.append(name)
        if name == "locate_shots":
            data = json.loads(messages[1]["content"])
            assert data["source"]["3"] == LINES[2]
            assert data["panels"][0]["caption"] == LINES[0]
            assert "characters" not in data["panels"][0]
            return {
                "shots": [
                    {
                        "panel_id": "jump",
                        "first": self.moment,
                        "last": self.moment,
                        "context": [2, 4, 5, 6, 7],
                        "timeline": "present",
                        "binding": {"subjects": [{"name": "沐禾"}, {"name": "领航员"}]},
                    }
                ]
            }
        if name == "stage_shots":
            data = json.loads(messages[1]["content"])["panels"][0]
            assert data["moment"] == LINES[2]
            assert LINES[7] not in data["source"].values()
            return {
                "shots": [
                    {
                        "panel_id": "jump",
                        "people": [
                            {
                                "name": "沐禾",
                                "seen": 3,
                                "age": 11,
                                "age_at": 2,
                                "stage": "teen",
                                "life": [
                                    dict(
                                        at=2,
                                        timeline="present",
                                        period="depicted",
                                        age=11,
                                        same_scene=True,
                                    ),
                                    dict(at=3, timeline="present", period="depicted", age=None),
                                ],
                                "support": [2],
                            },
                            dict(
                                name="领航员",
                                seen=3,
                                stage="adult",
                                support=[6],
                                life=[
                                    dict(at=3, timeline="present", period="depicted", age=None),
                                    dict(
                                        at=6,
                                        timeline="present",
                                        period="depicted",
                                        age=None,
                                        same_scene=True,
                                    ),
                                ],
                            ),
                            {"name": "芮岚", "seen": 1, "support": [1], "life": []},
                        ],
                    }
                ]
            }
        if name == "describe_shots":
            return {
                "shots": [
                    {
                        "panel_id": "jump",
                        "facts": [
                            {
                                "owner": "沐禾",
                                "field": "outfit",
                                "category": "worn_garment",
                                "at": 2,
                                "phrase": "橙色滑翔连体服",
                            },
                            dict(
                                owner="沐禾",
                                field="hair",
                                category="scalp_hair",
                                at=6,
                                phrase="卷曲",
                            ),
                            dict(
                                owner="沐禾",
                                field="face",
                                category="facial_feature",
                                at=6,
                                phrase="下巴有一颗痣",
                            ),
                            dict(
                                owner="沐禾",
                                field="outfit",
                                category="worn_garment",
                                at=8,
                                phrase="银色竞速装",
                            ),
                            dict(
                                owner="沐禾", field="face", category="action", at=4, phrase=LINES[3]
                            ),
                            dict(
                                owner="沐禾", field="face", category="speech", at=5, phrase=LINES[4]
                            ),
                            {
                                "owner": "领航员",
                                "field": "outfit",
                                "category": "action",
                                "at": 7,
                                "phrase": "将双手按在护膝上",
                            },
                        ],
                    }
                ]
            }
        if name == "verify_looks":
            return {"shots": [dict(panel_id="jump", checks=self.look_checks)]}
        assert name in {"review_panel", "inspect_panel"}
        content = messages[1]["content"]
        pixels = base64.b64decode(content[-1]["image_url"]["url"].split(",")[1])
        assert Image.open(io.BytesIO(pixels)).getpixel((0, 0)) == (12, 34, 56)
        assert "领航员" in content[0]["text"] and "芮岚" not in content[0]["text"]
        return self.inventory if name == "review_panel" else self.check


@pytest.mark.parametrize("action", [ACTION, LINES[2], "两位飞行者借山崖边的热风腾空。"])
def test_plan_grounds_before_cast_and_never_reselects_on_resume(tmp_path, monkeypatch, action):
    state, spec = setup_plan(tmp_path, monkeypatch, action)
    chat = Flights()
    asyncio.run(tools._plan_pages(state, chat))
    assert spec.source_beat == LINES[2]
    shot = spec.shot_decision
    assert shot.action == action and shot.caption == LINES[0]
    assert set(shot.people) == {"沐禾", "领航员"}
    flyer = shot.people["沐禾"]
    assert (flyer.stage, flyer.age, flyer.outfit) == ("child", 11, "橙色滑翔连体服")
    assert flyer.face == flyer.hair == shot.people["领航员"].outfit == ""
    assert shot.evidence["沐禾"] == dict(face="unspecified", hair="unspecified", outfit=LINES[1])
    assert shot.evidence["领航员"]["outfit"] == "unspecified"
    spec.resolved_cast = {"芮岚": PanelPerson(timeline="past", face=LINES[4])}
    path = tmp_path / "plan.json"
    state.save(path)
    loaded = AgentState.load(path)
    panel = loaded.pages.pages[0].panels[0]
    prompt = tools.panel_prompt(loaded, panel, "Remove 领航员; keep 芮岚 instead.")
    assert "芮岚" not in prompt and "Remove" not in prompt and "领航员" not in prompt
    assert "person A, person B" in prompt
    drawn = action.replace("沐禾", "person A").replace("领航员", "person B")
    if re.search(r"[\u3400-\u9fff]", drawn):
        assert drawn not in prompt
        assert any(
            token in prompt.casefold()
            for token in ("cliff", "thermal", "leap", "rise", "flyer", "navigator", "air")
        )
    else:
        assert drawn in prompt
    assert "橙色滑翔连体服" not in prompt
    assert "orange gliding jumpsuit" in prompt
    assert panel.shot_decision == shot and panel.resolved_cast == shot.people
    assert chat.calls == ["locate_shots", "stage_shots", "describe_shots", "verify_looks"]


def test_unlocated_action_cannot_inherit_a_verbatim_beat(tmp_path, monkeypatch):
    state, spec = setup_plan(tmp_path, monkeypatch, "A meteor splits above the ice.")
    chat = Flights()
    chat.moment = 0
    asyncio.run(tools._plan_pages(state, chat))
    assert not spec.source_beat and not spec.shot_decision.complete
    assert not spec.shot_decision.people
    assert chat.calls == ["locate_shots"]


def reviewed(tmp_path, monkeypatch, chat):
    state, spec = setup_plan(tmp_path, monkeypatch)
    asyncio.run(tools._plan_pages(state, chat))
    path = tmp_path / "jump.png"
    Image.new("RGB", (20, 30), (12, 34, 56)).save(path)
    art = PanelArt(panel_id="jump", page_id="ridge", path=str(path))
    state.panels.append(art)
    asyncio.run(
        tools.execute(state, tools.Decision(action="review_panel", panel_id="jump"), chat, None)
    )
    return state, spec, art


def test_pixel_comparison_overrules_clothing_issue_and_expires_on_redraw(tmp_path, monkeypatch):
    chat = Flights()
    state, spec, art = reviewed(tmp_path, monkeypatch, chat)
    assert chat.calls[-2:] == ["review_panel", "inspect_panel"]
    assert art.consistent and not art.issues and not art.redraw_requested

    class Draw:
        async def generate_single_image(self, prompt, **kwargs):
            return Image.new("RGB", (20, 30), (56, 34, 12))

    state.chat_budget = 1  # cannot afford both checks on the replacement
    message = asyncio.run(
        tools.execute(
            state,
            tools.Decision(action="redraw_panel", panel_id="jump", note="Remove 领航员"),
            chat,
            Draw(),
        )
    )
    assert art.redraws == 0 and art.consistent
    assert "review" in message
    assert "Remove" not in (art.prompt or "")


@pytest.mark.parametrize("has_text", [False, True])
def test_review_rejects_disputed_cast_without_restaging(tmp_path, monkeypatch, has_text):
    class OmittedFlyer(Flights):
        async def chat_function_call(self, messages, tools, tool_choice):
            name = tool_choice["function"]["name"]
            if name == "inspect_panel" and "inspect_panel" not in self.calls:
                self.calls.append(name)
                return dict(
                    self.check, cast_supported=False, readable_text=["XP"] if has_text else []
                )
            result = await super().chat_function_call(messages, tools, tool_choice)
            if name == "stage_shots" and self.calls.count(name) == 1:
                result["shots"][0]["people"].pop(0)
            return result

    chat = OmittedFlyer()
    state, spec, art = reviewed(tmp_path, monkeypatch, chat)
    assert set(spec.shot_decision.people) == {"沐禾", "领航员"}
    assert chat.calls.count("locate_shots") == 1
    # Grounding may restore the omitted planned subject. Pixels cannot revise the cast.
    assert chat.calls.count("stage_shots") == 1
    assert chat.calls.count("inspect_panel") == 1
    assert state.image_calls == 0
    assert not art.consistent and art.redraw_requested
    assert any("cast" in issue for issue in art.issues)
    if has_text:
        assert any("readable" in issue for issue in art.issues)
    assert tools._letter_pages(state).startswith("cannot letter:")


def test_replaced_pixels_or_modified_shot_invalidate_review(tmp_path, monkeypatch):
    state, spec, art = reviewed(tmp_path, monkeypatch, Flights())
    assert art.consistent
    Image.new("RGB", (20, 30), (123, 45, 67)).save(art.path)
    assert "changed after review" in tools._letter_pages(state)
    spec.shot_decision.people.clear()
    assert "needs a source-grounded shot" in tools._letter_pages(state)


def test_stale_rejection_is_rechecked_before_spending_an_image(tmp_path, monkeypatch):
    state, spec = setup_plan(tmp_path, monkeypatch)
    state.pages = ComicPagePlanSet(
        unit_id="u", pages=[ComicPagePlan(page_id="ridge", panels=[spec])]
    )
    path = tmp_path / "glide.png"
    Image.new("RGB", (20, 30), (12, 34, 56)).save(path)
    art = PanelArt(
        panel_id="jump",
        page_id="ridge",
        path=str(path),
        consistent=False,
        redraw_requested=True,
        issues=["芮岚 missing"],
    )
    state.panels = [art]
    chat = Flights()
    decision = tools.Decision(action="redraw_panel", panel_id="jump")
    asyncio.run(tools.execute(state, decision, chat, None))
    assert art.consistent and not art.redraw_requested and state.image_calls == 0
    assert chat.calls[-2:] == ["review_panel", "inspect_panel"]


def test_loaded_cache_without_decision_never_falls_back_to_a_preview(tmp_path, monkeypatch):
    state, spec = setup_plan(tmp_path, monkeypatch)
    asyncio.run(tools._plan_pages(state, Flights()))
    spec.shot_decision = None
    path = tmp_path / "old.json"
    state.save(path)
    loaded = AgentState.load(path)
    with pytest.raises(ValueError, match="ground"):
        tools.panel_prompt(loaded, loaded.pages.pages[0].panels[0])


def test_supported_feature_requires_an_observation(tmp_path, monkeypatch):
    class Portrait(Flights):
        async def chat_function_call(self, messages, tools, tool_choice):
            result = await super().chat_function_call(messages, tools, tool_choice)
            if tool_choice["function"]["name"] == "describe_shots":
                result["shots"][0]["facts"].append(
                    dict(owner="领航员", field="hair", category="scalp_hair", at=6, phrase="卷曲")
                )
            return result

    chat = Portrait()
    chat.look_checks.append(dict(index=1, verdict="literal", span="卷曲"))
    _, spec, art = reviewed(tmp_path, monkeypatch, chat)
    assert spec.shot_decision.people["领航员"].hair == "卷曲"
    assert spec.shot_decision.evidence["领航员"]["hair"] == LINES[5]
    assert art.redraw_requested and not art.consistent


def test_translated_garment_keeps_original_evidence(tmp_path, monkeypatch):
    class Translated(Flights):
        async def chat_function_call(self, messages, tools, tool_choice):
            result = await super().chat_function_call(messages, tools, tool_choice)
            if tool_choice["function"]["name"] == "describe_shots":
                result["shots"][0]["facts"][0]["phrase"] = "orange flying suit"
            return result

    state, spec = setup_plan(tmp_path, monkeypatch, "Two flyers in a thermal fill the frame.")
    state.era_forbidden_wardrobe = ["flying suit"]
    chat = Translated()
    chat.look_checks[0]["verdict"] = "translation"
    asyncio.run(tools._plan_pages(state, chat))
    assert spec.shot_decision.evidence["沐禾"]["outfit"] == LINES[1]
    prompt = tools.panel_prompt(state, spec)
    assert "orange flying suit" in prompt and "fill the frame" in prompt
    assert "must not add" not in prompt


@pytest.mark.skipif(os.getenv("INKSTONE_LIVE_SHOT") != "1", reason="uses configured chat provider")
def test_live_cross_language_source_binding(tmp_path):
    """No scripted sentence IDs, cast, or appearance answers. No image generation."""
    source = (
        "莲珂在礁石上数海鸟。"
        "十岁的蒲冬穿着紫色潜水衣，和潜伴一起潜入珊瑚礁。"
        "三十岁的蒲冬穿着灰色工装，在码头修理发动机。"
    )
    state = AgentState(out_dir=str(tmp_path), source_text=source)
    spec = PagePanelSpec(
        panel_id="reef",
        characters=["莲珂"],
        source_beat="莲珂在礁石上数海鸟。",
        caption="莲珂在礁石上数海鸟。",
        action="Two divers descend among the corals.",
    )
    asyncio.run(grounding.ground_shots(state, [spec], get_chat_provider()))
    shot = spec.shot_decision
    assert shot.source_beat == "十岁的蒲冬穿着紫色潜水衣，和潜伴一起潜入珊瑚礁。"
    assert shot.action == spec.action and len(shot.people) == 2 and "莲珂" not in shot.people
    diver = shot.people["蒲冬"]
    assert (diver.stage, diver.age) == ("child", 10)
    assert "潜水衣" in diver.outfit and shot.evidence["蒲冬"]["outfit"] == shot.source_beat


@pytest.mark.parametrize("defect", ["text", "garment", "missing", "stage", "action"])
def test_keep_cannot_bypass_pixels_or_missing_observation(tmp_path, monkeypatch, defect):
    chat = Flights()
    chat.inventory.update(consistent=True, redraw=False, issues=[], appearance_consistent=True)
    if defect == "text":
        chat.inventory["readable_text"] = ["XC-93"]
    if defect == "garment":
        chat.check["defects"] = ["A different garment is visible"]
    if defect == "missing":
        chat.inventory["visible_people"] = []
    if defect == "stage":
        chat.inventory["visible_people"][0]["apparent_stage"] = "adult"
    if defect == "action":
        chat.check["action_matches"] = False
    state, _, art = reviewed(tmp_path, monkeypatch, chat)
    assert art.consistent is False and art.redraw_requested
    state.image_budget = state.image_calls
    assert tools._letter_pages(state).startswith("cannot letter:")
    assert tools._export(state, tools.Decision(action="export")).startswith("export refused:")
