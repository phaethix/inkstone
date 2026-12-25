"""Round 51 scenery, depicted-cast, hair, letter, budget, and hygiene fixes.

Round 50 live 2-chapter E2E on ``examples/letter-from-an-unknown-woman.txt``
paused Chapter 1 on ``chat_budget`` and Chapter 2 on ``awaiting_user``. The
blocked panels came from scenery-only clearing that ignored a depicted girl,
action/cast mismatches, a cross-character hair leak, letter close-ups that
drew cursive, 429 calls that still spent ``chat_budget``, and leftover prompt
/ bible / summary hygiene bugs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from core.agent import grounding, tools
from core.agent.budget import CountingChat
from core.agent.loop import run_comic_agent
from core.agent.state import AgentState, BibleCharacter, PanelArt
from core.agent.trace import summarize
from core.api.chat_provider import ChatProvider
from core.schemas import (
    ActionSubject,
    CharacterAsset,
    ComicPagePlan,
    ComicPagePlanSet,
    PagePanelSpec,
    PanelPerson,
    ShotBinding,
    ShotDecision,
)

NARRATOR = "陌生女人"
NOVELIST = "著名小说家"
SERVANT = "老约翰"
GIRL = "我"
MOTHER = "我的母亲"
ERA = "Vienna c. 1913–1915 (Austro-Hungarian early-20th-century period)"
STYLE = (
    "Manhua/comic art style: clean black ink line art, soft cel shading, "
    "flat muted colors, cinematic panel composition."
)
BOOK = Path("examples/letter-from-an-unknown-woman.txt").read_text(encoding="utf-8")
EMPTY_ROOM_ACTION = (
    "The empty room: two cots, packed boxes, bare walls; "
    "the girl sits on the floor hugging her knees, tiny in the vast space"
)
GENUINE_SCENERY = "building exterior shot, empty frame with no people"
GRIP_ACTION = "mother stands in the doorway and grips the girl's hand"
MOTHER_FACE_ACTION = "close-up of the mother's face, soft but resolute"
WATCH_ACTION = "a teenage woman watching him from the hallway"
LETTER_CLOSEUP = "extreme close-up of the handwritten manuscript letter page filling the frame"
TRUNCATED_OUTFIT = (
    "plain somber child's dress of the era; the mother always wore mourning black; "
    "implying the household's plain; dark clothing; the daughter herself described as"
)
STALE_SUMMARY = (
    "1/1 chapter(s) read, 0 cast, 0 bible row(s), 0/0 panel(s) drawn, "
    "0 reviewed, 0 redraw(s), 0 page(s) lettered, 0/0 lettering span(s) "
    "source-faithful, stopped: rate_limit"
)
NO_PEOPLE_CUES = (
    "no people in the image",
    "scenery only",
    "keep the entire frame free of people",
)


def _fingerprint(state: AgentState, panel: PagePanelSpec) -> None:
    assert panel.shot_decision is not None
    panel.shot_decision.inputs = grounding.fingerprint(state, panel, panel.shot_decision)


def _grounded_panel(
    state: AgentState,
    *,
    panel_id: str,
    action: str,
    characters: list[str],
    people: dict[str, PanelPerson],
    timeline: str = "past",
    setting: str = "",
    source: str = "",
    shot: str = "medium",
    role: str = "action",
    shot_action: str | None = None,
) -> PagePanelSpec:
    panel = PagePanelSpec(
        panel_id=panel_id,
        action=action,
        shot=shot,
        role=role,
        timeline=timeline,
        setting_ref=setting,
        source_beat=source or action,
        characters=characters,
    )
    decision = ShotDecision(
        grounded=True,
        complete=True,
        timeline=timeline,
        action=shot_action if shot_action is not None else action,
        setting=setting,
        source_beat=panel.source_beat,
        people=people,
        source_ids=[1],
        binding=ShotBinding(subjects=[ActionSubject(name=name) for name in people]),
    )
    panel.shot_decision = decision
    panel.resolved_cast = {key: value.model_copy(deep=True) for key, value in people.items()}
    _fingerprint(state, panel)
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[ComicPagePlan(page_id="p1", timeline=timeline, panels=[panel])],
    )
    return panel


def _prompt(state: AgentState, panel: PagePanelSpec) -> str:
    _fingerprint(state, panel)
    return tools.panel_prompt(state, panel)


def _chapter1_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=BOOK,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        characters=[
            CharacterAsset(name=NARRATOR, role="narrator girl", aliases=["女孩"]),
            CharacterAsset(
                name=NOVELIST,
                role="famous novelist / letter reader",
                aliases=["作家", "writer"],
            ),
            CharacterAsset(name=SERVANT, role="the old servant", aliases=["约翰"]),
        ],
        bible={
            NARRATOR: BibleCharacter(
                name=NARRATOR,
                gender="female",
                role="narrator girl",
                narrative_function="letter_writer",
                face_lock="a 13-year-old girl",
                hair_lock="",
                outfit_lock="a dark period school dress",
                stage_hair={},
                aliases=["女孩"],
            ),
            NOVELIST: BibleCharacter(
                name=NOVELIST,
                gender="male",
                role="famous novelist",
                narrative_function="letter_reader",
                face_lock="a handsome adult man",
                hair_lock="short dark hair",
                outfit_lock="a tailored dark wool suit",
                aliases=["作家", "writer"],
            ),
            SERVANT: BibleCharacter(
                name=SERVANT,
                gender="male",
                role="the old servant",
                narrative_function="servant",
                face_lock="a small old servant, weathered lined face",
                hair_lock="gray-white hair",
                outfit_lock="a dark servant's coat",
                stage_hair={"elder@past": "gray-white hair", "elder@present": "gray-white hair"},
                aliases=["约翰"],
            ),
        },
    )


def _chapter2_state(tmp_path) -> AgentState:
    return AgentState(
        out_dir=str(tmp_path),
        source_text=BOOK,
        era=ERA,
        style_guide=STYLE,
        require_grounding=True,
        chat_budget=40,
        image_budget=8,
        characters=[
            CharacterAsset(name=GIRL, role="narrator girl", aliases=["女孩"]),
            CharacterAsset(name=MOTHER, role="the mother", aliases=["母亲"]),
        ],
        bible={
            GIRL: BibleCharacter(
                name=GIRL,
                gender="female",
                role="narrator girl",
                narrative_function="letter_writer",
                face_lock="a 13-year-old girl",
                hair_lock="dark hair",
                outfit_lock="a plain period dress",
                aliases=["女孩"],
            ),
            MOTHER: BibleCharacter(
                name=MOTHER,
                gender="female",
                role="the mother",
                narrative_function="parent",
                face_lock="a tired adult woman",
                hair_lock="dark hair",
                outfit_lock="a dark mourning dress",
                aliases=["母亲"],
            ),
        },
    )


def _assert_no_scenery_only(prompt: str) -> None:
    lowered = prompt.casefold()
    for cue in NO_PEOPLE_CUES:
        assert cue not in lowered, prompt


def test_empty_room_with_seated_girl_keeps_depicted_cast(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2_c",
        action=EMPTY_ROOM_ACTION,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        setting="the empty apartment room",
        source="她坐在地板上，抱着膝盖",
        shot="extreme_wide",
        role="establishing",
    )
    shot = tools.ensure_shot(state, panel)
    assert GIRL in shot.people
    assert GIRL in (panel.resolved_cast or {})
    assert any(item.split("@", 1)[0] == GIRL for item in panel.characters)
    prompt = _prompt(state, panel)
    _assert_no_scenery_only(prompt)
    lowered = prompt.casefold()
    assert "sits on the floor hugging her knees" in lowered
    assert GIRL in prompt or "person a" in lowered


def test_genuine_scenery_shot_drops_distant_figure_and_person_action(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2_b",
        action=GENUINE_SCENERY,
        characters=[],
        people={
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        setting="the apartment building exterior",
        source="我站在门口，惊奇地望着一切",
        shot="extreme_wide",
        role="establishing",
    )
    panel.characters = [f"{NARRATOR}@teen"]
    _fingerprint(state, panel)
    shot = tools.ensure_shot(state, panel)
    assert shot.people == {}
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    assert "no people" in lowered or "scenery only" in lowered
    assert "distant small figure" not in lowered
    assert "the girl sits" not in lowered
    assert NARRATOR not in prompt


def test_mother_gripping_girl_hand_keeps_both_depicted_people(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2_a",
        action=GRIP_ACTION,
        characters=[f"{MOTHER}@adult"],
        people={
            MOTHER: PanelPerson(
                timeline="past",
                label=MOTHER,
                gender="female",
                stage="adult",
            )
        },
        setting="the apartment doorway",
        source="母亲抓住了女孩的手",
        shot="medium",
    )
    shot = tools.ensure_shot(state, panel)
    assert MOTHER in shot.people
    assert GIRL in shot.people
    assert set(shot.people) == set(panel.resolved_cast or {})
    prompt = _prompt(state, panel).casefold()
    assert "the only people in the image are: person a." not in prompt
    assert "person a, person b" in prompt
    assert "grips" in prompt or "hand" in prompt


def test_mother_face_closeup_depicts_mother_with_tight_framing(tmp_path):
    state = _chapter2_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch2_p2_b",
        action=MOTHER_FACE_ACTION,
        characters=[f"{GIRL}@teen"],
        people={
            GIRL: PanelPerson(
                timeline="past",
                label=GIRL,
                gender="female",
                stage="teen",
                age=13,
            )
        },
        setting="the apartment",
        source="我的脸刷的一下发白了",
        shot="close",
        role="reaction",
    )
    shot = tools.ensure_shot(state, panel)
    assert MOTHER in shot.people
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    assert "the only people in the image are: person a." not in lowered or MOTHER in shot.people
    assert "head-and-shoulders" in lowered or "head and shoulders" in lowered
    assert "no full-body" in lowered or "no full body" in lowered
    stripped = lowered.replace("no full-body view", "").replace("no full-body", "")
    assert "full-body view" not in stripped


def test_closeup_watching_woman_is_depicted_and_not_full_body(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2d",
        action=WATCH_ACTION,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="past",
                label=NOVELIST,
                gender="male",
                stage="adult",
            )
        },
        timeline="past",
        setting="the hallway",
        source="一个少女在走廊里望着他",
        shot="close",
        role="reaction",
    )
    shot = tools.ensure_shot(state, panel)
    assert NOVELIST in shot.people
    assert NARRATOR in shot.people
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    assert "the only people in the image are: person a." not in lowered
    assert "person a, person b" in lowered
    assert "head-and-shoulders" in lowered or "head and shoulders" in lowered
    assert "no full-body" in lowered or "no full body" in lowered


def test_servant_gray_white_hair_does_not_leak_onto_girl(tmp_path):
    state = _chapter1_state(tmp_path)
    beat = "这个小个子的男仆，神态严肃，头发灰白"
    panel = _grounded_panel(
        state,
        panel_id="ch1_p2c",
        action="the old servant and the 13-year-old girl stand in the hallway",
        characters=[f"{SERVANT}@elder", f"{NARRATOR}@teen"],
        people={
            SERVANT: PanelPerson(
                timeline="past",
                label=SERVANT,
                gender="male",
                stage="elder",
                hair="gray-white hair",
            ),
            NARRATOR: PanelPerson(
                timeline="past",
                label=NARRATOR,
                gender="female",
                stage="teen",
                age=13,
                hair="",
            ),
        },
        setting="the hallway",
        source=beat,
        shot="medium",
    )
    girl = panel.shot_decision.people[NARRATOR]
    subject = tools._subject(state, NARRATOR, panel.characters)
    stated = tools._source_stated_feature(state, panel, girl, BOOK, NARRATOR, subject, "hair")
    assert "灰白" not in (stated or "")
    assert "gray-white" not in (stated or "").casefold()
    resolved = tools._resolve_person(state, panel, NARRATOR, subject, "teen", 13, {}, [])
    assert "灰白" not in (resolved.hair or "")
    assert "gray-white" not in (resolved.hair or "").casefold()
    shot = tools.ensure_shot(state, panel)
    girl_hair = (shot.people[NARRATOR].hair or "").casefold()
    servant_hair = (shot.people[SERVANT].hair or "").casefold()
    assert "gray-white" not in girl_hair
    assert "灰白" not in (shot.people[NARRATOR].hair or "")
    prompt = _prompt(state, panel)
    identities = [chunk for chunk in prompt.split("identity:") if chunk.strip()]
    girl_chunks = [
        chunk.casefold()
        for chunk in identities
        if "13" in chunk or "girl" in chunk.casefold() or "teen" in chunk.casefold()
    ]
    assert girl_chunks
    for chunk in girl_chunks:
        assert "gray-white hair" not in chunk
        assert "头发灰白" not in chunk
    assert "gray-white" in servant_hair or "gray-white hair" in prompt.casefold()


def test_letter_manuscript_closeup_forbids_cursive_and_handwriting(tmp_path):
    state = _chapter1_state(tmp_path)
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1d",
        action=LETTER_CLOSEUP,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
                focus="信纸",
            )
        },
        timeline="present",
        setting="a writing desk",
        source='他开始往下念："你，从来也没有认识过我的你啊！"',
        shot="extreme_close",
        role="detail",
    )
    shot = tools.ensure_shot(state, panel)
    prompt = _prompt(state, panel)
    lowered = prompt.casefold()
    blob = f"{panel.action} {shot.action} {prompt}".casefold()
    assert tools._blank_paper_mode(panel) is True
    assert "blank" in lowered and "paper" in lowered
    assert "zero handwriting" in lowered or "no handwriting" in lowered
    assert "zero ink lines" in lowered or "cursive" in lowered
    assert "never blank paper" not in lowered
    assert "visible dark ink cursive" not in lowered
    assert "abstract illegible dark ink lines suggesting handwriting" not in lowered
    assert "unreadable handwritten ink lines" not in blob
    assert "handwritten manuscript" not in lowered or "zero handwriting" in lowered


def test_rate_limit_chat_failure_does_not_consume_chat_budget(tmp_path):
    class RateLimited(ChatProvider):
        async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
            raise RuntimeError("[AgnesChat] max retries (3) exceeded, last status 429")

        async def chat_tool_call(self, messages, tools, **kwargs):
            raise RuntimeError("[AgnesChat] max retries (3) exceeded, last status 429")

    class OkChat(ChatProvider):
        async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
            return {"ok": True}

        async def chat_tool_call(self, messages, tools, **kwargs):
            return type("Call", (), {"name": "ask_user", "arguments": {}})()

    state = AgentState(out_dir=str(tmp_path), chat_budget=10, chat_calls=0)
    limited = CountingChat(RateLimited(), state)
    try:
        asyncio.run(limited.chat_tool_call([], []))
    except RuntimeError:
        pass
    else:
        raise AssertionError("rate-limited chat_tool_call should raise")
    assert state.chat_calls == 0
    try:
        asyncio.run(limited.chat_function_call([], [], {"function": {"name": "review_panel"}}))
    except RuntimeError:
        pass
    else:
        raise AssertionError("rate-limited chat_function_call should raise")
    assert state.chat_calls == 0
    ok = CountingChat(OkChat(), state)
    asyncio.run(ok.chat_tool_call([], []))
    assert state.chat_calls == 1


def test_redraw_join_drops_empty_and_double_semicolons(tmp_path):
    state = _chapter1_state(tmp_path)
    action = "Then light a cigar, only then reach out to pick up that letter set aside"
    panel = _grounded_panel(
        state,
        panel_id="ch1_p1b",
        action=action,
        characters=[f"{NOVELIST}@adult"],
        people={
            NOVELIST: PanelPerson(
                timeline="present",
                label=NOVELIST,
                gender="male",
                stage="adult",
            )
        },
        timeline="present",
        setting="the study;",
        source="然后点上一支雪茄，这才伸手去把那封搁在一边的信拿过来。",
        shot="medium",
    )
    tools.ensure_shot(state, panel)
    prompt = _prompt(state, panel)
    state.panels.append(
        PanelArt(
            panel_id="ch1_p1b",
            page_id="p1",
            prompt=prompt,
            consistent=False,
            redraw_requested=True,
            redraws=1,
            issues=["cigar missing"],
            review_checks={
                "action_consistent": False,
                "observation_mismatch": True,
            },
        )
    )
    redraw = _prompt(state, panel)
    correction = tools._redraw_correction(
        state.panels[0],
        action,
        "the study;",
        ["person A"],
        False,
    )
    for blob in (prompt, redraw, correction):
        assert "; ;" not in blob
        assert ";;" not in blob
        assert not blob.rstrip().endswith(";")


def test_truncated_stage_outfit_drops_dangling_clause(tmp_path):
    state = _chapter1_state(tmp_path)
    row = state.bible[NARRATOR]
    row.stage_outfits = {"teen@past": TRUNCATED_OUTFIT}
    row.outfit_lock = TRUNCATED_OUTFIT
    tools._sanitize_bible_looks(state)
    cleaned = (row.stage_outfits.get("teen@past") or row.outfit_lock or "").casefold()
    assert "described as" not in cleaned
    assert not cleaned.endswith("as")
    assert "child's dress" in cleaned or "dress" in cleaned
    lock = (row.outfit_lock or "").casefold()
    assert "described as" not in lock


def test_awaiting_user_refreshes_stale_summary(tmp_path):
    state = _chapter2_state(tmp_path)
    state.summary = STALE_SUMMARY
    state.stop_reason = ""
    state.status = "running"
    state.pages = ComicPagePlanSet(
        unit_id="letter",
        pages=[
            ComicPagePlan(
                page_id="p2",
                timeline="past",
                panels=[
                    PagePanelSpec(
                        panel_id="ch2_p2_c",
                        action=EMPTY_ROOM_ACTION,
                        characters=[f"{GIRL}@teen"],
                    )
                ],
            )
        ],
    )
    result = tools._ask_user(
        state,
        tools.Decision(action="ask_user", question="Keep the current Chapter 2 pages?"),
    )
    if state.status != "awaiting_user":

        class Scripted(ChatProvider):
            reports_tool_name = True

            async def chat_tool_call(self, messages, tools, **kwargs):
                return type(
                    "Call",
                    (),
                    {
                        "name": "ask_user",
                        "arguments": {"question": "Keep the current Chapter 2 pages?"},
                    },
                )()

            async def chat_function_call(self, messages, tools, tool_choice, **kwargs):
                raise AssertionError(tool_choice)

        state.status = "running"
        asyncio.run(run_comic_agent(state, Scripted(), Scripted(), max_turns=1))
    assert state.status == "awaiting_user", result
    assert state.summary == summarize(state)
    assert "stopped: rate_limit" not in state.summary
    assert "0 cast" not in state.summary
    assert "2 cast" in state.summary
