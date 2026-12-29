"""Round 98 regression tests for agent grounding, cast pruning, and prompt hygiene."""

from __future__ import annotations

import asyncio

from core.agent import tools as T
from core.agent.state import AgentState, BibleCharacter
from core.schemas import ComicPagePlanSet, PagePanelSpec, PanelPerson, ShotDecision


def _base_state() -> AgentState:
    return AgentState(
        source_path="book.txt",
        out_dir="out",
        era="Vienna, c. 1900–1910",
        bible={
            "R.": BibleCharacter(
                name="R.",
                identity_line="identity: R. (male, adult)",
                role="famous novelist / letter reader",
                gender="male",
                narrative_function="letter_reader",
                outfit_lock="tailored dark wool suit",
            ),
            "陌生女人": BibleCharacter(
                name="陌生女人",
                identity_line="identity: 陌生女人 (female)",
                role="letter-writer, grieving mother / unnamed lover of R.",
                gender="female",
                narrative_function="letter_writer",
                outfit_lock="dark mourning dress",
                stage_outfits={
                    "adult@present": "dark mourning dress",
                    "teen@past": "School uniform: simple dark school dress with a patched smock",
                },
            ),
            "会计员寡妇": BibleCharacter(
                name="会计员寡妇",
                identity_line="identity: 会计员寡妇 (female, parent)",
                role="mother of the narrator, accountant's widow",
                gender="female",
                narrative_function="parent",
                outfit_lock="mourning clothes",
            ),
        },
    )


def test_short_ascii_name_does_not_strip_sole_cast_action_clause():
    """'R.' must not substring-match words ending in 'r.' such as 'midair.' or 'chair.'."""
    state = _base_state()
    action = (
        "A narrow child's bed stands still at the center of the frame, candle flames burning "
        "at each of its four corners; on a hard wooden chair beside the bed, person A sits "
        "with head bowed holding a pen, fingers suspended in midair."
    )
    spec = PagePanelSpec(
        panel_id="p02_01",
        shot="wide",
        action=action,
        characters=["陌生女人@adult"],
        shot_decision=ShotDecision(
            complete=True,
            grounded=True,
            action=action,
            setting="beside a narrow child's bed with four candles and a hard wooden chair",
            timeline="present",
            people={
                "陌生女人": PanelPerson(
                    label="陌生女人",
                    gender="female",
                    timeline="present",
                    stage="adult",
                    outfit="dark mourning dress",
                )
            },
        ),
    )
    cleaned = T._strip_uncast_from_action(state, spec, action)
    assert "wooden chair" in cleaned
    assert "holding a pen" in cleaned
    assert "midair" in cleaned


def test_parent_role_name_excludes_multistage_letter_writer():
    """A letter-writer whose role mentions 'grieving mother' is not an adult-only parent."""
    state = _base_state()
    assert T._parent_role_name(state, "会计员寡妇") is True
    assert T._parent_role_name(state, "陌生女人") is False

    spec = PagePanelSpec(
        panel_id="p1a",
        shot="wide",
        action="A thin thirteen-year-old girl in a school uniform sits on the corridor floor.",
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=ShotDecision(
            complete=True,
            grounded=True,
            action="A thin thirteen-year-old girl in a school uniform sits on the corridor floor.",
            setting="narrow corridor",
            timeline="past",
            people={
                "陌生女人": PanelPerson(
                    label="陌生女人",
                    gender="female",
                    timeline="past",
                    stage="teen",
                    age=13,
                    outfit="School uniform: simple dark school dress with a patched smock",
                )
            },
        ),
    )
    assert T._restore_parent_adult_stage(state, spec) is False
    assert spec.shot_decision.people["陌生女人"].stage == "teen"
    anchored = T._with_bible_anchors(
        state,
        "陌生女人",
        spec.shot_decision.people["陌生女人"],
        moment=spec.action,
        sole=True,
    )
    assert anchored.stage == "teen"
    assert "school" in anchored.outfit.casefold()


def test_prune_unmentioned_parent_on_solo_and_absent_mother_panels():
    """An unmentioned planned parent is pruned when the action stages only the girl alone."""
    state = _base_state()
    spec = PagePanelSpec(
        panel_id="p2d",
        shot="high_angle",
        action="The girl lies alone on the hard cold floor of the corridor, hugging her knees.",
        source_beat="我妈刚躺下睡着，我就轻手轻脚地溜到门道里，趴在地上。",
        characters=["会计员寡妇@adult", "陌生女人@teen"],
        timeline="past",
        shot_decision=ShotDecision(
            complete=True,
            grounded=True,
            action="The girl lies alone on the hard cold floor of the corridor, hugging her knees.",
            source_beat="我妈刚躺下睡着，我就轻手轻脚地溜到门道里，趴在地上。",
            setting="corridor",
            timeline="past",
            people={
                "会计员寡妇": PanelPerson(
                    label="会计员寡妇",
                    gender="female",
                    timeline="past",
                    stage="adult",
                    outfit="mourning clothes",
                ),
                "陌生女人": PanelPerson(
                    label="陌生女人",
                    gender="female",
                    timeline="past",
                    stage="teen",
                    outfit="school uniform",
                ),
            },
            binding={
                "narrator": "陌生女人",
                "subjects": [
                    {"name": "会计员寡妇", "reference": "other"},
                    {"name": "陌生女人", "reference": "narrator", "stage": "teen"},
                ],
            },
        ),
    )
    state.pages = ComicPagePlanSet(pages=[{"page_id": "p2", "panels": [spec]}])
    assert T._prune_context_cast_pollution(state, spec) is True
    assert list(spec.shot_decision.people) == ["陌生女人"]
    assert spec.characters == ["陌生女人@teen"]


