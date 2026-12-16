"""One shot decision: the moment, then the action that depicts it.

The moment is the panel's source beat and caption, in the scene they belong
to. A sentence elsewhere is not this moment because it shares words. Word
overlap, including a cross-script gloss, may show that a sentence says a
word. It is not the decision, and a larger overlap does not win.
"""

from __future__ import annotations

import re

from core.agent.lexicon import accounted

_SENTENCE = re.compile(r"[^.!?。！？\n]+[.!?。！？\n]?")
_FUNCTION = frozenset(
    """
    that this with from into then when were have been while after before
    about their there where which inside outside under over again still
    them your yours
    """.split()
)


def _has_latin(text: str) -> bool:
    return bool(re.search(r"[A-Za-z]", text or ""))


def _has_cjk(text: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", text or ""))


def _scripts_differ(left: str, right: str) -> bool:
    return (_has_latin(left) and not _has_cjk(left) and _has_cjk(right)) or (
        _has_cjk(left) and not _has_latin(left) and _has_latin(right)
    )


def _name_tokens(text: str) -> set[str]:
    """Capitalized words inside a sentence are names, not the event."""
    names: set[str] = set()
    for sentence in re.split(r"[.!?。！？]+", text or ""):
        words = re.findall(r"[A-Za-z]+", sentence.strip())
        for index, word in enumerate(words):
            if index and word[:1].isupper():
                names.add(word.casefold())
    return names


def _known_names(*texts: str) -> set[str]:
    names: set[str] = set()
    for text in texts:
        names |= _name_tokens(text)
    return names


def _content_tokens(text: str) -> set[str]:
    """Event words as they occur, including a name the action itself dropped."""
    words = {word.casefold() for word in re.findall(r"[A-Za-z]{4,}", text or "")}
    words -= _FUNCTION
    words.update(re.findall(r"[\u3400-\u9fff]{2}", text or ""))
    return words


def event_cues(text: str) -> set[str]:
    """Words that can say what happens. Names and function words do not."""
    cues = {word.casefold() for word in re.findall(r"[A-Za-z]{4,}", text or "")}
    cues -= _FUNCTION
    cues -= _name_tokens(text)
    cues.update(re.findall(r"[\u3400-\u9fff]{2}", text or ""))
    return cues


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


def _in_moment(sentence: str, moment: str) -> bool:
    left = (sentence or "").strip()
    right = (moment or "").strip()
    if not left or not right:
        return False
    return left in right or right in left


def _same_script_hits(cues: set[str], sentence: str) -> set[str]:
    words = {word.casefold() for word in re.findall(r"[A-Za-z]{4,}", sentence or "")}
    words.update(re.findall(r"[\u3400-\u9fff]{2}", sentence or ""))
    lowered = (sentence or "").casefold()
    return {cue for cue in cues if cue in words or cue in lowered}


def expressed(cues: set[str], sentence: str, action: str) -> set[str]:
    """Cues this sentence says.

    Across scripts the glossary is a membership hint. The caller does not
    compare how many cues two sentences say.
    """
    if not cues or not sentence:
        return set()
    if _scripts_differ(action, sentence):
        english = {cue for cue in cues if cue.isascii()}
        if english and _has_cjk(sentence):
            return set(accounted(english, sentence))
        return set()
    return _same_script_hits(cues, sentence)


def _retells(cues: set[str], sentence: str) -> bool:
    """True when this sentence states the action's event, not one shared noun."""
    if not cues or not sentence:
        return False
    return cues <= _content_tokens(sentence)


def _other_script(action: str, moment: str, source: str) -> bool:
    if _scripts_differ(action, moment):
        return True
    for sentence in _sentences(source):
        if _in_moment(sentence, moment):
            continue
        if _scripts_differ(action, sentence):
            return True
    return False


def moment_action(source: str, beat: str, caption: str, planned: str) -> str:
    """Keep a paraphrase of this moment. Replace an action that shows another.

    The replacement is the moment's own action. It is not whichever source
    sentence shares more words, and it is not the raw beat when the caption
    has already named the sentence this panel shows.

    Across scripts, a glossary hit is only a hint that a sentence says the
    action's event. A sentence that says it while this moment says none of it
    is another moment. A larger overlap does not win. Inside one script, the
    action is another moment only when that sentence states every event cue.
    A shared garment or place word does not.
    """
    planned = (planned or "").strip()
    if not planned:
        return planned
    moment = moment_text(beat, caption)
    if not moment:
        return planned
    cues = event_cues(planned) - _known_names(planned, source, moment)
    if not cues:
        return planned
    if _other_script(planned, moment, source):
        moment_hits = expressed(cues, moment, planned)
        elsewhere: set[str] = set()
        for sentence in _sentences(source):
            if _in_moment(sentence, moment):
                continue
            elsewhere |= expressed(cues, sentence, planned)
        # Membership, not a count: another moment says the event and this one
        # does not. Hits on both sides stay with the planned paraphrase.
        if elsewhere - moment_hits and not moment_hits:
            return action_of_moment(beat, caption) or planned
        return planned
    if _retells(cues, moment):
        return planned
    for sentence in _sentences(source):
        if _in_moment(sentence, moment):
            continue
        if _retells(cues, sentence):
            return action_of_moment(beat, caption) or planned
    return planned


def depicts_moment(source: str, beat: str, caption: str, action: str) -> bool:
    """Whether this text depicts the beat and caption, not another sentence."""
    text = (action or "").strip()
    if not text:
        return False
    return moment_action(source, beat, caption, text) == text
