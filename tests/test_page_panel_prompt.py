"""tests/test_page_panel_prompt.py — per-panel prompt for panel_compose."""

from pathlib import Path

from core.comic.page_prompt import render_page_panel_prompt
from core.schemas import CharacterAsset, ComicPagePlan, PagePanelSpec, Setting
from tests.prompt_redlines import assert_positive_image_prompt


def _plan(action, characters, setting_ref="亭子"):
    panel = PagePanelSpec(
        panel_id="1", action=action, characters=list(characters), setting_ref=setting_ref
    )
    return ComicPagePlan(
        page_id="p1",
        panels=[panel],
        setting_refs=[setting_ref],
        reference_characters=list(characters),
    )


def _assets():
    return {"沈知意": CharacterAsset(name="沈知意", l1_prompt="a shy young woman")}


def _settings():
    return {
        "亭子": Setting(
            name="亭子",
            scene_prompt=(
                "lakeside pavilion at dusk, one young man fishing, "
                "two distant figures on the railing"
            ),
        )
    }


def test_panel_prompt_asserts_cast_and_scrubs_extra_people():
    plan = _plan("沈知意 pours tea; two distant figures on the railing", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=_assets(),
        settings_by_name=_settings(),
        style_guide="manhua",
    )
    assert "Exactly 1 character in this panel: person 1" in prompt
    assert "two distant figures" not in prompt
    assert "one young man fishing" not in prompt
    assert "lakeside pavilion" in prompt
    assert "pours tea" in prompt
    assert "clean continuous artwork" in prompt or "edge-to-edge artwork" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_drops_source_quotes():
    """The evidence quotes in an L1 string must not reach an image prompt.

    Qwen's text encoder reads Chinese: ``source: “倚着栏杆”`` taught the model
    to letter those exact glyphs onto the art (page_c0000_p0002 drew a caption
    bar reading 倚着栏杆 verbatim).
    """
    assets = {
        "沈知意": CharacterAsset(
            name="沈知意",
            l1_prompt=(
                "young Chinese woman, thin knit scarf; source: “沈知意把围巾拢了拢”; “倚着栏杆”"
            ),
        )
    }
    plan = _plan("沈知意 waits at the rail", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="manhua",
    )
    assert "沈知意把围巾拢了拢" not in prompt
    assert "倚着栏杆" not in prompt
    assert "thin knit scarf" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_scrubs_chrome_clauses_from_action():
    """An action that names dialogue/bubble chrome must not carry it into a
    per-panel prompt: ``the line of dialogue hangs in the air`` drew a speech
    bubble full of pseudo-script (page_c0001_p0001)."""
    plan = _plan(
        "沈知意 listens; the line of dialogue hangs in the air between them",
        ["沈知意"],
    )
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=_assets(),
        settings_by_name={},
        style_guide="manhua",
    )
    assert "hangs in the air" not in prompt
    assert "listens" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_count_line_claims_the_whole_frame():
    """The cast line must claim the entire image, not just the panel: wide
    establishing shots sprouted an extra bystander (page_c0000_p0000 drew a
    third man in green although the plan named one character)."""
    plan = _plan("沈知意 waits at the rail", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=_assets(),
        settings_by_name={},
        style_guide="manhua",
    )
    assert "the ONLY people in the image" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_count_line_bans_duplicate_copies():
    """A wide shot drew the same young man twice (two boys in green on
    page_c0000_p0002): the cast line must forbid rendering one character
    more than once, or the model splits a named character into copies."""
    plan = _plan("沈知意 waits at the rail", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=_assets(),
        settings_by_name={},
        style_guide="manhua",
    )
    assert "only once" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_scrubs_line_metaphors_from_action():
    """``the line lands`` / ``she delivers the line`` use *line* for dialogue:
    page_c0001_p0001 p2-s4/p2-s5 drew a speech bubble of pseudo-script from
    those phrasings, so every dialogue-metaphor clause must be scrubbed."""
    plan = _plan("沈知意 looks up; she delivers the line as a quiet observation", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=_assets(),
        settings_by_name={},
        style_guide="manhua",
    )
    assert "delivers the line" not in prompt
    assert "the line lands" not in prompt or "delivers" not in prompt
    assert "looks up" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_scrubs_the_line_lands_clause():
    plan = _plan("The boy's hand stops on the strings; a beat of stillness as the line lands", [])
    prompt = render_page_panel_prompt(
        plan, plan.panels[0], characters_by_name={}, settings_by_name={}, style_guide="manhua"
    )
    assert "the line lands" not in prompt
    assert "strings" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_style_has_no_white_frame_words():
    """Panel style must not say line art / design sheet: those words drew
    white bordered frames around the art (page_c0001_p0000-g0002) because the
    finished page ban list names them and the workflow has no negative
    channel."""
    assets = {"沈知意": CharacterAsset(name="沈知意", l1_prompt="a shy young woman")}
    plan = _plan("沈知意 waits", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="",
    )
    assert "fully colored" in prompt.lower()
    assert_positive_image_prompt(prompt)