def test_restore_dangling_possessive_truncated_action():
    """A dangling possessive fragment like "'s doorbell; ..." restores the full planned action."""
    state = _base_state()
    planned = (
        "In the icy corridor, the girl stretches out trembling, numb fingers and "
        "presses the doorbell; then the corridor falls silent."
    )
    spec = PagePanelSpec(
        panel_id="p2c",
        shot="medium",
        action=planned,
        characters=["陌生女人@teen"],
        shot_decision=ShotDecision(
            complete=True,
            grounded=True,
            action="'s doorbell; then the corridor falls silent.",
            setting="corridor",
            timeline="past",
            people={
                "陌生女人": PanelPerson(
                    label="陌生女人",
                    gender="female",
                    timeline="past",
                    stage="teen",
                    outfit="school uniform",
                )
            },
        ),
    )
    assert T._restore_truncated_subject_clause(state, spec) is True
    assert spec.shot_decision.action == planned


def test_one_scene_action_strips_chinese_and_english_memory_inset_wrappers():
    """Both Chinese and English inset/memory-frame wrappers are stripped to one continuous scene."""
    zh = "画面右下角插入一帧记忆：13岁女孩站在门口，越过书堆望向楼下楼梯；R. 拿着帽子上楼。"
    cleaned_zh = T._one_scene_action(zh)
    assert "插入一帧" not in cleaned_zh
    assert "13岁女孩站在门口" in cleaned_zh

    en = (
        "A memory frame inserts at the bottom-right corner: "
        "a 13-year-old girl stands in a doorway; "
        "person B holds a cap and races up the stairs."
    )
    cleaned_en = T._one_scene_action(en)
    assert "memory frame inserts" not in cleaned_en.casefold()
    assert "13-year-old girl stands in a doorway" in cleaned_en


def test_translate_cjk_for_prompt_preserves_person_tag_identity():
    """If the chat model renumbers person B -> person A during translation, restore person B."""
    state = _base_state()
    spec = PagePanelSpec(
        panel_id="p02_04",
        shot="over_shoulder",
        action="画面右下角插入一帧记忆：13岁女孩站在门口；R. 拿着帽子轻快上楼。",
        characters=["会计员寡妇@adult", "R.@adult"],
        timeline="past",
        shot_decision=ShotDecision(
            complete=True,
            grounded=True,
            action="画面右下角插入一帧记忆：13岁女孩站在门口；R. 拿着帽子轻快上楼。",
            setting="门口与书堆附近",
            timeline="past",
            people={
                "会计员寡妇": PanelPerson(
                    label="会计员寡妇",
                    gender="female",
                    timeline="past",
                    stage="adult",
                    outfit="mourning clothes",
                ),
                "R.": PanelPerson(
                    label="R.",
                    gender="male",
                    timeline="past",
                    stage="adult",
                    outfit="light sporting jacket",
                ),
            },
        ),
    )

    class _FakeChat:
        async def chat_function_call(self, messages, tools, tool_choice):
            return {
                "action": (
                    "A memory frame inserts at the bottom-right corner: a 13-year-old girl "
                    "stands in the doorway; person A holds a cap and climbs the stairs lightly."
                ),
                "setting": "Near the doorway and book pile",
            }

    out = asyncio.run(T._translate_cjk_for_prompt(_FakeChat(), spec, state=state))
    assert "person B" in out.shot_decision.action
    assert "person A" not in out.shot_decision.action
    assert "memory frame inserts" not in out.shot_decision.action.casefold()


def test_close_shot_with_wide_room_furniture_and_standing_pose_promotes_to_medium():
    """Full-body rising pose in an emptied room with boxes and two beds promotes close->medium."""
    state = _base_state()
    spec = PagePanelSpec(
        panel_id="p2b",
        shot="close",
        action=(
            "On the last night, the apartment is emptied except for packed boxes and two thin "
            "camp beds; the girl stands up from the bed, still wearing her school uniform."
        ),
        characters=["陌生女人@teen"],
        timeline="past",
        shot_decision=ShotDecision(
            complete=True,
            grounded=True,
            action=(
                "On the last night, the apartment is emptied except for packed boxes and two thin "
                "camp beds; the girl stands up from the bed, still wearing her school uniform."
            ),
            setting="emptied apartment with packed boxes and two thin camp beds",
            timeline="past",
            people={
                "陌生女人": PanelPerson(
                    label="陌生女人",
                    gender="female",
                    timeline="past",
                    stage="teen",
                    outfit="school uniform",
                )
            },
        ),
    )
    T._sync_shot_framing(state, spec)
    assert spec.shot == "medium"
