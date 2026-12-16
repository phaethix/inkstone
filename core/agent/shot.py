"""One shot decision: the moment this panel depicts, then its drawable action.

The moment is the panel's source beat and caption. A planned action belongs to
another moment only when its physical clauses are the wording of one other
source sentence. Word overlap, a glossary hit, and a larger shared vocabulary
are not the decision. A paraphrase stays even when the words do not overlap,
including a paraphrase in another script. A quotation, an age sentence, and a
feeling sentence are not the drawn action. The replacement is this moment's
own drawable action, never the other sentence and never the raw quotation.
"""

from __future__ import annotations

import re

_SENTENCE = re.compile(r"[^.!?。！？\n]+[.!?。！？\n]?")
_QUOTED = re.compile(r"“[^”]*”|「[^」]*」|\"[^\"]*\"|‘[^’]*’|(?<!\w)'[^']*'")
_CLAUSE = re.compile(r"\s*(?:;|；)\s*|\s+(?:and|while)\s+|并且|同时", re.I)
_AGE = re.compile(
    r"(?i)\b\d{1,3}\s*[- ]?\s*(?:years?\s+old|year-old)\b|\baged?\s+\d{1,3}\b|\d{1,3}\s*岁"
)
_FEELING = re.compile(r"(?i)\b(?:feel(?:s|ing)?|felt|afraid|fear(?:s|ed)?)\b|感到|觉得|害怕|恐惧")
_COPULA = re.compile(r"(?i)\b(?:is|am|are|was|were|been|be|being|seem(?:s|ed)?|appear(?:s|ed)?)\b")
# A finite verb shows the clause is not only an age or a feeling. A noun that
# ends in -ing, such as a landing, is not a verb and does not keep the clause.
_FINITE = re.compile(r"(?i)\b[a-z]{3,}(?:ed|es)\b|\b[a-z]{4,}s\b")
_IRREGULAR = re.compile(
    r"(?i)\b(?:sat|sits|stood|went|came|lay|held|bought|brought|took|gave|"
    r"ran|saw|left|found|got|spoke|told|began|fed|rode|wore|made|said)\b"
)
_CJK_PRONOUN = re.compile(r"[他她我你您它其这那的了着过是在有]")


def _sentences(source: str) -> list[str]:
    return [
        match.group(0).strip()
        for match in _SENTENCE.finditer(source or "")
        if match.group(0).strip()
    ]


def action_of_moment(beat: str, caption: str) -> str:
    """The action this moment shows.

    A caption that is one sentence inside a longer beat names that sentence.
    The rest of the passage is not pasted in because it is also source text.
    """
    beat = (beat or "").strip()
    caption = (caption or "").strip()
    if caption and beat and caption != beat and caption in beat:
        return caption
    return beat or caption


def moment_text(beat: str, caption: str) -> str:
    """The beat and caption sentences that are this moment."""
    chosen = action_of_moment(beat, caption)
    parts = [chosen] if chosen else []
    for extra in (beat, caption):
        text = (extra or "").strip()
        if text and text not in parts and not any(text in part or part in text for part in parts):
            parts.append(text)
    return "\n".join(parts)