def test_panel_prompt_empty_cast_is_scenery_only():
    plan = _plan("the boat drifts", [])
    prompt = render_page_panel_prompt(
        plan, plan.panels[0], characters_by_name={}, settings_by_name={}, style_guide="manhua"
    )
    assert "scenery only" in prompt.lower()
    assert_positive_image_prompt(prompt)


def test_panel_prompt_multi_cast_counts_in_order():
    assets = _assets()
    assets["福贵"] = CharacterAsset(name="福贵", l1_prompt="an old farmer")
    plan = _plan("沈知意 pours tea for 福贵", ["沈知意", "福贵"])
    prompt = render_page_panel_prompt(
        plan, plan.panels[0], characters_by_name=assets, settings_by_name={}, style_guide=""
    )
    assert "Exactly 2 characters in this panel: person 1, person 2" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_strict_ban_and_reference_bindings(tmp_path):
    portrait = tmp_path / "shen.png"
    portrait.write_bytes(b"p")
    assets = {
        "沈知意": CharacterAsset(
            name="沈知意", l1_prompt="a shy young woman", portrait_local=str(portrait)
        )
    }
    plan = _plan("沈知意 waits", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="manhua",
        reference_images=[str(portrait)],
        strict=True,
    )
    assert "clean continuous artwork" in prompt or "edge-to-edge artwork" in prompt
    assert "Exactly 1 character in this panel: the person in image 1" in prompt
    assert "the face, hair, and clothes shown in their own image" in prompt
    assert_positive_image_prompt(prompt)


def test_page_panel_refs_only_panel_cast(tmp_path):
    from core.pipelines.creative_comic import _page_panel_reference_paths

    shen = tmp_path / "shen.png"
    fu = tmp_path / "fu.png"
    shen.write_bytes(b"p")
    fu.write_bytes(b"p")
    assets = {
        "沈知意": CharacterAsset(name="沈知意", l1_prompt="x", portrait_local=str(shen)),
        "福贵": CharacterAsset(name="福贵", l1_prompt="x", portrait_local=str(fu)),
    }
    panel_a = PagePanelSpec(panel_id="1", characters=["沈知意"])
    panel_b = PagePanelSpec(panel_id="2", characters=["福贵", "沈知意"])
    assert _page_panel_reference_paths(panel_a, assets, None, {}, tmp_path) == [str(shen)]
    assert _page_panel_reference_paths(panel_b, assets, None, {}, tmp_path) == [str(fu), str(shen)]


def test_page_panel_refs_drop_missing_files(tmp_path):
    from core.pipelines.creative_comic import _page_panel_reference_paths

    assets = {"沈知意": CharacterAsset(name="沈知意", l1_prompt="x", portrait_local="/nope.png")}
    panel = PagePanelSpec(panel_id="1", characters=["沈知意"])
    assert _page_panel_reference_paths(panel, assets, None, {}, tmp_path) == []


