"""Separate drawable panel content from lettering reserved for composition."""

import re

_QUOTED = re.compile(
    r"""“[^”]*”|「[^」]*」|『[^』]*』|«[^»]*»|"[^"]*"|‘.*?’(?!\w)|(?<!\w)'.*?'(?!\w)""",
    re.S,
)
_LETTERING_REQUEST = re.compile(
    r"(?i)\b(?:captions?|subtitles?|sentences?|lettering|text|words?|speech balloons?|"
    r"dialogue|legible|readable|inscription|salutation|title card|says|reads?\s*:)\b"
    r"|\b(?:write|render|draw|show|print|add|display)\b.*\bletters?\b"
    r"|字幕|旁白|台词|题字|文字|字样|可读|写着|最后一句"
)
_WRITING = re.compile(
    r"\b(?:letter|letters|handwrit(?:ing|ten)|hand-written|written|writing|paper|"
    r"missive|envelope|postcard|note(?:book)?|diary|journal|manuscript|"
    r"inscription|signature|calligraphy|document|telegram|words?|text|"
    r"sign|signs|letterhead|lettering|glyphs?|digits?|numerals?)\b"
    r"|信纸|信件|书信|手写|笔迹|字迹|文字|书写|纸张|题字|字样|数字",
    re.I,
)


def depicts_writing(text: str) -> bool:
    # "the letter writer" is a person, not a letter in the picture.
    text = re.sub(r"(?i)\b(?:the\s+)?letter[-\s]writer(?:['’]s)?\b", " ", text)
    return bool(_WRITING.search(text))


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
    r"(?i)\b(?:(?:reads|reading|writes?)\b(?!\s+(?:an?|the)\b)|"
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
