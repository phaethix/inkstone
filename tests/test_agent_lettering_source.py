"""Lettering is normalized to source spans before drawing, never paraphrased."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from core.agent.state import AgentState, ChapterRef, PanelArt
from core.agent.tools import (
    _letter_pages,
    _normalize_plan_captions,
    _sanitize_plan_lettering_notes,
)
from core.comic.lettering_lang import normalize_lettering_to_source
from core.schemas import ComicPagePlan, ComicPagePlanSet

SOURCE = (
    "这天清晨返回维也纳。"
    "你，从来也没有认识过我的你啊！"
    "现在我在这个世界上只有你，只有你一个人，可是你从来也没有认识过我。"
    "如果你手里拿着这封信，那你就知道，是个已死的女人在这里向你诉说她的身世，"
    "诉说她的生命。"
)


def _state(tmp_path: Path) -> AgentState:
    state = AgentState(out_dir=str(tmp_path), source_text=SOURCE)
    state.chapters = [ChapterRef(index=0, text=SOURCE, read=True, chars=len(SOURCE))]
    page = ComicPagePlan(
        page_id="page1",
        panels=[
            {
                "panel_id": "p1a",
                "caption": "这天清晨，他返回维也纳，回到寓所。",
            },
            {
                "panel_id": "p2a",
                "caption": "“你，从来也没有认识过我的你啊！”",
            },
            {
                "panel_id": "p3b",
                "caption": "现在我在这个世界上只有你，只有你一个人。",
            },
            {
                "panel_id": "p4b",
                "caption": (
                    "如果你手里拿着这封信，那你就知道，是个已死的女人在这里向你诉说她的身世。"
                ),
            },
        ],
    )
    state.pages = ComicPagePlanSet(unit_id="u", pages=[page])
    state.panels = []
    for spec in page.panels:
        path = tmp_path / f"{spec.panel_id}.png"
        Image.new("RGB", (120, 120), (60, 80, 110)).save(path)
        state.panels.append(PanelArt(panel_id=spec.panel_id, page_id=page.page_id, path=str(path)))
    return state


def test_lettering_is_normalized_to_source_or_dropped(tmp_path):
    state = _state(tmp_path)

    detail = _letter_pages(state)

    captions = {spec.panel_id: spec.caption for spec in state.pages.pages[0].panels}
    assert captions["p1a"] == "这天清晨返回维也纳。", "the paraphrase must use source wording"
    assert captions["p2a"] == "你，从来也没有认识过我的你啊！"
    assert captions["p3b"] == "现在我在这个世界上只有你，只有你一个人"
    assert captions["p4b"] == (
        "如果你手里拿着这封信，那你就知道，是个已死的女人在这里向你诉说她的身世"
    )
    assert "0/4" not in detail
    lettering = state.lettering[0]
    assert lettering.boxes == 4
    assert lettering.valid_spans == 4
    assert lettering.invalid_spans == 0
    assert lettering.issues == []
    assert Path(lettering.lettered_path).is_file()


LIVE_SOURCE = (
    "这天清晨返回维也纳。这封信大约有二三十页，是个陌生女人的笔迹，"
    "我好奇心切，轻手轻脚地围着那堆越码越高的书堆，"
    "当时象着了魔似的被你吸引住了。"
)


def test_the_four_live_caption_cases_use_source_spans():
    cases = {
        "这天清晨，他返回维也纳。": "这天清晨返回维也纳。",
        "这封信大约有二三十页，是个陌生女人的笔迹。": "这封信大约有二三十页，是个陌生女人的笔迹",
        "我轻手轻脚地围着那堆越码越高的书堆。": (
            "轻手轻脚地围着那堆越码越高的书堆，当时象着了魔似的被你吸引住了。"
        ),
        "我当时象着了魔似的被你吸引住了。": "当时象着了魔似的被你吸引住了。",
    }
    for caption, expected in cases.items():
        assert normalize_lettering_to_source(caption, LIVE_SOURCE) == expected
        assert expected in LIVE_SOURCE


def test_a_diagonal_lettering_note_loses_the_layout_word_not_the_caption():
    plan = ComicPagePlanSet(
        unit_id="u",
        pages=[
            ComicPagePlan(
                page_id="p1",
                panels=[
                    {
                        "panel_id": "p1",
                        "caption": "这天清晨返回维也纳。",
                        "lettering_notes": "Caption top-left of the diagonal panel.",
                    }
                ],
            )
        ],
    )

    _sanitize_plan_lettering_notes(plan)

    spec = plan.pages[0].panels[0]
    assert "diagonal" not in spec.lettering_notes.lower()
    assert spec.lettering_notes.endswith("panel.")
    assert spec.caption == "这天清晨返回维也纳。"


def test_a_caption_starting_mid_phrase_is_expanded_to_the_source_clause():
    source = "那眼光温暖、柔和、深情，她看着他。这天清晨返回维也纳，在火车站买了一份报纸。"

    assert normalize_lettering_to_source("光温暖、柔和、深情，", source) == (
        "那眼光温暖、柔和、深情，她看着他。"
    )
    assert normalize_lettering_to_source("这天清晨返回维也纳", source) == "这天清晨返回维也纳"


def test_a_caption_does_not_stop_at_a_comma_before_the_clause_ends():
    source = (
        "可是从我接触到你那充满柔情蜜意的眼光之时起，我就完全属于你了。"
        "我穿着单薄的衣裳躺在冰冷的使人浑身作疼的硬地板上，我没拿毯子。"
    )

    first = normalize_lettering_to_source("可是从我接触到你那充满柔情蜜意的眼光之时起，", source)
    second = normalize_lettering_to_source(
        "我穿着单薄的衣裳躺在冰冷的使人浑身作疼的硬地板上，", source
    )

    assert first == "可是从我接触到你那充满柔情蜜意的眼光之时起，我就完全属于你了。"
    assert second == "我穿着单薄的衣裳躺在冰冷的使人浑身作疼的硬地板上，我没拿毯子。"
    assert not first.endswith("，")
    assert not second.endswith("，")


def test_plan_time_paraphrase_captions_are_replaced_or_dropped():
    source = (
        "这天清晨返回维也纳，在火车站买了一份报纸。"
        "这封信大约有二三十页，毋宁说是一份手稿。"
        "他停下来，问自己这话是写给谁的。"
    )
    plan = ComicPagePlanSet(
        unit_id="u",
        pages=[
            ComicPagePlan(
                page_id="p1",
                panels=[
                    {
                        "panel_id": "p1",
                        "caption": "这天清晨，他返回维也纳，在寓所里拆开托盘上的邮件。",
                    },
                    {
                        "panel_id": "p2",
                        "caption": "二三十页，是份手稿，不是信。",
                    },
                    {
                        "panel_id": "p3",
                        "caption": "他停下来：这话是写给他，还是写给某个想象里的人？",
                    },
                ],
            )
        ],
    )

    _normalize_plan_captions(plan, source)

    for spec in plan.pages[0].panels:
        assert spec.caption is None or spec.caption in source, spec.caption
