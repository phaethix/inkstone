"""core.schemas — structured contracts (Pydantic models).

These models are the single source of truth for the three JSON contracts that
flow through the comic pipeline:

- ``CharacterAsset`` / ``StoryElements``: the extraction product returned by the
  ``extract_story_elements`` forced function call.
- ``Storyboard`` / ``Panel``: the planning product returned by ``plan_storyboard``.
- ``ProjectState``: the resumable ``state.json`` persisted between stages.

Each LLM-facing model doubles as a **function tool ``parameters`` definition**:
``to_tool_schema`` turns a model into an OpenAI/Agnes tool schema via
``model_json_schema``, so the wire contract and the parsed type never drift.
Runtime-only fields (populated by the pipeline, not the model) are annotated with
``SkipJsonSchema`` so they never leak into the tool schema shown to the model.
"""

import ast
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from json_repair import repair_json
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

logger = logging.getLogger(__name__)


NON_CHARACTER_MARKERS = (
    "non-character",
    "inanimate",
    "background motive",
    "background_motive",
    "landmark",
    "scenery",
    "setting element",
    "背景意象",
    "背景元素",
    "地标",
    "景物",
    "场景",
)


def is_non_character_payload(entry: dict) -> bool:
    """True when a character-shaped payload explicitly describes scenery."""
    text = " ".join(
        str(entry.get(key) or "")
        for key in (
            "name",
            "role",
            "l1_prompt",
            "portrait_prompt",
            "face_lock",
            "narrative_function",
            "description",
        )
    ).casefold()
    return any(marker in text for marker in NON_CHARACTER_MARKERS)


class NonCharacterAsset(ValueError):
    """A character-shaped extraction that explicitly describes scenery."""


def coerce_jsonish(value: Any) -> Any:
    """If ``value`` is a JSON object/array (or JSON-encoded string), parse it.

    Some chat providers stringify nested structures inside tool-call arguments
    even after the top-level ``arguments`` blob has been ``json.loads``'d.
    Unwrap repeatedly so double-encoded payloads still become objects/lists.

    When the string is almost-JSON (unescaped quotes in dialogue, Python
    literals), fall back to ``json_repair`` / ``ast.literal_eval`` before giving up.
    """
    for _ in range(3):
        if not isinstance(value, str):
            return value
        text = value.strip()
        if not text:
            return value
        # Markdown fences occasionally wrap tool JSON.
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        if not text or text[0] not in "[{'\"":
            return value
        try:
            value = json.loads(text)
            continue
        except json.JSONDecodeError:
            pass
        try:
            value = ast.literal_eval(text)
            continue
        except (ValueError, SyntaxError, MemoryError):
            pass
        try:
            repaired = repair_json(text, return_objects=True)
        except Exception:
            return value
        if repaired is None or repaired == "" or repaired == text:
            return value
        value = repaired
    return value


def coerce_str(value: Any) -> Any:
    """Normalize free-text LLM fields to a string.

    Handles scalars, lists, and small dicts (``{"shot": "wide"}`` →
    ``"shot: wide"``) so Pydantic ``str`` fields do not raise ``string_type``.
    """
    value = coerce_jsonish(value)
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        parts: list[str] = []
        for key, item in value.items():
            text = coerce_str(item).strip()
            if not text:
                continue
            name = str(key).strip()
            parts.append(f"{name}: {text}" if name else text)
        return "; ".join(parts)
    if isinstance(value, list):
        parts = [coerce_str(item).strip() for item in value]
        return ", ".join(part for part in parts if part)
    return str(value)


def coerce_str_list(value: Any) -> Any:
    """Normalize name/tag lists (``list[str]``) from common LLM shapes."""
    value = coerce_jsonish(value)
    if value is None or value == "":
        return []
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        if "," in text:
            return [part.strip() for part in text.split(",") if part.strip()]
        return [text]
    if isinstance(value, dict):
        # Prefer values when they look like names; else use keys
        # (e.g. ``{"Fogg": true}`` or ``{"0": "Fogg"}``).
        values = [coerce_str(v).strip() for v in value.values()]
        values = [v for v in values if v and v not in {"true", "false", "1", "0"}]
        if values:
            return values
        return [str(k).strip() for k in value if str(k).strip()]
    if isinstance(value, list):
        names: list[str] = []
        for item in value:
            item = coerce_jsonish(item)
            if isinstance(item, dict):
                if "name" in item:
                    name = coerce_str(item.get("name")).strip()
                    if name:
                        names.append(name)
                else:
                    names.extend(coerce_str_list(item))
            else:
                name = coerce_str(item).strip()
                if name:
                    names.append(name)
        return names
    text = coerce_str(value).strip()
    return [text] if text else []


def coerce_object_list(value: Any) -> Any:
    """Normalize lists of nested models (characters / settings / panels).

    Decodes stringified elements and wraps a lone object into a one-item list.
    Keeps already-constructed Pydantic models (constructor / resume paths).
    Non-object entries that cannot be decoded are dropped with a warning.

    Inner lists are flattened, not dropped. The chat model sometimes fuses the
    roles of a tool call into one encoded array — ``characters`` arriving as
    the string ``[[character, ...], [setting, ...]]`` — so a decoded element is
    a list of objects rather than an object. Keeping only dicts threw both
    groups away and extraction reported success with no characters at all,
    which rendered pages without a single reference image.
    """
    value = coerce_jsonish(value)
    if value is None or value == "":
        return []
    if isinstance(value, BaseModel):
        return [value]
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        return value

    objects: list[Any] = []
    dropped = 0

    def _collect(item: Any) -> None:
        nonlocal dropped
        item = coerce_jsonish(item)
        if isinstance(item, (dict, BaseModel)):
            objects.append(item)
        elif isinstance(item, (list, tuple)):
            for nested in item:
                _collect(nested)
        else:
            dropped += 1

    for entry in value:
        _collect(entry)
    # A payload that lost every element is the failure this function exists to
    # prevent, so it must not be the quiet one.
    if dropped and not objects:
        logger.warning(
            "dropping all %s list entries: none decoded into objects (%s)",
            dropped,
            str(value)[:200],
        )
    elif dropped:
        logger.warning("dropping %s list entries that are not objects", dropped)
    return objects


def coerce_list(value: Any) -> Any:
    """Backward-compatible alias used by older call sites / tests."""
    return coerce_object_list(value)


def coerce_dialogue(value: Any) -> Any:
    """Normalize panel dialogue to ``str | None``.

    Chat models often emit speaker maps (``{"Name": "line"}``) or lists of
    lines instead of a single string. Layout only draws a string bubble, so
    flatten those shapes here.
    """
    value = coerce_jsonish(value)
    if value is None or value == "":
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        lines: list[str] = []
        for speaker, line in value.items():
            text = coerce_str(line).strip()
            if not text:
                continue
            name = str(speaker).strip()
            lines.append(f"{name}: {text}" if name else text)
        return "\n".join(lines) or None
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            coerced = coerce_dialogue(item)
            if coerced:
                parts.append(coerced)
        return "\n".join(parts) or None
    text = coerce_str(value).strip()
    return text or None


def coerce_size(value: Any) -> Any:
    """Normalize panel size to ``WxH`` (default ``1024x1024``)."""
    value = coerce_jsonish(value)
    if isinstance(value, list) and len(value) >= 2:
        width = coerce_str(value[0]).strip()
        height = coerce_str(value[1]).strip()
        if width and height:
            return f"{width}x{height}"
    text = coerce_str(value).strip()
    if not text:
        return "1024x1024"
    if "," in text and "x" not in text.lower():
        parts = [part.strip() for part in text.split(",") if part.strip()]
        if len(parts) == 2:
            return f"{parts[0]}x{parts[1]}"
    return text


def decode_tool_arguments(args_raw: Any) -> dict:
    """Parse a provider tool-call ``arguments`` blob into a dict.

    Accepts an already-decoded mapping, or a JSON / almost-JSON string. Uses the
    same repair path as ``coerce_jsonish`` so a single broken quote in the outer
    payload does not fail the whole pipeline before field validators run.
    """
    if isinstance(args_raw, dict):
        return args_raw
    if args_raw is None:
        raise RuntimeError("chat: tool arguments missing")
    if not isinstance(args_raw, str):
        kind = type(args_raw).__name__
        raise RuntimeError(f"chat: tool arguments must be a JSON object, got {kind}")
    parsed = coerce_jsonish(args_raw)
    if isinstance(parsed, dict):
        return parsed
    if isinstance(parsed, str):
        try:
            parsed = json.loads(parsed)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"chat: tool arguments not valid JSON: {args_raw[:300]}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError(
            f"chat: tool arguments must be a JSON object, got {type(parsed).__name__}"
        )
    return parsed


