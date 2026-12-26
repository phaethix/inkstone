"""Round 64 regressions: sport-suit rewrite, Ch1 flashback timeline, movers/white-space."""

from __future__ import annotations

from core.agent import tools
from core.agent.state import AgentState, BibleCharacter
from core.schemas import PagePanelSpec, PanelPerson, ShotBinding, ShotDecision


def _vienna_state() -> AgentState:
    return AgentState(
        out_dir="/tmp/r64",
        era="Vienna c.1900–1910",
        style_guide=(
            "Clean black ink line art with confident linework, soft cel shading, "
            "Manhua/webcomic layout: generous white space in quiet moments, "
            "dense crosshatch for emotional weight. No photorealism."
        ),
        bible={
            "作家": BibleCharacter(
                name="作家",
                gender="male",
                role="protagonist as seen by young girl",
                narrative_function="letter_reader",
                outfit_lock=(
                    "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
                ),
                stage_outfits={
                    "adult@present": (
                        "tailored brown tweed wool jacket over a collared shirt "
                        "and dark wool trousers"
                    )
                },
            ),
            "陌生女人": BibleCharacter(
                name="陌生女人",
                gender="female",
                role="letter-writer, deceased",
                narrative_function="letter_writer",
                outfit_lock="Dark long plain dress, possibly still mourning-black",
                stage_outfits={
                    "child@past": "Plain modest girl's dress of the era",
                    "adult@present": "Dark long plain dress, possibly still mourning-black",
                },
                stage_hair={
                    "child@past": "Short dark hair",
                    "adult@present": "Hair tied back or in a low bun (typical mourning-era style)",
                },
            ),
            "约翰": BibleCharacter(
                name="约翰",
                gender="male",
                role="the writer's elderly male servant",
                narrative_function="servant",
                outfit_lock="Neat black butler's tailcoat, white shirt, black trousers",
                stage_outfits={
                    "elder@present": "Neat black butler's tailcoat, white shirt, black trousers"
                },
            ),
        },
    )


def test_sport_suit_rewritten_for_pre_1935_era() -> None:
    action = "A tall young man in a sport suit enters the landing view, carrying his hat."
    rewritten = tools._rewrite_period_sport_coat(action, "Vienna c.1900–1910")
    assert "sport suit" not in rewritten.casefold()
    assert "early-1900s tailored light wool outing jacket" in rewritten

    variant = tools._rewrite_period_sport_coat(
        "wearing a light-colored sports suit and a stylish sport outfit",
        "Vienna c.1900–1910",
    )
    assert "sports suit" not in variant.casefold()
    assert "sport outfit" not in variant.casefold()


def test_prefer_shot_garment_keeps_resolved_period_outfit_over_sport_suit() -> None:
    state = _vienna_state()
    person = PanelPerson(
        timeline="past",
        stage="adult",
        gender="male",
        outfit=("tailored brown tweed wool jacket over a collared shirt and dark wool trousers"),
    )
    moment = "A tall young man in a sport suit enters the landing view from a low angle."
    resolved = tools._prefer_shot_garment(state, "作家", person, moment, sole=True)
    assert resolved == (
        "tailored brown tweed wool jacket over a collared shirt and dark wool trousers"
    )


def test_prefer_shot_garment_rewrites_sport_suit_when_outfit_empty() -> None:
    state = _vienna_state()
    person = PanelPerson(timeline="past", stage="adult", gender="male", outfit="")
    moment = "A tall young man in a sport suit enters the landing view."
    resolved = tools._prefer_shot_garment(state, "作家", person, moment, sole=True)
    assert "sport suit" not in resolved.casefold()
    assert "early-1900s tailored light wool outing jacket" in resolved


