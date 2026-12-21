"""Life-row ownership and page-budget ask_user guards."""

from __future__ import annotations

from core.agent import grounding, tools
from core.agent.state import AgentState
from core.schemas import ComicPagePlan, ComicPagePlanSet, PagePanelSpec, ShotDecision

OREN = "Oren"
LINA = "Lina"


def test_fill_beat_life_rejects_another_characters_life_row():
    source = {
        1: "Lina, fifteen, waits by the window.",
        2: "Oren stands beside the desk.",
    }
    cast = grounding.Cast(
        panel_id="window",
        people=[
            grounding.Depiction(
                name=OREN,
                seen=2,
                life=[
                    grounding.LifeCitation(
                        at=2, timeline="present", period="depicted", age=36, stage="adult"
                    )
                ],
                blocking=[grounding.BlockingSpan(at=2, span="stands beside the desk")],
            ),
            grounding.Depiction(
                name=LINA,
                seen=1,
                life=[
                    grounding.LifeCitation(
                        at=1, timeline="present", period="depicted", age=15, stage="teen"
                    )
                ],
                blocking=[grounding.BlockingSpan(at=1, span="waits by the window")],
            ),
        ],
    )
    shot = ShotDecision(grounded=True, source_ids=[1, 2], timeline="present")
    grounding._fill_beat_life(
        cast,
        shot,
        {"source": source, "moment_ids": [1, 2]},
    )
    oren = next(person for person in cast.people if person.name == OREN)
    copied = [row for row in oren.life if row.at == 1]
    assert copied == []
    assert all(row.age != 36 or row.at == 2 for row in oren.life)


def _ask(state: AgentState, question: str) -> str:
    return tools._ask_user(state, tools.Decision(action="ask_user", question=question))


def test_explicit_page_budget_rejects_a_premature_scope_question(tmp_path):
    state = AgentState(out_dir=str(tmp_path), target_pages=2, status="running")
    result = _ask(
        state,
        "Should I adapt only the chapters already read, or read the remaining chapters "
        "and make a full-book comic?",
    )
    assert state.status == "running"
    assert state.pending_question == ""
    assert "ask_user refused" in result
    assert "plan" in result.casefold()
    assert "2" in result


def test_scope_question_still_pauses_when_no_page_budget_is_set(tmp_path):
    state = AgentState(out_dir=str(tmp_path), target_pages=0, status="running")
    question = (
        "Should I adapt only the chapters already read, or read the remaining chapters "
        "and make a full-book comic?"
    )
    result = _ask(state, question)
    assert state.status == "awaiting_user"
    assert state.pending_question == question
    assert "paused for the user" in result


def test_page_budget_still_allows_a_post_planning_blocker(tmp_path):
    state = AgentState(out_dir=str(tmp_path), target_pages=2, status="running")
    panel = PagePanelSpec(panel_id="desk", action="Oren waits at the desk.", characters=[OREN])
    state.pages = ComicPagePlanSet(
        unit_id="folio", pages=[ComicPagePlan(page_id="leaf", panels=[panel])]
    )
    question = "Redraws are exhausted for the blocked panel. How should I resolve it?"
    result = _ask(state, question)
    assert state.status == "awaiting_user"
    assert state.pending_question == question
    assert "paused for the user" in result


def test_director_prompt_says_a_set_page_budget_skips_the_scope_question():
    prompt = tools.DIRECTOR_PROMPT.casefold()
    assert "target_pages" in prompt or "page budget" in prompt
    assert "remaining chapters" in prompt or "full-book" in prompt or "whole book" in prompt