_COMIC_STYLE_HINT = "manhua/comic style: clean black ink line art, soft cel shading, flat colors"

# Resumable pipeline stages.
Stage = Literal[
    "extract",
    "storyboard",
    "page_plan",
    "portraits",
    "panels",
    "pages",
    "layout",
    "export",
]

RenderMode = Literal["finished_page", "panel_compose", "storyboard"]

# LLM sometimes fuses ``"field": "X"`` into a single key ``field："X”…`` / ``field: X``.
_FUSED_FIELD_KEY = re.compile(
    r"^(?P<field>[A-Za-z_][A-Za-z0-9_]*)\s*[:：]\s*(?P<rest>.*)$",
    re.DOTALL,
)


def unwrap_quoted_fragment(text: str) -> str:
    """Pull a value out of a fused-key remnant after ``field:`` / ``field：``."""
    text = (text or "").strip()
    if not text:
        return ""
    # Models often mix ASCII and curly quotes (e.g. ``"四·二八”运动现场``).
    quoted = re.match(r'^["\'“‘「](.+?)["\'”’」]', text)
    if quoted:
        inner = quoted.group(1).strip()
        if inner:
            return inner
    for left, right in (('"', '"'), ("'", "'"), ("“", "”"), ("「", "」")):
        start = text.find(left)
        if start < 0:
            continue
        end = text.find(right, start + 1)
        if end > start:
            inner = text[start + 1 : end].strip()
            if inner:
                return inner
    for sep in (",", "，", "\n", ";", "；"):
        if sep in text:
            text = text.split(sep, 1)[0]
            break
    return text.strip().strip("\"'“”「」")


# Backward-compatible alias used by earlier Setting patch / tests.
_unwrap_quoted_name = unwrap_quoted_fragment
_FUSED_NAME_KEY = re.compile(r"^name\s*[:：]\s*(.*)$", re.IGNORECASE | re.DOTALL)


def repair_fused_keys(
    obj: dict[str, Any],
    fields: set[str] | frozenset[str],
    *,
    stash_value_into: str | None = None,
) -> dict[str, Any]:
    """Split fused LLM keys like ``name："四·二八”…`` back into real fields.

    When the fused key's map-value is non-empty prose and ``stash_value_into`` is
    set (e.g. ``description``), store that prose if the target field is blank.
    """
    out = dict(obj)
    for key, val in list(out.items()):
        key_s = str(key).strip()
        match = _FUSED_FIELD_KEY.match(key_s)
        if not match:
            continue
        field = match.group("field")
        if field not in fields:
            continue
        if coerce_str(out.get(field)).strip():
            out.pop(key, None)
            continue
        extracted = unwrap_quoted_fragment(match.group("rest"))
        if not extracted:
            extracted = match.group("rest").strip().strip("\"'“”「」")
        if not extracted:
            continue
        out[field] = extracted
        out.pop(key, None)
        text = coerce_str(val).strip()
        if text and stash_value_into and not coerce_str(out.get(stash_value_into)).strip():
            out[stash_value_into] = text
    return out


def ensure_str_field(
    obj: dict[str, Any],
    field: str,
    *,
    aliases: tuple[str, ...] = (),
    default: str = "unnamed",
) -> dict[str, Any]:
    """Ensure ``field`` is a non-empty string, using aliases then ``default``."""
    out = dict(obj)
    if coerce_str(out.get(field)).strip():
        return out
    for alias in aliases:
        alt = out.get(alias)
        if alt is not None and coerce_str(alt).strip():
            out[field] = coerce_str(alt).strip()
            return out
    out[field] = default
    return out


def coerce_model_list(value: Any, model_cls: type[BaseModel]) -> list[Any]:
    """Decode a list of objects and validate each item; drop unrecoverable ones."""
    raw = coerce_object_list(value)
    out: list[Any] = []
    for index, item in enumerate(raw):
        if isinstance(item, model_cls):
            out.append(item)
            continue
        try:
            out.append(model_cls.model_validate(item))
        except (ValidationError, TypeError, ValueError) as exc:
            logger.warning(
                "dropping invalid %s at index %s: %s",
                model_cls.__name__,
                index,
                exc,
            )
    return out


class EvidenceQuote(BaseModel):
    """A verbatim quote from the source text that grounds a claim.

    Used to anchor character appearance fields (hair, outfit, body type, etc.)
    to the original novel excerpt. Each EvidenceQuote carries the field it
    supports, the exact substring (≤ 25 chars), and the character offset.
    """

    model_config = ConfigDict(extra="ignore")

    field: str
    quote: str
    offset: int

    @field_validator("field")
    @classmethod
    def _field_not_empty(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError("evidence field name must be non-empty")
        return v

    @field_validator("quote")
    @classmethod
    def _quote_length(cls, v: str) -> str:
        if not (v or "").strip():
            raise ValueError("evidence quote must be non-empty")
        if len(v) > 25:
            raise ValueError("evidence quote must be ≤ 25 chars")
        return v

    @field_validator("offset")
    @classmethod
    def _offset_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("evidence offset must be ≥ 0")
        return v


class Appearance(BaseModel):
    """Structured character appearance — the sole information source for the
    hardened prompt description."""

    model_config = ConfigDict(extra="ignore")

    hair: str = ""
    eyewear: str = ""
    outfit_top: str = ""
    outfit_bottom: str = ""
    shoes: str = ""
    body_type: str = ""
    distinguishing: str = ""
    appearance_evidence: list[EvidenceQuote] = Field(default_factory=list)

    @field_validator(
        "hair",
        "eyewear",
        "outfit_top",
        "outfit_bottom",
        "shoes",
        "body_type",
        "distinguishing",
        mode="before",
    )
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)