def test_page_panel_refs_trim_white_border(tmp_path):
    """A white-background portrait sent as i2i reference bleeds its border into
    the panel (3/3 bordered panels were the white-canvas portrait cast). The
    sent reference must be a border-trimmed copy, and the original asset file
    must survive untouched."""
    from PIL import Image

    from core.pipelines.creative_comic import _page_panel_reference_paths

    portrait = tmp_path / "shen.png"
    img = Image.new("RGB", (64, 64), (255, 255, 255))
    for x in range(20, 44):
        for y in range(20, 44):
            img.putpixel((x, y), (90, 110, 130))
    img.save(portrait)
    assets = {"沈知意": CharacterAsset(name="沈知意", l1_prompt="x", portrait_local=str(portrait))}
    panel = PagePanelSpec(panel_id="1", characters=["沈知意"])

    refs = _page_panel_reference_paths(panel, assets, None, {}, tmp_path)

    assert len(refs) == 1
    sent = Path(refs[0])
    assert sent != portrait, "must not send the raw white-canvas portrait"
    assert sent.is_file(), "trimmed reference must exist on disk"
    assert portrait.read_bytes() != sent.read_bytes() or sent != portrait
    sent_img = Image.open(sent).convert("RGB")
    w, h = sent_img.size
    assert w < 64 and h < 64, f"border must be trimmed away, got {w}x{h}"
    corners = [sent_img.getpixel(p) for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
    assert all(sum(c) / 3 < 245 for c in corners), (
        f"trimmed image corners must not be white, got {corners}"
    )
    assert Image.open(portrait).size == (64, 64), "original asset must be untouched"


def test_reference_bindings_match_trimmed_sidecar(tmp_path):
    """The sent reference may be a border-trimmed sidecar of the portrait; the
    owner label must still resolve or the face tag silently disappears from
    the prompt and the model reassigns faces."""
    from PIL import Image

    from core.comic.page_prompt import _reference_bindings

    portrait = tmp_path / "shen.png"
    Image.new("RGB", (32, 32), (255, 255, 255)).save(portrait)
    assets = {"沈知意": CharacterAsset(name="沈知意", l1_prompt="x", portrait_local=str(portrait))}
    sidecar = str(tmp_path / "shen_trimmed.png")
    assert _reference_bindings(["沈知意"], assets, [sidecar], None) == [(1, "沈知意")]


def test_page_panel_refs_keep_clean_reference_as_is(tmp_path):
    """A studio-neutral reference is sent unmodified — rewriting must not
    touch files needlessly. A dark flat backdrop counts as a scene (chapter-2
    inn panels inherited a river from scene-colored portrait backdrops), so
    only a light studio tone passes through."""
    from PIL import Image

    from core.pipelines.creative_comic import _page_panel_reference_paths

    portrait = tmp_path / "fu.png"
    Image.new("RGB", (64, 64), (238, 238, 238)).save(portrait)
    assets = {"福贵": CharacterAsset(name="福贵", l1_prompt="x", portrait_local=str(portrait))}
    panel = PagePanelSpec(panel_id="1", characters=["福贵"])

    refs = _page_panel_reference_paths(panel, assets, None, {}, tmp_path)

    assert refs == [str(portrait)]

    scene = tmp_path / "scene.png"
    Image.new("RGB", (64, 64), (90, 110, 130)).save(scene)
    assets2 = {"福贵": CharacterAsset(name="福贵", l1_prompt="x", portrait_local=str(scene))}
    refs2 = _page_panel_reference_paths(panel, assets2, None, {}, tmp_path)
    assert len(refs2) == 1 and refs2[0] != str(scene), (
        "a scene-colored backdrop must be neutralized before i2i"
    )


def _one_dark_block_portrait(path, background):
    """A portrait the fixed-band eye heuristic flags as asymmetric.

    Real portraits hit this too: the heuristic samples a fixed band at
    18.5-25.5% height, and a face whose eyes sit lower (36% for the 少年
    portrait) puts asymmetric bangs in the band instead of the eyes.
    """
    from PIL import Image

    img = Image.new("RGB", (200, 300), background)
    pixels = img.load()
    for y in range(60, 85):
        for x in range(45, 70):
            pixels[x, y] = (20, 20, 20)
    img.save(path)
    return path


def test_eye_heuristic_never_drops_a_scene_backdrop_reference(tmp_path):
    """A cast member must keep its identity reference even when the eye
    heuristic flags it: without one, i2i draws a stranger in every panel."""
    from core.pipelines.creative_comic import _page_panel_reference_paths

    portrait = _one_dark_block_portrait(tmp_path / "boy.png", (90, 110, 130))
    assets = {"少年": CharacterAsset(name="少年", l1_prompt="x", portrait_local=str(portrait))}
    panel = PagePanelSpec(panel_id="1", characters=["少年"])

    refs = _page_panel_reference_paths(panel, assets, None, {}, tmp_path)

    assert len(refs) == 1 and Path(refs[0]).is_file()


def test_eye_heuristic_never_drops_a_studio_backdrop_reference(tmp_path):
    from core.pipelines.creative_comic import _page_panel_reference_paths

    portrait = _one_dark_block_portrait(tmp_path / "boy.png", (238, 238, 238))
    assets = {"少年": CharacterAsset(name="少年", l1_prompt="x", portrait_local=str(portrait))}
    panel = PagePanelSpec(panel_id="1", characters=["少年"])

    refs = _page_panel_reference_paths(panel, assets, None, {}, tmp_path)

    assert len(refs) == 1 and Path(refs[0]).is_file()


def test_cast_member_without_reference_is_reported(tmp_path, caplog):
    from core.pipelines.creative_comic import _page_panel_reference_paths

    assets = {"少年": CharacterAsset(name="少年", l1_prompt="x", portrait_local=None)}
    panel = PagePanelSpec(panel_id="1", characters=["少年"])

    with caplog.at_level("WARNING", logger="core.pipelines.creative_comic"):
        refs = _page_panel_reference_paths(panel, assets, None, {}, tmp_path)

    assert refs == []
    assert any("少年" in rec.getMessage() for rec in caplog.records)


def test_panel_prompt_falls_back_to_stage_variant_identity():
    """A bare-name asset whose L1 is a Chinese-only placeholder gives the image
    model no identity: the same 少年 rendered as a small child in one panel and
    a teenager in another (page_c0000 p2a vs page_c0001 p02). When a stage
    variant of the same character carries a real English identity line, the
    panel prompt must adopt it so every panel draws the same person."""
    assets = {
        "少年": CharacterAsset(
            name="少年",
            l1_prompt=(
                "少年, 次要角色，抱旧吉他的腼腆少年, 旧吉他; "
                "⚠ unverified evidence for: distinguishing"
            ),
        ),
        "少年@teen": CharacterAsset(
            name="少年@teen",
            l1_prompt=(
                "young boy, tender East-Asian teenage boy face, shy, "
                "early-to-mid teens, plain muted tunic"
            ),
        ),
    }
    plan = _plan("少年 tunes the old guitar", ["少年"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="manhua",
    )
    assert "teenage boy face" in prompt, "stage-variant identity must reach the prompt"
    assert "抱旧吉他的腼腆少年" not in prompt, "Chinese placeholder must not be the identity"
    assert_positive_image_prompt(prompt)


def test_panel_prompt_prefers_clean_variant_over_flagged_default():
    """Among stage variants, an unflagged English identity wins over a
    placeholder-flagged @default one."""
    assets = {
        "沈知意": CharacterAsset(
            name="沈知意", l1_prompt="沈知意, 女主角，乘船去上游的旅人; ⚠ unverified evidence"
        ),
        "沈知意@default": CharacterAsset(
            name="沈知意@default",
            l1_prompt="adult woman, soft face; ⚠ no source evidence; using generic placeholder",
        ),
        "沈知意@adult": CharacterAsset(
            name="沈知意@adult",
            l1_prompt="adult woman, soft delicate East-Asian female face, early-20s, warm scarf",
        ),
    }
    plan = _plan("沈知意 waits at the rail", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="manhua",
    )
    assert "early-20s" in prompt
    assert "using generic placeholder" not in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_locks_one_age_per_character():
    """The model aged the same boy differently per panel; the prompt must pin
    one fixed age per character."""
    assets = {
        "沈知意": CharacterAsset(name="沈知意", l1_prompt="a shy young woman in her early twenties")
    }
    plan = _plan("沈知意 waits at the rail", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="manhua",
    )
    assert "stable age" in prompt.lower() or "same age" in prompt.lower()
    assert_positive_image_prompt(prompt)


def test_panel_prompt_omits_age_lock_for_scenery_only():
    plan = _plan("empty deck in the fog", [])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name={},
        settings_by_name=_settings(),
        style_guide="manhua",
    )
    assert "AGE LOCK" not in prompt
    assert "scenery only" in prompt.lower()
    assert_positive_image_prompt(prompt)


def test_panel_prompt_rewrites_foreground_occlusion_staging():
    """A shoulder/back/silhouette staging line made the model paste the
    full-body reference along the panel edge (a sliced collage seam:
    page_c0000_p0000-g0002 left edge, page_c0001_p0001-g0000 right edge).
    The prompt must stage both figures fully visible instead."""
    assets = {
        "沈知意": CharacterAsset(name="沈知意", l1_prompt="a shy young woman"),
        "少年": CharacterAsset(name="少年", l1_prompt="a shy boy with a guitar"),
    }
    plan = _plan(
        "Over the youth's shoulder: 沈知意 across the table rests her chin on "
        "her hand, watching him; the near figure is a dark silhouette, her face "
        "lit by the lantern",
        ["少年", "沈知意"],
    )
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="manhua",
    )
    assert "dark silhouette" not in prompt
    assert "over the youth's shoulder" not in prompt.lower()
    assert "rests her chin on her hand" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_rewrites_back_to_camera_staging():
    """'backs to us / back to the camera' stages a figure whose face is
    hidden — the model then copies the reference as an edge strip."""
    assets = {"沈知意": CharacterAsset(name="沈知意", l1_prompt="a shy young woman")}
    plan = _plan(
        "Low angle behind the wooden railing: two small silhouettes "
        "(沈知意 in her scarf, the boy with the guitar) lean on the rail "
        "side by side, backs to us",
        ["沈知意"],
    )
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="manhua",
    )
    assert "small silhouettes" not in prompt.lower()
    assert "backs to us" not in prompt.lower()
    assert "lean on the rail" in prompt
    assert_positive_image_prompt(prompt)