def _span(text: str) -> str:
    """Wording with quotes, case, and punctuation removed."""
    text = _QUOTED.sub(" ", text or "")
    text = text.casefold()
    text = re.sub(r"[^a-z0-9\u3400-\u9fff]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _clauses(text: str) -> list[str]:
    return [part.strip() for part in _CLAUSE.split(text or "") if part.strip()]


def _cjk_residue(text: str) -> int:
    """CJK characters left after pronouns. English residue does not count."""
    stripped = _CJK_PRONOUN.sub("", text or "")
    return len(re.findall(r"[\u3400-\u9fff]", stripped))


def _has_action_verb(text: str) -> bool:
    if _IRREGULAR.search(text or ""):
        return True
    return bool(_FINITE.search(text or ""))


def _age_only(clause: str) -> bool:
    if not _AGE.search(clause or ""):
        return False
    rest = _COPULA.sub(" ", _AGE.sub(" ", clause))
    if _has_action_verb(rest):
        return False
    return _cjk_residue(rest) < 2


def _feeling_only(clause: str) -> bool:
    if not _FEELING.search(clause or ""):
        return False
    rest = _COPULA.sub(" ", _FEELING.sub(" ", clause))
    if _has_action_verb(rest):
        return False
    return _cjk_residue(rest) < 2


def _drawable(text: str) -> str:
    """Drop a quotation, an age sentence, and a feeling sentence.

    A speech frame that introduces a quotation stays. A clause that also
    narrates a physical action stays. "fill the frame" stays: a clause does
    not have to contain a verb to be drawn.
    """
    raw = (text or "").strip()
    if not raw:
        return ""
    stripped = re.sub(r"\s+", " ", _QUOTED.sub(" ", raw)).strip()
    kept: list[str] = []
    dropped = stripped != raw
    for clause in _clauses(stripped):
        cleaned = clause.strip(" ,;；.。")
        if not cleaned or not re.search(r"[A-Za-z\u3400-\u9fff]", cleaned):
            dropped = True
            continue
        if _age_only(cleaned) or _feeling_only(cleaned):
            dropped = True
            continue
        kept.append(cleaned)
    if not kept:
        return ""
    if not dropped:
        return raw
    return " and ".join(kept)


def _physical_clauses(text: str) -> list[str]:
    """Clauses long enough that their wording can identify one sentence."""
    found: list[str] = []
    for clause in _clauses(_QUOTED.sub(" ", text or "")):
        if _age_only(clause) or _feeling_only(clause):
            continue
        span = _span(clause)
        if len(span) >= 8:
            found.append(span)
    return found


def _in_moment(sentence: str, moment: str) -> bool:
    left = _span(sentence)
    right = _span(moment)
    if not left or not right:
        return False
    return left in right or right in left


def _other_sentence(source: str, moment: str, planned: str) -> str:
    """The one other sentence whose wording is this action, or empty.

    Containment is the sentence as written. Overlap, a gloss, and a shared
    noun do not count. Two sentences that both contain the wording are not
    a decision.
    """
    if not _span(moment):
        return ""
    clauses = _physical_clauses(planned)
    if not clauses:
        return ""
    found = ""
    for sentence in _sentences(source):
        if _in_moment(sentence, moment):
            continue
        span = _span(sentence)
        if not span or not all(clause in span for clause in clauses):
            continue
        if found:
            return ""
        found = sentence.strip()
    return found


def _pinned(beat: str, caption: str, focal: str) -> bool:
    caption = (caption or "").strip()
    focal = (focal or "").strip()
    if not caption or not focal:
        return False
    return caption in focal or focal in caption


def settle_moment(source: str, beat: str, caption: str, planned: str) -> tuple[str, str]:
    """The source span this panel shows, and the drawable action of that span.

    The caption names the moment when it is that span. An action that is
    another sentence's wording keeps that sentence as the span only when the
    caption does not pin a different moment. An omitted beat that a word score
    filled in is the same kind of span: the action's own sentence replaces it
    when the caption does not pin. The drawn action is never the other
    sentence pasted over a pinned moment, and it is never a quotation, an age,
    or a feeling.
    """
    planned = (planned or "").strip()
    beat = (beat or "").strip()
    caption = (caption or "").strip()
    focal = (action_of_moment(beat, caption) or beat or caption).strip()
    pinned = _pinned(beat, caption, focal)
    other = _other_sentence(source, focal, planned)
    drawn_planned = _drawable(planned)
    if other and pinned:
        return focal, _drawable(focal)
    if other:
        return other, drawn_planned
    if drawn_planned:
        return focal, drawn_planned
    return focal, _drawable(focal)


def moment_action(source: str, beat: str, caption: str, planned: str) -> str:
    """The drawable action of the moment ``settle_moment`` chooses."""
    _span_text, drawn = settle_moment(source, beat, caption, planned)
    return drawn


def depicts_moment(source: str, beat: str, caption: str, action: str) -> bool:
    """Whether this text depicts the beat and caption, not another sentence.

    Empty text, a quotation, an age sentence, and a feeling sentence do not
    depict a drawable action. A paraphrase does, even with no shared words.
    Another sentence's wording does not.
    """
    text = (action or "").strip()
    if not text or not _drawable(text):
        return False
    moment = action_of_moment(beat, caption) or (beat or "").strip() or (caption or "").strip()
    return not _other_sentence(source, moment, text)