class CharacterAsset(BaseModel):
    """A character extracted from the source text; reused across chunks by name."""

    model_config = ConfigDict(extra="ignore")

    name: str
    role: str = ""
    appearance: Appearance = Field(default_factory=Appearance)

    @model_validator(mode="before")
    @classmethod
    def _ensure_name(cls, value: Any) -> Any:
        """Fill missing/blank ``name`` from role (or common aliases).

        Extract sometimes returns ``{"role": "Antagonist, …"}`` with no name;
        without this, ``StoryElements.model_validate`` aborts the whole job.
        Also repairs fused keys like ``name："方鸿渐”…``.
        """
        value = coerce_jsonish(value)
        if not isinstance(value, dict):
            return value
        if is_non_character_payload(value):
            raise NonCharacterAsset("scenery is not a character asset")
        out = repair_fused_keys(
            value,
            {"name", "role", "character_name", "character", "label", "l1_prompt"},
        )
        if coerce_str(out.get("name")).strip():
            return out
        for key in ("character_name", "character", "label"):
            alt = out.get(key)
            if alt is not None and coerce_str(alt).strip():
                return {**out, "name": coerce_str(alt).strip()}
        role_text = coerce_str(out.get("role")).strip()
        if role_text:
            # Prefer the first comma-segment so "Antagonist, ETO Enforcer" → "Antagonist".
            stand_in = role_text.split(",", 1)[0].strip() or role_text
            return {**out, "name": stand_in}
        return {**out, "name": "unnamed"}

    @field_validator("appearance", mode="before")
    @classmethod
    def _coerce_appearance(cls, value: Any) -> Any:
        value = coerce_jsonish(value)
        if value is None or value == "" or value == []:
            return {}
        if isinstance(value, str):
            # Non-JSON prose — stash as distinguishing rather than crash.
            return {"distinguishing": value}
        return value

    # Hardened description inlined into every panel prompt. Prefer deriving from
    # ``appearance`` via ``build_l1_from_appearance``; the model may still fill this.
    l1_prompt: str = ""
    # t2i prompt for the character design sheet (portrait).
    portrait_prompt: str = Field(
        default="",
        description=(
            "standalone t2i prompt for a character design sheet / reference "
            f"illustration; {_COMIC_STYLE_HINT}"
        ),
    )
    # Names merged into this identity (alias ledger). Runtime-maintained.
    aliases: SkipJsonSchema[list[str]] = Field(default_factory=list)
    # Runtime-only: local path of the generated portrait. Filled by the pipeline,
    # never requested from the model, so it is hidden from the tool schema.
    portrait_local: SkipJsonSchema[str | None] = None
    # Empty until this portrait is rendered under an action key. Hidden from
    # the extract tool schema, same as ``portrait_local``.
    portrait_action_key: SkipJsonSchema[str] = ""

    @field_validator("name", "role", "l1_prompt", "portrait_prompt", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("aliases", mode="before")
    @classmethod
    def _coerce_aliases(cls, value: Any) -> Any:
        return coerce_str_list(value)

    @field_validator("portrait_local", mode="before")
    @classmethod
    def _coerce_portrait_local(cls, value: Any) -> Any:
        if value is None or value == "":
            return None
        text = coerce_str(value).strip()
        return text or None


class Setting(BaseModel):
    """A scene/location extracted from the source text."""

    model_config = ConfigDict(extra="ignore")

    name: str
    description: str = ""
    scene_prompt: str = ""

    @model_validator(mode="before")
    @classmethod
    def _ensure_name(cls, value: Any) -> Any:
        """Fill missing ``name`` and repair fused LLM keys like ``name："四·二八”…``."""
        value = coerce_jsonish(value)
        if not isinstance(value, dict):
            return value
        out = repair_fused_keys(
            value,
            {"name", "description", "scene_prompt", "setting_name", "location", "place"},
            stash_value_into="description",
        )
        if coerce_str(out.get("name")).strip():
            return out
        out = ensure_str_field(
            out,
            "name",
            aliases=("setting_name", "location", "place", "label", "title", "scene"),
            default="",
        )
        if coerce_str(out.get("name")).strip():
            return out
        desc = coerce_str(out.get("description")).strip()
        if desc:
            out["name"] = desc[:48]
            return out
        out["name"] = "unnamed"
        return out

    @field_validator("name", "description", "scene_prompt", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)


class StoryElements(BaseModel):
    """Return payload of the ``extract_story_elements`` forced function call."""

    model_config = ConfigDict(extra="ignore")

    characters: list[CharacterAsset] = Field(default_factory=list)
    settings: list[Setting] = Field(default_factory=list)
    style_guide: str = Field(
        default="",
        description=(
            "concise English art-direction string shared across all panels; "
            f"default to {_COMIC_STYLE_HINT}"
        ),
    )

    @model_validator(mode="before")
    @classmethod
    def _split_fused_roles(cls, data: Any) -> Any:
        """Move setting-shaped entries out of ``characters`` into ``settings``.

        The model sometimes fuses both roles into the ``characters`` payload,
        as the string ``[[character, ...], [setting, ...]]``, and omits the
        ``settings`` key. Flattening that payload keeps the objects but lands
        the settings in the character list, where each would be admitted as a
        character with no appearance and pay for a portrait of a train station.

        Shape decides, not position, because the fused groups are not always
        in the same order: an entry is a setting when it carries a setting's
        vocabulary and none of a character's.
        """
        if not isinstance(data, dict):
            return data
        raw_characters = data.get("characters")
        if raw_characters is None:
            return data
        decoded = coerce_object_list(raw_characters)
        if not isinstance(decoded, list):
            return data
        character_keys = {"role", "l1_prompt", "portrait_prompt", "appearance", "face_lock"}
        setting_keys = {"description", "scene_prompt", "setting_name", "location", "place"}
        kept: list[Any] = []
        moved: list[Any] = []
        dropped = 0
        for entry in decoded:
            if isinstance(entry, dict) and is_non_character_payload(entry):
                dropped += 1
                continue
            if isinstance(entry, dict) and not (character_keys & entry.keys()):
                if setting_keys & entry.keys():
                    moved.append(entry)
                    continue
            kept.append(entry)
        if not moved and not dropped:
            return data
        if moved:
            logger.warning(
                "%s setting(s) arrived inside characters; moving them to settings", len(moved)
            )
        if dropped:
            logger.warning("%s scenery asset(s) arrived inside characters; dropping them", dropped)
        out = dict(data)
        out["characters"] = kept
        existing = data.get("settings")
        if existing is None or existing == "":
            out["settings"] = moved
        elif isinstance(existing, list):
            out["settings"] = [*existing, *moved]
        return out

    @field_validator("characters", mode="before")
    @classmethod
    def _coerce_characters(cls, value: Any) -> Any:
        return coerce_model_list(value, CharacterAsset)

    @field_validator("settings", mode="before")
    @classmethod
    def _coerce_settings(cls, value: Any) -> Any:
        return coerce_model_list(value, Setting)

    @field_validator("style_guide", mode="before")
    @classmethod
    def _coerce_style_guide(cls, value: Any) -> Any:
        return coerce_str(value)


class Panel(BaseModel):
    """A single comic panel within a storyboard."""

    model_config = ConfigDict(extra="ignore")

    panel_id: str
    characters_present: list[str] = Field(default_factory=list)
    setting_ref: str = ""
    action: str = Field(
        default="",
        description="visual action for the panel; English OK for image models",
    )
    dialogue: str | None = Field(
        default=None,
        description=(
            "speech-bubble text shown to readers; MUST use the same language as "
            "the source novel excerpt (Chinese source → Chinese dialogue). "
            "Prefer short quotes close to the source; do not translate."
        ),
    )
    caption: str | None = Field(
        default=None,
        description=(
            "narration / caption bar text (not speech). Same language as the source. "
            "Use for time/place/narrator lines; leave null when unused."
        ),
    )
    sfx: str | None = Field(
        default=None,
        description=(
            "sound-effect / onomatopoeia lettering (e.g. 轰隆). Same language as source. "
            "Leave null when unused."
        ),
    )
    # Pipeline-owned prompt text. Hidden from the tool schema so the model does
    # not invent a competing prompt; ``ConsistencyEngine.build_panel_prompt`` is
    # the sole authority at render time. Kept for legacy state.json compatibility.
    panel_prompt: SkipJsonSchema[str] = ""
    reference_characters: list[str] = Field(default_factory=list)
    beat_ids: list[str] = Field(
        default_factory=list,
        description="Ids of the key beats this panel stages. Use only ids that were provided.",
    )
    size: str = "1024x1024"

    @model_validator(mode="before")
    @classmethod
    def _ensure_panel_id(cls, value: Any) -> Any:
        """Repair fused keys and guarantee a non-empty ``panel_id``."""
        value = coerce_jsonish(value)
        if not isinstance(value, dict):
            return value
        out = repair_fused_keys(
            value,
            {
                "panel_id",
                "action",
                "setting_ref",
                "dialogue",
                "caption",
                "sfx",
                "size",
            },
            stash_value_into="action",
        )
        return ensure_str_field(
            out,
            "panel_id",
            aliases=("id", "panel", "panelId"),
            default="panel",
        )

    @field_validator(
        "panel_id",
        "setting_ref",
        "action",
        "panel_prompt",
        mode="before",
    )
    @classmethod
    def _coerce_text(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("characters_present", "reference_characters", "beat_ids", mode="before")
    @classmethod
    def _coerce_name_lists(cls, value: Any) -> Any:
        return coerce_str_list(value)

    @field_validator("dialogue", "caption", "sfx", mode="before")
    @classmethod
    def _coerce_lettering(cls, value: Any) -> Any:
        text = coerce_dialogue(value)
        if isinstance(text, str):
            text = text.strip() or None
        return text

    @field_validator("size", mode="before")
    @classmethod
    def _coerce_size(cls, value: Any) -> Any:
        return coerce_size(value)


class PanelPerson(BaseModel):
    """Resolved visual facts for one person at one panel's time."""

    timeline: Literal["present", "past", "liminal"]
    stage: Literal["child", "teen", "adult", "elder", ""] = ""
    age: int | None = None
    # Display label for this panel. It strips an age baked into a character's
    # source label; the stage/age fields above are the current truth.
    label: str = ""
    identity: str = ""
    gender: str = "unknown"
    face: str = ""
    hair: str = ""
    outfit: str = ""
    action_only: bool = False
    depicted_role: str = ""
    focus: str = ""


class ActionSubject(BaseModel):
    """Visible referent in the action, resolved against the full source."""

    name: str
    reference: Literal["narrator", "addressee", "other"] = "other"
    gender: Literal["male", "female", "unknown"] = "unknown"
    age: int | None = Field(default=None, ge=0)
    age_at: int | None = None
    stage: Literal["child", "teen", "adult", "elder", ""] = ""
    stage_at: int | None = None


class ShotBinding(BaseModel):
    """Source anchors, not a second drawable cast. The viewpoint can be offscreen."""

    narrator: str = ""
    narrator_at: int | None = None
    narrator_span: str = ""
    addressee: str = ""
    addressee_at: int | None = None
    addressee_span: str = ""
    subjects: list[ActionSubject]


class ShotDecision(BaseModel):
    """The one decision of who a panel depicts and which moment it shows.

    Computed from the panel plan and the source. Later steps read this record.
    They do not decide the person, the stage, the moment, or the action again.
    ``inputs`` is the fingerprint of the plan and the source. A saved cast is
    a cache of ``people``, not a second authority.
    """

    model_config = ConfigDict(extra="ignore")

    inputs: str = ""
    # Old checkpoints have no numbered source binding. They need grounding
    # before production, even when the old input fingerprint still matches.
    grounded: bool = False
    source_ids: list[int] = Field(default_factory=list)
    context_ids: list[int] = Field(default_factory=list)
    binding: ShotBinding | None = None
    person_evidence: dict[str, dict[str, str]] = Field(default_factory=dict)
    setting: str = ""
    blank_paper: bool = False
    timeline: Literal["present", "past", "liminal", ""] = ""
    source_beat: str = ""
    caption: str = ""
    action: str = ""
    people: dict[str, PanelPerson] = Field(default_factory=dict)
    staged_roles: list[str] = Field(default_factory=list)
    # Source quote for face, hair, and outfit, or the explicit value
    # "unspecified". The appearance fields themselves stay empty when the
    # source gives no look. They do not store the word "unspecified".
    evidence: dict[str, dict[str, str]] = Field(default_factory=dict)
    # Verbatim atoms inside the evidence sentences, even for translated looks.
    look_spans: dict[str, dict[str, str]] = Field(default_factory=dict)
    # Feedback for a subsequent partial repair, never evidence for a drawable shot.
    disagreement: str = Field(default="", exclude_if=lambda value: not value)
    complete: bool = False


class PagePanelSpec(BaseModel):
    """A single panel slot within a finished-page plan."""

    model_config = ConfigDict(extra="ignore")

    panel_id: str
    role: str = "action"
    shape_hint: str = "rect"
    shot: str = ""
    action: str = ""
    source_beat: str = Field(
        default="",
        description="Verbatim passage showing the subject, action and time of this shot.",
        exclude_if=lambda value: not value,
    )
    characters: list[str] = Field(default_factory=list)
    setting_ref: str = ""
    dialogue: str | None = None
    caption: str | None = None
    sfx: str | None = None
    lettering_notes: str = ""
    speaker: str = ""
    timeline: Literal["present", "past", "liminal", ""] = ""
    resolved_cast: SkipJsonSchema[dict[str, PanelPerson] | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    # The one decision for this panel. The camera string stays on ``shot``.
    shot_decision: SkipJsonSchema[ShotDecision | None] = Field(
        default=None, exclude_if=lambda value: value is None
    )
    staged_roles: SkipJsonSchema[list[str]] = Field(
        default_factory=list, exclude_if=lambda roles: not roles
    )
    beat_ids: list[str] = Field(
        default_factory=list,
        description="Ids of the key beats this panel stages. Use only ids that were provided.",
    )

    @model_validator(mode="before")
    @classmethod
    def _ensure_panel_id(cls, value: Any) -> Any:
        """Repair fused keys and guarantee a non-empty ``panel_id``."""
        value = coerce_jsonish(value)
        if not isinstance(value, dict):
            return value
        out = repair_fused_keys(
            value,
            {
                "panel_id",
                "role",
                "shape_hint",
                "shot",
                "action",
                "setting_ref",
                "dialogue",
                "caption",
                "sfx",
                "lettering_notes",
                "speaker",
                "timeline",
            },
            stash_value_into="action",
        )
        return ensure_str_field(
            out,
            "panel_id",
            aliases=("id", "panel", "panelId"),
            default="panel",
        )

    @field_validator(
        "panel_id",
        "role",
        "shape_hint",
        "shot",
        "action",
        "source_beat",
        "setting_ref",
        "lettering_notes",
        "speaker",
        mode="before",
    )
    @classmethod
    def _coerce_text(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("timeline", mode="before")
    @classmethod
    def _coerce_timeline(cls, value: Any) -> Any:
        text = coerce_str(value).strip().casefold()
        if text == "flashback":
            return "past"
        if text in {"present", "past", "liminal"}:
            return text
        return ""

    @field_validator("characters", "beat_ids", mode="before")
    @classmethod
    def _coerce_characters(cls, value: Any) -> Any:
        return coerce_str_list(value)

    @field_validator("dialogue", "caption", "sfx", mode="before")
    @classmethod
    def _coerce_lettering(cls, value: Any) -> Any:
        text = coerce_dialogue(value)
        if isinstance(text, str):
            text = text.strip() or None
        return text


class LetteringBox(BaseModel):
    """Normalized page rectangle for deferred lettering overlay."""

    model_config = ConfigDict(extra="ignore")

    kind: Literal["caption", "dialogue", "sfx"]
    panel_id: str
    x: float = 0.0
    y: float = 0.0
    w: float = 0.4
    h: float = 0.12

    @field_validator("panel_id", mode="before")
    @classmethod
    def _coerce_panel_id(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("x", "y", "w", "h", mode="before")
    @classmethod
    def _coerce_float(cls, value: Any) -> Any:
        try:
            return float(value)
        except (TypeError, ValueError):
            return 0.0


class ComicPagePlan(BaseModel):
    """A single finished-page layout plan."""

    model_config = ConfigDict(extra="ignore")

    page_id: str
    purpose: str = ""
    layout_intent: str = ""
    timeline: Literal["present", "past", "liminal", ""] = ""
    panels: list[PagePanelSpec] = Field(default_factory=list)
    lettering_boxes: list[LetteringBox] = Field(default_factory=list)
    reference_characters: list[str] = Field(default_factory=list)
    setting_refs: list[str] = Field(default_factory=list)
    covers_beats: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _ensure_page_id(cls, value: Any) -> Any:
        """Repair fused keys and guarantee a non-empty ``page_id``."""
        value = coerce_jsonish(value)
        if not isinstance(value, dict):
            return value
        out = repair_fused_keys(
            value,
            {"page_id", "purpose", "layout_intent", "timeline"},
            stash_value_into="purpose",
        )
        return ensure_str_field(
            out,
            "page_id",
            aliases=("id", "page", "pageId"),
            default="page",
        )

    @field_validator("page_id", "purpose", "layout_intent", mode="before")
    @classmethod
    def _coerce_text(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("timeline", mode="before")
    @classmethod
    def _coerce_timeline(cls, value: Any) -> Any:
        text = coerce_str(value).strip().casefold()
        if text == "flashback":
            return "past"
        if text in {"present", "past", "liminal"}:
            return text
        return ""

    @field_validator("panels", mode="before")
    @classmethod
    def _coerce_panels(cls, value: Any) -> Any:
        return coerce_model_list(value, PagePanelSpec)

    @field_validator("lettering_boxes", mode="before")
    @classmethod
    def _coerce_lettering_boxes(cls, value: Any) -> Any:
        return coerce_model_list(value, LetteringBox)

    @field_validator("reference_characters", "setting_refs", "covers_beats", mode="before")
    @classmethod
    def _coerce_name_lists(cls, value: Any) -> Any:
        return coerce_str_list(value)


class SourceUnit(BaseModel):
    """A positional slice of the normalized source.

    ``unit_id`` is ``u{index:04d}``. ``start`` and ``end`` are character offsets
    into that normalized text, and ``text`` is exactly ``source[start:end]``.
    The records are derived from the source, so they do not enter a fingerprint.
    """

    model_config = ConfigDict(extra="ignore")

    unit_id: str
    start: int
    end: int
    heading: str = ""
    text: str = ""

    @field_validator("unit_id", "heading", "text", mode="before")
    @classmethod
    def _coerce_text(cls, value: Any) -> Any:
        return coerce_str(value)


class NarrativeBeat(BaseModel):
    """One dramatizable moment inside a source unit.

    ``status`` is required or optional. ``depends_on`` names earlier beats in
    the same unit, in the order they were recorded.
    """

    model_config = ConfigDict(extra="ignore")

    beat_id: str
    unit_id: str
    summary: str = ""
    status: Literal["required", "optional"] = "required"
    depends_on: list[str] = Field(default_factory=list)

    @field_validator("beat_id", "unit_id", "summary", mode="before")
    @classmethod
    def _coerce_text(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("depends_on", mode="before")
    @classmethod
    def _coerce_depends(cls, value: Any) -> Any:
        return coerce_str_list(value)


class AdaptationPlan(BaseModel):
    """The beats recorded for one source unit."""

    model_config = ConfigDict(extra="ignore")

    unit_id: str
    beats: list[NarrativeBeat] = Field(default_factory=list)

    @field_validator("unit_id", mode="before")
    @classmethod
    def _coerce_unit_id(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("beats", mode="before")
    @classmethod
    def _coerce_beats(cls, value: Any) -> Any:
        return coerce_model_list(value, NarrativeBeat)


class KeyBeat(BaseModel):
    """A dramatizable turning point that should appear as drawable scene(s)."""

    model_config = ConfigDict(extra="ignore")

    beat_id: str
    summary: str = ""
    must_draw: bool = True
    characters: list[str] = Field(default_factory=list)
    setting_hint: str = ""

    @field_validator("beat_id", "summary", "setting_hint", mode="before")
    @classmethod
    def _coerce_text(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("characters", mode="before")
    @classmethod
    def _coerce_characters(cls, value: Any) -> Any:
        return coerce_str_list(value)


class KeyBeatSet(BaseModel):
    """Key beats extracted for one chunk or project window."""

    model_config = ConfigDict(extra="ignore")

    beats: list[KeyBeat] = Field(default_factory=list)
    action_key: str = ""

    @field_validator("beats", mode="before")
    @classmethod
    def _coerce_beats(cls, value: Any) -> Any:
        return coerce_model_list(value, KeyBeat)


class ComicPagePlanSet(BaseModel):
    """Finished-page plans for one storyboard chunk (unit)."""

    model_config = ConfigDict(extra="ignore")

    unit_id: str = ""
    pages: list[ComicPagePlan] = Field(default_factory=list)
    action_key: str = ""

    @field_validator("unit_id", mode="before")
    @classmethod
    def _coerce_unit_id(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("pages", mode="before")
    @classmethod
    def _coerce_pages(cls, value: Any) -> Any:
        return coerce_model_list(value, ComicPagePlan)


class Storyboard(BaseModel):
    """Return payload of the ``plan_storyboard`` forced function call (one chunk)."""

    model_config = ConfigDict(extra="ignore")

    chapter_id: str
    panels: list[Panel] = Field(default_factory=list)

    @field_validator("chapter_id", mode="before")
    @classmethod
    def _coerce_chapter_id(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("panels", mode="before")
    @classmethod
    def _coerce_panels(cls, value: Any) -> Any:
        return coerce_model_list(value, Panel)


class SourceSpan(BaseModel):
    """原文回链：chunk 文本内的字符偏移 + 自洽 text + 章节标识。

    ``start``/``end`` 是传入 ``plan_page_script`` 的同一段 ``chunk`` 文本内字符
    偏移（含/不含），``text`` 由 screenwriter 在 ``PageScript.model_validate`` 后
    服务端反推为 ``chunk[start:end]``，保证与切片自洽；``chapter_id`` 来自
    ``Storyboard.chapter_id``。
    """

    model_config = ConfigDict(extra="ignore")

    start: int  # chunk 文本字符偏移（含）
    end: int  # chunk 文本字符偏移（不含）
    text: str = ""  # 服务端反推 = chunk[start:end]
    chapter_id: str = ""  # 来自 board.chapter_id


class CausalLink(BaseModel):
    """单条因果：cause/effect 两端语义 + 可选原文 span。"""

    model_config = ConfigDict(extra="ignore")

    cause: str = ""
    effect: str = ""
    cause_span: SourceSpan | None = None
    effect_span: SourceSpan | None = None


class PageScriptPage(BaseModel):
    """一页分镜的可选遗留审计元数据（非质量闸门）。"""

    model_config = ConfigDict(extra="ignore")

    page_index: int = 0
    required_information: str = ""  # 该页声称覆盖的关键信息（遗留审计字段）
    causal_links: list[CausalLink] = Field(default_factory=list)
    source_spans: list[SourceSpan] = Field(default_factory=list)
    panel_ids: list[str] = Field(default_factory=list)  # 引用 Storyboard.panel_id


class PageScript(BaseModel):
    """一个 chunk 的可选遗留 PageScript 审计产物（storyboard 之后生成；非质量闸门）。"""

    model_config = ConfigDict(extra="ignore")

    chapter_id: str = ""
    pages: list[PageScriptPage] = Field(default_factory=list)
    # 内容审核拒绝页；coverage 仍计入分母，视为未覆盖。
    skipped_pages: list[int] = Field(default_factory=list)


class ChunkCache(BaseModel):
    """Per-chunk cache of panel-era billable chat-API results.

    Holds ``extract_story_elements`` / ``plan_storyboard`` (and optional legacy
    ``page_script``). Finished-page plans live in ``ProjectState.page_cache`` —
    a sibling map — so the default ``finished_page`` mode can skip storyboard
    without stuffing page plans into this panel-era object. Either field here
    may be ``None`` while a chunk is mid-flight; only the missing step is re-run.
    """

    model_config = ConfigDict(extra="ignore")

    elements: StoryElements | None = None
    storyboard: Storyboard | None = None
    # D2 遗留 PageScript 审计元数据；resume 跳过已生成块（不重复计费）。
    page_script: PageScript | None = None
    # Empty on projects written before extract had an action key. A later run
    # stamps the current key and does not call the provider again.
    extract_action_key: str = ""
    storyboard_action_key: str = ""
    # Empty on projects written before page_script had an action key. A later
    # run stamps the current key and does not call the provider again.
    page_script_action_key: str = ""


class CharacterAliasSuggestion(BaseModel):
    """A new character name that likely refers to an already-known character.

    Detected by a cheap heuristic (name-variant / similarity) so the same person
    called by a variant (e.g. ``方鸿渐`` vs ``鸿渐``) is surfaced for human review
    rather than silently forked into a second character (which would spawn a
    duplicate portrait and fracture cross-chapter consistency). Nothing is
    auto-merged — the human decides.
    """

    model_config = ConfigDict(extra="ignore")

    new_name: str
    candidate: str
    reason: str = ""
    # True for high-confidence heuristics (substring / normalized equality).
    # Never auto-merged — UI may highlight as "suggested one-click merge".
    suggested: bool = False


class ModelSnapshot(BaseModel):
    """Model identifiers captured at project creation (for provenance / resume)."""

    model_config = ConfigDict(extra="ignore")

    chat: str = ""
    t2i: str = ""
    i2i: str = ""


class GeneratedPage(BaseModel):
    """A generated finished-page image and its story position."""

    model_config = ConfigDict(extra="ignore")

    local: str
    blank_local: str | None = None
    lettering_version: str = ""
    # The size the provider accepted for this page. A square fallback must be
    # recorded here; a later key has to hash this, not the configured string.
    resolved_size: str = ""
    # Empty until this page is rendered under an action key. A matching key
    # reuses the stored blank.
    render_action_key: str = ""
    # Content hashes of the character portraits supplied as i2i references.
    # A regenerated face invalidates pages and panels recorded under old refs.
    reference_hashes: dict[str, str] = Field(default_factory=dict)
    # Prompt-facing inputs of the render key, without the font digest. A
    # resume compares these so an identity-prompt change repaints the page
    # while a font change only re-letters it. Empty on pages written before
    # the field existed.
    prompt_inputs: list[str] = Field(default_factory=list)
    # "" on pages painted before each reference image was bound to one
    # character. A newer value means the page was painted with that binding.
    reference_binding: str = ""
    page_id: str = ""
    unit_index: int = 0
    page_index: int = 0
    mode: Literal["finished", "finished_lettered", "composed_fallback"] = "finished"
    dialogue: str | None = None
    caption: str | None = None
    sfx: str | None = None

    @field_validator("page_id", mode="before")
    @classmethod
    def _coerce_page_id(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("dialogue", "caption", "sfx", mode="before")
    @classmethod
    def _coerce_lettering(cls, value: Any) -> Any:
        text = coerce_dialogue(value)
        if isinstance(text, str):
            text = text.strip() or None
        return text


class GeneratedPanel(BaseModel):
    """A generated panel and the immutable storyboard position that produced it."""

    model_config = ConfigDict(extra="ignore")

    local: str
    chunk_index: int = 0
    panel_index: int = 0
    # Page position inside the chunk. ``panel_index`` restarts at 0 on every
    # page in ``panel_compose`` mode, so (chunk, panel) cannot express reading
    # order on its own. ``None`` on storyboard/legacy records: the key is still
    # positional there and the web reader falls back to it.
    page_index: int | None = None
    source_panel_id: str = ""
    # Content hashes of the character portraits supplied as i2i references.
    reference_hashes: dict[str, str] = Field(default_factory=dict)
    dialogue: str | None = None
    caption: str | None = None
    sfx: str | None = None
    render_action_key: str = ""
    url: str | None = None
    expires_at: str | None = None

    @field_validator("dialogue", "caption", "sfx", mode="before")
    @classmethod
    def _coerce_lettering(cls, value: Any) -> Any:
        text = coerce_dialogue(value)
        if isinstance(text, str):
            text = text.strip() or None
        return text


class GeneratedAssets(BaseModel):
    """All generated artifacts: character portraits and per-panel images."""

    model_config = ConfigDict(extra="ignore")

    portraits: dict[str, str] = Field(default_factory=dict)
    panels: dict[str, GeneratedPanel] = Field(default_factory=dict)
    pages: dict[str, GeneratedPage] = Field(default_factory=dict)


CharacterStageLiteral = Literal["child", "teen", "adult", "elder", "default"]


class ColorSwatch(BaseModel):
    """A named color entry in the project visual bible palette."""

    model_config = ConfigDict(extra="ignore")

    name: str = ""
    hex: str = ""
    usage: str = ""

    @field_validator("name", "hex", "usage", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)


class ColorBible(BaseModel):
    """Project-locked palette, lighting, and forbidden color directions."""

    model_config = ConfigDict(extra="ignore")

    palette: list[ColorSwatch] = Field(default_factory=list)
    lighting: str = ""
    forbidden: list[str] = Field(default_factory=list)

    @field_validator("palette", mode="before")
    @classmethod
    def _coerce_palette(cls, value: Any) -> Any:
        return coerce_model_list(value, ColorSwatch)

    @field_validator("lighting", mode="before")
    @classmethod
    def _coerce_lighting(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("forbidden", mode="before")
    @classmethod
    def _coerce_forbidden(cls, value: Any) -> Any:
        return coerce_str_list(value)


class CharacterStage(BaseModel):
    """Age- or context-specific appearance lock for a canonical character."""

    model_config = ConfigDict(extra="ignore")

    stage: CharacterStageLiteral = "default"
    timeline: Literal["present", "past", "liminal", ""] = Field(
        default="",
        description=(
            "Time of the source evidence. Separate the same life stage at different times; "
            "leave clothing and hair empty unless stated for that time."
        ),
        exclude_if=lambda value: not value,
    )
    appearance: Appearance = Field(default_factory=Appearance)
    outfit_lock: str = ""
    hair_lock: str = ""
    age_look: str = ""
    portrait_key: str = ""

    @field_validator("appearance", mode="before")
    @classmethod
    def _coerce_appearance(cls, value: Any) -> Any:
        value = coerce_jsonish(value)
        if value is None or value == "" or value == []:
            return {}
        if isinstance(value, str):
            return {"distinguishing": value}
        return value

    @field_validator("outfit_lock", "hair_lock", "age_look", "portrait_key", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)


GenderLiteral = Literal["male", "female", "nonbinary", "unknown"]


class CharacterCanon(BaseModel):
    """Canonical character identity with shared face lock and optional stages."""

    model_config = ConfigDict(extra="ignore")

    canonical_name: str
    aliases: list[str] = Field(default_factory=list)
    face_lock: str = ""
    palette_notes: str = ""
    stages: list[CharacterStage] = Field(default_factory=list)
    role: str = ""
    gender: GenderLiteral = "unknown"
    narrative_function: str = ""
    # Verbatim source quotes grounding this canonical identity. Populated by
    # the pipeline from the extraction assets so reconcile never drops the
    # source fidelity evidence. Defaults empty so legacy data still loads.
    appearance_evidence: list[EvidenceQuote] = Field(default_factory=list)

    @field_validator(
        "canonical_name",
        "face_lock",
        "palette_notes",
        "role",
        "narrative_function",
        mode="before",
    )
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("gender", mode="before")
    @classmethod
    def _coerce_gender(cls, value: Any) -> Any:
        text = coerce_str(value).strip().casefold()
        if text in {"male", "female", "nonbinary", "unknown"}:
            return text
        if not text:
            return "unknown"
        return "unknown"

    @field_validator("aliases", mode="before")
    @classmethod
    def _coerce_aliases(cls, value: Any) -> Any:
        return coerce_str_list(value)

    @field_validator("stages", mode="before")
    @classmethod
    def _coerce_stages(cls, value: Any) -> Any:
        return coerce_model_list(value, CharacterStage)


class VisualBible(BaseModel):
    """Project-level style, color, and canonical character locks."""

    model_config = ConfigDict(extra="ignore")

    version: str = "bible_v1"
    style_guide: str = ""
    era: str = ""
    era_forbidden_wardrobe: list[str] = Field(default_factory=list)
    color: ColorBible = Field(default_factory=ColorBible)
    characters: dict[str, CharacterCanon] = Field(default_factory=dict)
    sheet_ref_local: str | None = None
    content_hash: str = ""

    @field_validator("version", "style_guide", "era", "content_hash", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("era_forbidden_wardrobe", mode="before")
    @classmethod
    def _coerce_era_forbidden_wardrobe(cls, value: Any) -> Any:
        return coerce_str_list(value)

    @field_validator("color", mode="before")
    @classmethod
    def _coerce_color(cls, value: Any) -> Any:
        value = coerce_jsonish(value)
        if value is None or value == "":
            return {}
        return value

    @field_validator("sheet_ref_local", mode="before")
    @classmethod
    def _coerce_sheet_ref_local(cls, value: Any) -> Any:
        if value is None or value == "":
            return None
        text = coerce_str(value).strip()
        return text or None


class VisualBibleMerge(BaseModel):
    """High- or low-confidence alias merge suggestion from bible reconcile."""

    model_config = ConfigDict(extra="ignore")

    alias: str
    canonical: str
    confidence: Literal["high", "low"]
    reason: str = ""

    @field_validator("alias", "canonical", "reason", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)


class VisualBibleStageLink(BaseModel):
    """Attach an age-stage identity under an existing canonical character."""

    model_config = ConfigDict(extra="ignore")

    name: str
    stage: CharacterStageLiteral
    of_canonical: str
    reason: str = ""

    @field_validator("name", "of_canonical", "reason", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)


class VisualBibleKeep(BaseModel):
    """A new name that should remain an independent canonical character."""

    model_config = ConfigDict(extra="ignore")

    name: str
    reason: str = ""

    @field_validator("name", "reason", mode="before")
    @classmethod
    def _coerce_text_fields(cls, value: Any) -> Any:
        return coerce_str(value)


class VisualBibleReconcileResult(BaseModel):
    """LLM tool payload for bible create/update."""

    model_config = ConfigDict(extra="ignore")

    merges: list[VisualBibleMerge] = Field(default_factory=list)
    stages: list[VisualBibleStageLink] = Field(default_factory=list)
    keeps: list[VisualBibleKeep] = Field(default_factory=list)
    color_patches: list[ColorSwatch] = Field(default_factory=list)
    style_guide: str = ""
    era: str = ""
    era_forbidden_wardrobe: list[str] = Field(default_factory=list)
    color: ColorBible | None = None
    canons: list[CharacterCanon] = Field(default_factory=list)

    @field_validator("merges", mode="before")
    @classmethod
    def _coerce_merges(cls, value: Any) -> Any:
        return coerce_model_list(value, VisualBibleMerge)

    @field_validator("stages", mode="before")
    @classmethod
    def _coerce_stages(cls, value: Any) -> Any:
        return coerce_model_list(value, VisualBibleStageLink)

    @field_validator("keeps", mode="before")
    @classmethod
    def _coerce_keeps(cls, value: Any) -> Any:
        return coerce_model_list(value, VisualBibleKeep)

    @field_validator("color_patches", mode="before")
    @classmethod
    def _coerce_color_patches(cls, value: Any) -> Any:
        return coerce_model_list(value, ColorSwatch)

    @field_validator("style_guide", "era", mode="before")
    @classmethod
    def _coerce_style_guide(cls, value: Any) -> Any:
        return coerce_str(value)

    @field_validator("era_forbidden_wardrobe", mode="before")
    @classmethod
    def _coerce_era_forbidden_wardrobe(cls, value: Any) -> Any:
        return coerce_str_list(value)

    @field_validator("color", mode="before")
    @classmethod
    def _coerce_color(cls, value: Any) -> Any:
        value = coerce_jsonish(value)
        if value is None or value == "":
            return None
        return value

    @field_validator("canons", mode="before")
    @classmethod
    def _coerce_canons(cls, value: Any) -> Any:
        return coerce_model_list(value, CharacterCanon)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat()


class Tombstone(BaseModel):
    """A page that terminally failed and must not be retried blindly.

    Design §6: a content-policy rejection produces no artifact, so a
    content-addressed pipeline would see no record, retry next run, get
    rejected again, and burn one image call per rejected page on every resume.
    The tombstone records ``outcome``/``reason`` so a rejection counts as a
    **hit**; only an explicit human override clears it (§7 ``rebuild``).

    Field names follow the manifest schema in §6. ``stage`` uses the manifest's
    dotted stage id (``render.page``) rather than a ``Stage`` enum value, so the
    eventual manifest can absorb this record without a rename.
    """

    model_config = ConfigDict(extra="ignore")

    outcome: str = "rejected"
    reason: str = ""
    stage: str = ""
    created_at: str = Field(default_factory=_now_iso)


# The heavy planning caches travel in the sibling ``cache.json`` so the
# ``state.json`` checkpoint stays small enough to write on the render hot path
# (two-part state design, 2026-10-19).
CACHE_FILE_NAME = "cache.json"

# ``state.json`` schema version. 1 is the implicit version of every file written
# before the field existed; 2 adds the field itself and carries unknown top-level
# fields through a save instead of deleting them. A reader records the version it
# wrote, so a downgrade is visible instead of silent.
STATE_SCHEMA_VERSION = 2
_CACHE_FIELDS = (
    "chunk_cache",
    "page_cache",
    "beat_cache",
    "visual_bible",
    "source_units",
    "adaptation_plans",
)


def _atomic_write_text(path: Path, payload: str) -> None:
    """Write ``payload`` to ``path`` atomically (temp + fsync + replace)."""
    from core.comic.atomic import atomic_write_text

    atomic_write_text(path, payload)


class ProjectCaches(BaseModel):
    """Heavy planning data persisted to the sibling ``cache.json``.

    These are the billable-to-recompute chat-stage outputs plus the derived
    source slices and adaptation plans. They are caches in the strict sense:
    losing the file costs a re-plan under the same action keys, and never
    touches the authoritative human state kept in ``state.json``. A cache file
    is the steady state from the first full save on; a pre-split ``state.json``
    that still carries them inline loads through the same code path.
    """

    model_config = ConfigDict(extra="ignore")

    chunk_cache: dict[str, ChunkCache] = Field(default_factory=dict)
    page_cache: dict[str, ComicPagePlanSet] = Field(default_factory=dict)
    beat_cache: dict[str, KeyBeatSet] = Field(default_factory=dict)
    visual_bible: VisualBible | None = None
    source_units: list[SourceUnit] = Field(default_factory=list)
    adaptation_plans: dict[str, AdaptationPlan] = Field(default_factory=dict)


# ``ProjectState.portrait_anchors`` value that no real anchor (a sha256 digest)
# can equal: the next run redraws that portrait, i2i on its current face.
PORTRAIT_REDRAW_REQUESTED = "redraw-requested"


class ProjectState(BaseModel):
    """Resumable project state persisted between stages.

    The checkpoint goes to ``state.json``; the four heavy planning caches go
    to the sibling ``cache.json`` (see ``ProjectCaches``).
    """

    model_config = ConfigDict(extra="ignore")

    # Stamped on every save. Read back so a newer file opened by older code is
    # reported instead of being silently interpreted as current.
    schema_version: int = 1
    # Top-level keys this build does not understand, captured at load and merged
    # back at save. Never serialized as a field: it is a carrier, not state.
    _preserved_unknown_fields: dict[str, Any] = PrivateAttr(default_factory=dict)

    project_id: str
    source_file: str = ""
    source_fingerprint: str = ""
    structure_fingerprint: str = ""
    render_fingerprint: str = ""
    # Planning budget. B / 8 is the historical default, so an older state.json
    # loads as the tier generate used before density was stored.
    density: Literal["A", "B", "C"] = "B"
    panels_per_chunk: int = 8
    # Positional slices of the normalized source. Empty on states saved before
    # the records existed; the next run fills them without a new chat call.
    source_units: list[SourceUnit] = Field(default_factory=list)
    # Per source unit. Empty until a run copies key beats into the unit that
    # contains their chunk. The plans do not enter a fingerprint.
    adaptation_plans: dict[str, AdaptationPlan] = Field(default_factory=dict)
    created_at: str = Field(default_factory=_now_iso)
    model_snapshot: ModelSnapshot = Field(default_factory=ModelSnapshot)
    stage: Stage = "extract"
    characters: dict[str, CharacterAsset] = Field(default_factory=dict)

    @field_validator("characters", mode="before")
    @classmethod
    def _drop_non_character_state(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        return {
            name: entry
            for name, entry in value.items()
            if not (isinstance(entry, dict) and is_non_character_payload(entry))
        }

    # Cross-chunk scene/location registry (exact-name merge).
    settings: dict[str, Setting] = Field(default_factory=dict)
    chunks_done: list[str] = Field(default_factory=list)
    # Dedup key set for resume: already-generated panel state keys are skipped on rerun.
    panels_done: list[str] = Field(default_factory=list)
    # Panel state keys that must be redrawn (e.g. after an alias merge).
    stale_panels: list[str] = Field(default_factory=list)
    # Panels rejected by the upstream content filter; recorded (not regenerated)
    # so a rerun stays honest about what was skipped instead of retrying blindly.
    skipped: list[str] = Field(default_factory=list)
    # Whole chunks whose text was rejected by the upstream content filter during
    # extraction/storyboard/portrait; recorded so a rerun stays honest about them.
    skipped_chunks: list[str] = Field(default_factory=list)
    # Cross-chapter character-name variants flagged for human review (no auto-merge).
    # Populated by the alias detector so a person called by a variant name is not
    # silently forked into a second character.
    needs_review: list[CharacterAliasSuggestion] = Field(default_factory=list)
    # Pairs a person dismissed. Absence from ``needs_review`` is not enough:
    # the detector would offer the same pair again after a re-extract.
    dismissed_aliases: list[CharacterAliasSuggestion] = Field(default_factory=list)
    # Pairs a person merged. The alias row is derivable and disappears with the
    # projection; this record is what folds the two names again on re-extract.
    merged_aliases: list[CharacterAliasSuggestion] = Field(default_factory=list)
    # Per-chunk cache of extraction + storyboard results so a resume reuses them
    # instead of re-calling the (billable) chat API for already-planned chunks.
    chunk_cache: dict[str, ChunkCache] = Field(default_factory=dict)
    render_mode: RenderMode = "panel_compose"
    page_cache: dict[str, ComicPagePlanSet] = Field(default_factory=dict)
    beat_cache: dict[str, KeyBeatSet] = Field(default_factory=dict)
    pages_done: list[str] = Field(default_factory=list)
    stale_pages: list[str] = Field(default_factory=list)
    # Pages rejected by the upstream content filter, recorded so a rerun stays
    # honest instead of retrying blindly. Superseded by ``tombstones`` below,
    # which additionally carries the reason; kept for the legacy skip set.
    skipped_pages: list[str] = Field(default_factory=list)
    # Configured page size the provider rejected. The next render starts at the
    # square fallback and does not pay for the rejected size again.
    rejected_page_size: str = ""
    # Same record for panel_compose: the configured panel/shape size the
    # provider refused, so later panels skip it instead of paying twice.
    rejected_panel_size: str = ""
    # Phase 0f: minimal tombstone, keyed by page state key. §6 requires a
    # rejection to be a *hit* on resume (no external call re-issued), with its
    # ``outcome``/``reason`` preserved so a human can audit and override it.
    tombstones: dict[str, Tombstone] = Field(default_factory=dict)
    generated: GeneratedAssets = Field(default_factory=GeneratedAssets)
    visual_bible: VisualBible | None = None
    # Per-chunk bible keys. Empty until that chunk is reconciled under an
    # action key. A later run with the same chunk stamps the key and does not
    # call the provider again.
    bible_action_keys: dict[str, str] = Field(default_factory=dict)
    # Per character row: the identity anchor its on-disk portrait was drawn
    # under (name + image model). Prompt and style text never enter it, so a
    # drawn face is kept across chunks. Lives here, not on
    # ``CharacterAsset``, because character rows are serialized into chat
    # requests and runtime bookkeeping must not change those bytes.
    portrait_anchors: dict[str, str] = Field(default_factory=dict)
    errors: str = "logs/errors.jsonl"
    active_elapsed_seconds: float = 0.0

    def save(self, path: str | Path, *, caches: bool = True) -> None:
        """Persist state atomically, so interruption cannot truncate ``state.json``.

        ``caches=True`` (the default) writes the heavy planning caches to the
        sibling ``cache.json`` first and then ``state.json`` without them: a
        crash between the two writes leaves the cache ahead of the checkpoint,
        which is safe on resume (completed stage caches are reused, nothing the
        checkpoint recorded is re-run). ``caches=False`` writes ``state.json``
        alone — for the render hot path, where no heavy field has changed since
        the last full save.
        """
        p = Path(path)
        if caches:
            payload = ProjectCaches(
                **{name: getattr(self, name) for name in _CACHE_FIELDS}
            ).model_dump_json(indent=2)
            _atomic_write_text(p.parent / CACHE_FILE_NAME, payload)
        # Never lower the stamp: a file written by a newer build is preserved as
        # far as this build understands it, and claiming the older version would
        # hide that a downgrade happened.
        self.schema_version = max(self.schema_version, STATE_SCHEMA_VERSION)
        document = self.model_dump_json(indent=2, exclude=set(_CACHE_FIELDS))
        if self._preserved_unknown_fields:
            # ``extra="ignore"`` drops unknown keys at validation time. Without
            # putting them back here, opening a newer ``state.json`` once would
            # delete those fields permanently on the next save.
            merged = json.loads(document)
            for name, value in self._preserved_unknown_fields.items():
                merged.setdefault(name, value)
            document = json.dumps(merged, indent=2, ensure_ascii=False)
        _atomic_write_text(p, document)

    @classmethod
    def load(cls, path: str | Path, *, caches: bool = True) -> "ProjectState":
        """Load and validate state from a ``state.json`` file.

        ``caches=True`` (the default) overlays the sibling ``cache.json`` when
        it exists; when both files carry heavy fields, the cache file wins
        (that state only arises from a crash between the two writes of a full
        save). ``caches=False`` reads the checkpoint only: progress readers
        cannot be blocked by a missing or corrupt ``cache.json``.

        A corrupt ``state.json`` raises, and so does a corrupt ``cache.json``
        for the default load — silently starting from empty caches would
        re-plan the book and can cascade into repaints, which is worse than an
        explicit "delete ``cache.json`` to recompute".
        """
        p = Path(path)
        text = p.read_text(encoding="utf-8")
        state = cls.model_validate_json(text)
        state._capture_unknown_fields(text, source=p)
        if caches:
            cache_path = p.parent / CACHE_FILE_NAME
            if cache_path.is_file():
                merged = ProjectCaches.model_validate_json(cache_path.read_text(encoding="utf-8"))
                for name in _CACHE_FIELDS:
                    setattr(state, name, getattr(merged, name))
        # Phase 0b is a read-time migration, not a caller obligation. Every
        # reader that loads the checkpoint (CLI, Web, supervisor, GC, prune)
        # now sees positional page keys; a pre-0b file cannot silently repaint
        # the book because one call site forgot to migrate.
        state.migrate_legacy_page_keys()
        return state

    def _capture_unknown_fields(self, text: str, *, source: Path) -> None:
        """Remember top-level keys this build does not know, so ``save`` can keep them.

        ``extra="ignore"`` is right at the LLM boundary — a model may add a field
        and rejecting the whole call over it would be worse. It is wrong at the
        persistence boundary: a field written by a newer build would be dropped
        at load and then deleted for good by the next save, with no trace.

        Scope is deliberately top-level only. A new field nested inside a
        sub-model is still lost; that is what ``schema_version`` is for, and
        widening the carrier to nested paths would need the sub-models to opt in.
        """
        try:
            raw = json.loads(text)
        except ValueError:
            return
        if not isinstance(raw, dict):
            return
        known = set(type(self).model_fields)
        unknown = {key: value for key, value in raw.items() if key not in known}
        self._preserved_unknown_fields = unknown
        written = raw.get("schema_version", 1)
        if isinstance(written, int) and written > STATE_SCHEMA_VERSION:
            logger.warning(
                "state.json %s was written with schema v%s but this build reads v%s; "
                "unknown top-level fields are preserved verbatim, not interpreted",
                source,
                written,
                STATE_SCHEMA_VERSION,
            )
        elif unknown:
            logger.warning(
                "state.json %s carries %d field(s) this build does not know (%s); "
                "they are preserved verbatim on the next save",
                source,
                len(unknown),
                ", ".join(sorted(unknown)),
            )

    def migrate_legacy_page_keys(self) -> bool:
        """Rewrite pre-0b ``c{ci:04d}:{page_id}`` page keys to positional keys.

        Phase 0b made page identity positional (§4/§9). ``state.json`` files
        written before that change still carry ``c{ci:04d}:{page_id}`` keys; left
        alone, every recorded page would look un-generated and the next run would
        repaint the whole book — a billable regression, which 0b's "quota risk:
        none" forbids. Page order comes from ``page_cache`` (the same plan order
        the pipeline enumerated), so the rewrite is deterministic and idempotent.

        Keys whose chunk or ``page_id`` is absent from ``page_cache`` are left
        untouched rather than guessed at. ``load()`` calls this automatically.

        A collision keeps the canonical positional record over a rewritten
        legacy one, logs the discarded key, and deduplicates the page lists, so
        migration never silently loses a record without a trace.

        Returns ``True`` when any key was rewritten or a duplicate was removed.
        """
        # chunk index -> {model page_id: positional index}
        index_by_chunk: dict[int, dict[str, int]] = {}
        for cache_key, pageset in self.page_cache.items():
            try:
                chunk_index = int(cache_key)
            except (TypeError, ValueError):
                continue
            positions: dict[str, int] = {}
            for position, plan in enumerate(pageset.pages):
                page_id = plan.page_id
                if not page_id:
                    continue
                if page_id in positions:
                    logger.warning(
                        "duplicate page_id %r in chunk %d; keeping position %d",
                        page_id,
                        chunk_index,
                        positions[page_id],
                    )
                    continue
                positions[page_id] = position
            index_by_chunk[chunk_index] = positions

        def _rewrite(legacy_key: str) -> str:
            if ":" not in legacy_key:
                return legacy_key
            prefix, page_id = legacy_key.split(":", 1)
            if not prefix.startswith("c"):
                return legacy_key
            try:
                chunk_index = int(prefix[1:])
            except ValueError:
                return legacy_key
            position = index_by_chunk.get(chunk_index, {}).get(page_id)
            if position is None:
                return legacy_key
            return f"c{chunk_index:04d}-p{position:04d}"

        changed = False

        def _rewrite_map(name: str, current: dict) -> dict:
            nonlocal changed
            rewritten: dict = {}
            sources: dict[str, str] = {}
            for key in sorted(current):
                record = current[key]
                new_key = _rewrite(key)
                if new_key != key:
                    changed = True
                if new_key in rewritten:
                    existing_source = sources[new_key]
                    # A key that is already positional is canonical. A legacy
                    # alias never displaces it.
                    if new_key == key:
                        logger.warning(
                            "%s key collision: %r replaces %r at %r",
                            name,
                            key,
                            existing_source,
                            new_key,
                        )
                        rewritten[new_key] = record
                        sources[new_key] = key
                    else:
                        logger.warning(
                            "%s key collision: %r discarded at %r (kept %r)",
                            name,
                            key,
                            new_key,
                            existing_source,
                        )
                    continue
                rewritten[new_key] = record
                sources[new_key] = key
            return rewritten

        self.generated.pages = _rewrite_map("generated.pages", self.generated.pages)
        self.tombstones = _rewrite_map("tombstones", self.tombstones)

        for field_name in ("pages_done", "stale_pages", "skipped_pages"):
            current = getattr(self, field_name)
            updated: list[str] = []
            seen: set[str] = set()
            for key in current:
                new_key = _rewrite(key)
                if new_key != key:
                    changed = True
                if new_key in seen:
                    logger.warning("%s duplicate %r at %r; keeping one", field_name, key, new_key)
                    changed = True
                    continue
                seen.add(new_key)
                updated.append(new_key)
            setattr(self, field_name, updated)

        return changed


def to_tool_schema(model: type[BaseModel], name: str, description: str) -> dict:
    """Turn a Pydantic model into an OpenAI/Agnes function-tool definition.

    The model's ``model_json_schema`` becomes the tool's ``parameters``, so the
    forced function call's contract is generated from the same type used to parse
    its result. Runtime-only fields (``SkipJsonSchema``) are excluded automatically.
    """
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": model.model_json_schema(),
        },
    }


class CoverageMetric(BaseModel):
    """单指标的原型覆盖率统计（required/causal/span 复用此结构；非质量闸门）。

    ``coverage_ratio = covered / total``；当 ``total == 0``（无条目）时置 ``1.0``
    表示 vacuous 通过；``passed`` 当且仅当 ``coverage_ratio >= threshold``。
    策略跳过的页面计入 ``total``、不计入 ``covered``。
    """

    model_config = ConfigDict(extra="ignore")

    total: int = 0
    covered: int = 0
    # covered/total；total==0 时 1.0（vacuous）；skipped 页计入 total 不计 covered
    coverage_ratio: float = 0.0
    threshold: float = 0.0
    passed: bool = False  # coverage_ratio >= threshold


class CoverageReport(BaseModel):
    """D2 遗留 PageScript 字段审计报告，落盘 ``coverage_report.json``（原型；非质量闸门）。

    三指标（必含信息覆盖率 / 因果链完整率 / 原文回溯率）各自承载一个
    ``CoverageMetric``；顶层保留兼容字段 ``threshold`` / ``below_threshold_pages``
    / ``overall_passed``。``overall_passed`` 在构造后由调用方按三项 ``passed`` 赋值。
    """

    model_config = ConfigDict(extra="ignore")

    required_coverage: CoverageMetric
    causal_coverage: CoverageMetric
    span_coverage: CoverageMetric
    threshold: float = 0.95  # 单值覆盖时代表统一阈值，否则为 span 阈值
    below_threshold_pages: list[str] = Field(default_factory=list)  # "c0001#chapter_N#p2"
    overall_passed: bool = False  # 三项均 passed