def test_setting_strip_removes_passenger_crowds():
    """'passengers leaning on it' drew a sliced ferry-cabin strip along the
    panel edge (page_c0000_p0000-g0001/g0002). Plural-crowd nouns in setting
    prose must be stripped like named-person clauses."""
    from core.comic.page_prompt import _strip_setting_people

    out = _strip_setting_people("wooden railing, passengers leaning on it", [])
    assert "passengers" not in out
    assert "wooden railing" in out


def test_panel_prompt_style_drops_scenery_clauses_absent_from_scene():
    """The bible's global style guide carries chapter-1 scenery words ("misty
    river palette with warm lighthouse and riverlight accents"); chapter-2 inn
    panels grew a lighthouse outside the window because every panel prompt
    repeated them (page_c0001_p0002-g0000, confirmed 3/3 in repro). A style
    clause naming scenery the panel's scene never mentions must be dropped."""
    assets = {"沈知意": CharacterAsset(name="沈知意", l1_prompt="a shy young woman")}
    plan = _plan("沈知意 rests her chin on her palm", ["沈知意"], setting_ref="客栈")
    settings = {
        "客栈": Setting(
            name="客栈",
            scene_prompt=(
                "Interior of an inn at night, warm lantern light flickering, "
                "wooden tables, quiet intimate atmosphere"
            ),
        )
    }
    style = (
        "manhua/comic style: clean black ink line art, soft cel shading, flat colors; "
        "cinematic panel composition; cool early-autumn misty river palette with warm "
        "lighthouse and riverlight accents; serene, melancholic mood"
    )
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name=settings,
        style_guide=style,
    )
    lowered = prompt.lower()
    assert "lighthouse" not in lowered
    assert "river" not in lowered
    assert "misty" not in lowered
    assert "clean continuous artwork" in lowered or "edge-to-edge" in lowered
    assert "inn" in lowered
    assert_positive_image_prompt(prompt)


