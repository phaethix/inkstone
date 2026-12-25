"""Separate drawable panel content from lettering reserved for composition."""

import re

_QUOTED = re.compile(
    r"""“[^”]*”|「[^」]*」|『[^』]*』|«[^»]*»|"[^"]*"|‘.*?’(?!\w)|(?<!\w)'.*?'(?!\w)""",
    re.S,
)
_LETTERING_REQUEST = re.compile(
    r"(?i)\b(?:captions?|subtitles?|sentences?|lettering|text|words?|speech balloons?|"
    r"dialogue|sfx|onomatopoeia|sound[- ]?effects?|legible|readable|inscription|salutation|"
    r"title card|says|reads?\s*:)\b"
    r"|\b(?:write|render|draw|show|print|add|display)\b.*\bletters?\b"
    r"|字幕|旁白|台词|拟声词|音效字|题字|文字|字样|可读|写着|最后一句"
)
_WRITING = re.compile(
    r"\b(?:letter|letters|handwrit(?:ing|ten)|hand-written|written|writing|paper|"
    r"missive|envelope|postcard|note(?:book)?|diary|journal|manuscript|"
    r"inscription|signature|calligraphy|document|telegram|words?|text|"
    r"sign|signs|letterhead|lettering|glyphs?|digits?|numerals?)\b"
    r"|信纸|信件|书信|手写|笔迹|字迹|文字|书写|纸张|题字|字样|数字",
    re.I,
)


_BLANK_SURFACE = re.compile(
    r"(?i)\b(?:blank|unmarked)\b"
    r"|\b(?:no|without)\s+(?:any\s+)?(?:writing|written\s+characters|text|letters|marks)\b"
    r"|\bnothing written\b"
    r"|\bno signature\b|\bno stamp\b"
    r"|空白|没写字|没有字|无字|不写字|无署名|没有写上寄信人的地址|连个签名也没有"
)
_HANDWRITTEN_MARKS = re.compile(
    r"(?i)\b(?:handwrit(?:ing|ten)|hand-written|scrawled|scribbled|brush strokes?|"
    r"indecipherable (?:handwritten )?marks|written marks|shaky marks)\b"
    r"|手写|笔迹|字迹|潦草|草草|手写痕迹|无法辨认的[^。；;]{0,12}(?:手写|痕迹|笔迹)"
)
_CONCEALED_STATIONERY = re.compile(
    r"(?i)\b(?:folded|sealed|closed|unopened)\s+(?:letter|envelope|note|packet)s?\b"
    r"|密封|未拆封"
)
_VISIBLE_WRITTEN_STATIONERY = re.compile(
    r"(?i)\b(?:scrawled|scribbled|handwrit(?:ing|ten)|hand-written|manuscript|diary|"
    r"letters?|envelopes?|pages?|sheets?|notes?)\b"
    r"|信件|信纸|信封|封信|笔迹|字迹|手写|潦草|草草"
)
_BLANK_PHRASE = re.compile(
    r"(?i)(?:,\s*)?(?:the\s+)?(?:page|paper|surface|sheet|note|chart)?\s*"
    r"(?:is\s+|was\s+)?(?:completely\s+)?(?:blank|unmarked)\b"
    r"|纸面为空白|为空白|空白"
)


def depicts_writing(text: str) -> bool:
    # "the letter writer" is a person, not a letter in the picture.
    text = re.sub(r"(?i)\b(?:the\s+)?letter[-\s]writer(?:['’]s)?\b", " ", text)
    return bool(_WRITING.search(text))


def blank_surface_claim(text: str) -> bool:
    return bool(_BLANK_SURFACE.search(text or ""))


def handwritten_marks(text: str) -> bool:
    return bool(_HANDWRITTEN_MARKS.search(text or ""))