def test_ch1_flashback_books_and_stairs_staged_past_teen_without_age41() -> None:
    state = _vienna_state()

    # p02-2: books & Indian statue flashback with narrator wrongly tagged adult@present
    spec_books = PagePanelSpec(
        panel_id="p02-2",
        timeline="present",
        characters=["陌生女人@adult", "约翰@elder"],
        action=(
            "From behind the small girl, a stack of colorful books and an Indian statue "
            "is lifted up the landing by the servant; she stands on tiptoe, not touching."
        ),
        source_beat="这些书都码在门口，你的仆人把它们拿起来，用掸子仔细地把每本书上的灰尘都掸掉。",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="present",
            action=(
                "From behind the small girl, a stack of colorful books and an Indian statue "
                "is lifted up the landing by the servant; she stands on tiptoe, not touching."
            ),
            source_beat="这些书都码在门口，你的仆人把它们拿起来，用掸子仔细地把每本书上的灰尘都掸掉。",
            binding=ShotBinding(
                subjects=[
                    {"name": "陌生女人", "gender": "female", "age": 13},
                    {"name": "约翰", "gender": "male"},
                ]
            ),
            people={
                "陌生女人": PanelPerson(
                    timeline="present",
                    stage="adult",
                    gender="female",
                    hair="Hair tied back or in a low bun (typical mourning-era style)",
                    outfit="Dark long plain dress, possibly still mourning-black",
                ),
                "约翰": PanelPerson(
                    timeline="present",
                    stage="elder",
                    gender="male",
                    outfit="Neat black butler's tailcoat, white shirt, black trousers",
                ),
            },
        ),
    )
    assert tools._stage_youth_flashback_past(state, spec_books) is True
    assert spec_books.timeline == "past"
    assert spec_books.shot_decision.timeline == "past"
    narrator_p = spec_books.shot_decision.people["陌生女人"]
    assert narrator_p.timeline == "past"
    assert narrator_p.stage == "teen"
    assert narrator_p.age == 13
    assert "low bun" not in narrator_p.hair.casefold()
    assert narrator_p.outfit == "Plain modest girl's dress of the era"
    assert "陌生女人@teen" in spec_books.characters

    # p02-4: novelist bounding up stairs two steps at a time must not keep present age=41
    spec_stairs = PagePanelSpec(
        panel_id="p02-4",
        timeline="present",
        characters=["作家@adult", "陌生女人@adult"],
        action=(
            "A tall young man in a sport suit enters the landing view from a low angle, "
            "taking two steps at a time; the small girl watches from the lower edge."
        ),
        source_beat="你穿着一身迷人的运动服，上楼的时候总是两级一步，步伐轻捷，活泼灵敏。",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="present",
            action=(
                "A tall young man in a sport suit enters the landing view from a low angle, "
                "taking two steps at a time; the small girl watches from the lower edge."
            ),
            source_beat="你穿着一身迷人的运动服，上楼的时候总是两级一步，步伐轻捷，活泼灵敏。",
            people={
                "作家": PanelPerson(
                    timeline="present",
                    stage="adult",
                    age=41,
                    gender="male",
                    outfit=(
                        "tailored brown tweed wool jacket over a collared shirt "
                        "and dark wool trousers"
                    ),
                ),
                "陌生女人": PanelPerson(
                    timeline="present",
                    stage="adult",
                    gender="female",
                    outfit="Dark long plain dress, possibly still mourning-black",
                ),
            },
        ),
    )
    assert tools._stage_youth_flashback_past(state, spec_stairs) is True
    assert spec_stairs.timeline == "past"
    assert spec_stairs.shot_decision.timeline == "past"
    writer_p = spec_stairs.shot_decision.people["作家"]
    assert writer_p.timeline == "past"
    assert writer_p.age is None
    assert spec_stairs.shot_decision.people["陌生女人"].stage == "teen"
    assert "陌生女人@teen" in spec_stairs.characters


def test_bereaved_mother_beat_not_rewritten_to_past() -> None:
    state = _vienna_state()
    spec = PagePanelSpec(
        panel_id="p01-1",
        timeline="present",
        characters=["陌生女人@adult"],
        action=(
            "The mother sits at the table writing a letter by candlelight "
            "beside her dead child's bed."
        ),
        source_beat="我的儿子昨天死了。",
        shot_decision=ShotDecision(
            grounded=True,
            complete=True,
            timeline="present",
            action="The mother sits at the table writing a letter by candlelight.",
            source_beat="我的儿子昨天死了。",
            people={
                "陌生女人": PanelPerson(
                    timeline="present",
                    stage="adult",
                    gender="female",
                    outfit="Dark long plain dress, possibly still mourning-black",
                )
            },
        ),
    )
    assert tools._stage_youth_flashback_past(state, spec) is False
    assert spec.timeline == "present"
    assert spec.shot_decision.people["陌生女人"].stage == "adult"


def test_sanitize_style_guide_strips_generous_white_space_layout() -> None:
    guide = (
        "Clean black ink line art with confident linework, soft cel shading, "
        "Manhua/webcomic layout: generous white space in quiet moments, "
        "dense crosshatch for emotional weight. No photorealism."
    )
    cleaned = tools._sanitize_style_guide(guide)
    assert "white space" not in cleaned.casefold()
    assert "webcomic layout" not in cleaned.casefold()
    assert "Clean black ink line art" in cleaned
    assert "dense crosshatch for emotional weight" in cleaned


def test_people_constraint_preserves_movers_when_small_figure_staged() -> None:
    action = (
        "A quiet suburban apartment building seen from across the street; "
        "a moving cart stands at the entrance, a small figure in a dark dress (person A) "
        "peers out from an opposite doorway while an elderly gray-haired servant in a tailcoat "
        "supervises movers on the landing."
    )
    shot = ShotDecision(
        grounded=True,
        complete=True,
        action=action,
        setting="suburban apartment building entrance; across the street; landing",
        people={
            "陌生女人": PanelPerson(timeline="past", stage="teen", gender="female"),
            "约翰": PanelPerson(timeline="past", stage="elder", gender="male"),
        },
    )
    constraint = tools._people_constraint(
        shot, {"陌生女人": "person A", "约翰": "person B"}, action
    )
    assert "unnamed supporting figures described in the action may appear:" in constraint
    assert "movers" in constraint