def test_panel_prompt_style_keeps_scenery_words_when_scene_names_them():
    """A riverside panel must keep the river palette: only scenery the current
    scene does not name is dropped."""
    assets = {"沈知意": CharacterAsset(name="沈知意", l1_prompt="a shy young woman")}
    plan = _plan("沈知意 waits at the rail", ["沈知意"], setting_ref="渡船")
    settings = {
        "渡船": Setting(
            name="渡船",
            scene_prompt="a wooden ferry on a misty river at dusk, a lighthouse far away",
        )
    }
    style = (
        "manhua/comic style, soft cel shading; cool misty river palette with warm "
        "lighthouse and riverlight accents"
    )
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name=settings,
        style_guide=style,
    )
    assert "misty river palette" in prompt
    assert "lighthouse" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_pose_follows_action_not_reference(tmp_path):
    """The i2i reference pins the pose too: 3/3 repro panels copied the
    portrait's scarf-adjusting pose while the action said "chin on palm".
    The prompt must state the pose comes from the action."""
    portrait = tmp_path / "shen.png"
    portrait.write_bytes(b"p")
    assets = {
        "沈知意": CharacterAsset(
            name="沈知意", l1_prompt="a shy young woman", portrait_local=str(portrait)
        )
    }
    plan = _plan("沈知意 rests her chin on her palm", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="manhua",
        reference_images=[str(portrait)],
    )
    assert "pose follows the action" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_single_cast_bans_second_child_figure():
    """A single-cast close-up drew a small second boy holding a guitar
    (page_c0001_p0002-g0000): the cast ban must explicitly exclude a second
    figure of any size, adult or child."""
    plan = _plan("沈知意 rests her chin on her palm", ["沈知意"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=_assets(),
        settings_by_name={},
        style_guide="manhua",
    )
    assert "only person at any size or age" in prompt.lower() or "the only person" in prompt.lower()
    assert_positive_image_prompt(prompt)


_CJK = __import__("re").compile(r"[\u3400-\u9fff\uf900-\ufaff]")


def _two_cast_with_refs(tmp_path):
    shen = tmp_path / "shen.png"
    fu = tmp_path / "fu.png"
    shen.write_bytes(b"p")
    fu.write_bytes(b"p")
    assets = {
        "沈知意": CharacterAsset(
            name="沈知意", l1_prompt="a shy young woman", portrait_local=str(shen)
        ),
        "福贵": CharacterAsset(name="福贵", l1_prompt="an old farmer", portrait_local=str(fu)),
    }
    return assets, [str(shen), str(fu)]


def test_panel_prompt_carries_no_character_name_glyphs(tmp_path):
    """Qwen letters Chinese prompt text onto the art: c0001-p0000-g0002 drew
    少年 in the corner. Names become neutral labels bound to image slots."""
    assets, refs = _two_cast_with_refs(tmp_path)
    plan = _plan("沈知意 pours tea for 福贵", ["沈知意", "福贵"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="",
        reference_images=refs,
    )
    assert not _CJK.search(prompt), prompt
    assert "the person in image 1 pours tea for the person in image 2" in prompt
    assert "Exactly 2 characters in this panel" in prompt
    assert_positive_image_prompt(prompt)


def test_panel_prompt_binds_each_description_to_its_image(tmp_path):
    """Two identity lines run together ('adult woman, ..., young boy, ...')
    leave the model to guess which face wears which clothes."""
    assets, refs = _two_cast_with_refs(tmp_path)
    plan = _plan("沈知意 pours tea for 福贵", ["沈知意", "福贵"])
    prompt = render_page_panel_prompt(
        plan,
        plan.panels[0],
        characters_by_name=assets,
        settings_by_name={},
        style_guide="",
        reference_images=refs,
    )
    assert "the person in image 1: a shy young woman" in prompt
    assert "the person in image 2: an old farmer" in prompt


def test_panel_prompt_without_references_uses_numbered_people():
    assets = _assets()
    assets["福贵"] = CharacterAsset(name="福贵", l1_prompt="an old farmer")
    plan = _plan("沈知意 pours tea for 福贵", ["沈知意", "福贵"])
    prompt = render_page_panel_prompt(
        plan, plan.panels[0], characters_by_name=assets, settings_by_name={}, style_guide=""
    )
    assert not _CJK.search(prompt), prompt
    assert "person 1: a shy young woman" in prompt
    assert "person 1 pours tea for person 2" in prompt


def test_panel_prompt_metaphor_name_needs_no_nickname_explanation():
    """With the 虎 glyph out of the prompt there is no tiger to explain away,
    and 'Chinese nickname' only invites lettering."""
    assets = {"虎妞": CharacterAsset(name="虎妞", l1_prompt="sturdy woman in a padded jacket")}
    plan = _plan("虎妞 stands in the courtyard", ["虎妞"])
    prompt = render_page_panel_prompt(
        plan, plan.panels[0], characters_by_name=assets, settings_by_name={}, style_guide=""
    )
    assert not _CJK.search(prompt), prompt
    assert "nickname" not in prompt.lower()
    assert "sturdy woman in a padded jacket" in prompt


def test_panel_identity_line_carries_no_held_prop():
    """comic_out: 少年's palette note 'worn wood brown on the old guitar' sat in
    every panel's identity line, so he held a guitar in every panel. A prop
    belongs to the action; the identity line keeps face, hair, and clothes."""
    assets = {
        "少年": CharacterAsset(
            name="少年",
            l1_prompt="young boy, tousled hair, worn wood brown on the old guitar, travel clothes",
        )
    }
    plan = _plan("少年 looks out over the river", ["少年"])
    prompt = render_page_panel_prompt(
        plan, plan.panels[0], characters_by_name=assets, settings_by_name={}, style_guide=""
    )
    assert "guitar" not in prompt.lower()
    assert "tousled hair" in prompt and "travel clothes" in prompt

    staged = _plan("少年 strums the guitar", ["少年"])
    prompt = render_page_panel_prompt(
        staged, staged.panels[0], characters_by_name=assets, settings_by_name={}, style_guide=""
    )
    assert "strums the guitar" in prompt