def visible_written_stationery(text: str) -> bool:
    """Visible handwritten pages, not a folded or sealed prop."""
    blob = re.sub(r"(?i)\b(?:the\s+)?letter[-\s]writer(?:['’]s)?\b", " ", text or "")
    visible_pages = bool(
        re.search(r"(?i)\b(?:scrawled|scribbled|pages?|sheets?|manuscript)\b", blob)
        or re.search(r"信纸|笔迹|字迹|手写|潦草|草草", blob)
    )
    if _CONCEALED_STATIONERY.search(blob) and not visible_pages:
        return False
    return bool(handwritten_marks(blob) or _VISIBLE_WRITTEN_STATIONERY.search(blob))


def surface_is_blank(
    action: str = "",
    setting: str = "",
    source: str = "",
    *,
    flagged: bool = False,
    extra: str = "",
) -> bool:
    """A handwritten or otherwise marked page is not a required blank surface.

    An explicit blank source still wins over decorative marks invented later.
    """
    source = source or ""
    drawn = f"{action} {setting} {extra}"
    if blank_surface_claim(source) and not handwritten_marks(source):
        return True
    # An explicit blank/unmarked action wins over source wording such as 字迹.
    if blank_surface_claim(drawn) and not handwritten_marks(drawn):
        return True
    if (
        handwritten_marks(drawn)
        or handwritten_marks(source)
        or visible_written_stationery(drawn)
        or visible_written_stationery(source)
    ):
        return False
    return bool(flagged or blank_surface_claim(drawn) or blank_surface_claim(source))


def without_blank_claims(text: str) -> str:
    """Drop contradictory blank-surface wording from a written page."""
    original = text or ""
    if not _BLANK_PHRASE.search(original):
        return original
    cleaned = _BLANK_PHRASE.sub(" ", original)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s+,", ",", cleaned)
    cleaned = re.sub(r",\s*,", ",", cleaned)
    return cleaned.strip(" ,;:")


def unquoted(text: str) -> str:
    return _QUOTED.sub(" ", text)


def art_only(text: str) -> str:
    """Keep the physical scene, not instructions for a second lettering pass."""
    text = unquoted(text)
    clauses = re.split(r"[,;。；，\n]|\.\s+|\s+(?:with|and)\s+(?=[^,;.]*\bcaption\b)", text)
    return ", ".join(
        part.strip(" .:")
        for part in clauses
        if part.strip() and not _LETTERING_REQUEST.search(part)
    ).strip(" ,:")


# Strip the payload before splitting clauses: a dictated string may itself
# contain commas. Keep physical counts (e.g. a row of five arches) intact.
_DICTATION = re.compile(
    r"(?i)\b(?:(?:reads|reading|writes?)\b(?!\s+(?:an?|the|eyes?|face|gaze|expression)\b)|"
    r"(?:says|saying|spells out|printed with|labell?ed|marked|numbered)\b|"
    r"(?:(?:\w+\s+)?line(?: of [^:：,;]+)?|message|handwriting|writing|sign|letter)\s*[:：]|"
    r"(?:displays?|renders?|draws?|shows?|prints?|adds?)\s+(?:the\s+)?"
    r"(?:characters?|letters?|digits?|numbers?|text|glyphs?|\d+\b(?!\s+\w))|"
    r"(?:characters?|letters?)\s+(?-i:(?=[A-Z\d]+(?:\W|$)))|"
    r"(?:glyphs?|digits?|numerals?|words?|text|inscription|caption|dialogue)\b|"
    r"numbers?\s*[:#\d])"
    r"|写着|写道|印着|字样|题字|数字"
)


def visual_text(text: str) -> str:
    """Preserve clean grounded paraphrases verbatim, including punctuation."""
    text = text.strip()
    if not (_QUOTED.search(text) or _LETTERING_REQUEST.search(text) or _DICTATION.search(text)):
        return text
    cleaned = unquoted(text)
    parts = []
    for clause in re.split(r"[;；。\n]|\.\s+|\s+—\s+", cleaned):
        physical = _DICTATION.split(clause, maxsplit=1)[0].strip(" ,，.:：")
        physical = re.sub(
            r"(?i)(?:\b(?:add|display|render|print|with|and|the|is)\s*)+$", "", physical
        )
        if part := art_only(physical):
            parts.append(part)
    return "; ".join(parts)
