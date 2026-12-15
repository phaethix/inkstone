"""Which words of an action a source sentence in the other script accounts for.

The drawing decision is the same count used inside one language: how many of
the action's own content words a sentence says. A place is not a separate
class, and a word this table does not know does not by itself keep or drop
the action. The table is a short-gloss extract of a general dictionary, not a
list of rooms from one book.
"""

from __future__ import annotations

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path

_CJK = re.compile(r"[\u3400-\u9fff]")
# Narrative glue. Segmented whole so a gloss of one character inside them
# (后 inside 后来) is not a second match.
_GRAMMAR = frozenset(
    {
        "后来",
        "然后",
        "于是",
        "因此",
        "所以",
        "但是",
        "可是",
        "因为",
        "如果",
        "虽然",
        "已经",
        "没有",
        "不是",
        "这个",
        "那个",
        "什么",
        "我们",
        "他们",
        "她们",
        "自己",
        "一个",
        "现在",
        "今天",
        "明天",
        "昨天",
        "时候",
        "之后",
        "之前",
        "这天",
        "里面",
    }
)
# Single characters that are grammar, not a content word of the action.
_PARTICLE = frozenset("的了着过在是他她我你不而也与及或把被从对就和呢吗吧啊呀嘛得地")
_DATA = Path(__file__).with_name("data") / "en_zh_gloss.json.gz"


@lru_cache(maxsize=1)
def _load() -> tuple[dict[str, tuple[str, ...]], frozenset[str], frozenset[str]]:
    with gzip.open(_DATA, "rt", encoding="utf-8") as handle:
        raw = json.load(handle)
    table = {key: tuple(values) for key, values in raw.items()}
    multi = set(_GRAMMAR)
    singles: set[str] = set()
    for values in table.values():
        for value in values:
            if len(value) >= 2:
                multi.add(value)
            elif value not in _PARTICLE:
                singles.add(value)
    return table, frozenset(multi), frozenset(singles)


def _stem(word: str) -> str:
    """Undo a regular English inflection so ``buys`` finds ``buy``."""
    if word.endswith("ies") and len(word) >= 5:
        return word[:-3] + "y"
    if word.endswith("ing") and len(word) >= 6:
        base = word[:-3]
    elif word.endswith("ed") and len(word) >= 5:
        base = word[:-2]
    elif word.endswith("es") and len(word) >= 4:
        return word[:-2]
    elif word.endswith("s") and not word.endswith("ss") and len(word) >= 4:
        return word[:-1]
    else:
        return word
    if len(base) >= 3 and base[-1] == base[-2] and base[-1] not in "aeiou":
        return base[:-1]
    return base


def _forms(word: str) -> set[str]:
    table, _, _ = _load()
    found = set(table.get(word, ()))
    stem = _stem(word)
    if stem != word:
        found.update(table.get(stem, ()))
    return found


def _segment(sentence: str) -> list[str]:
    """Longest glossary or grammar word, then a leftover content character."""
    _, multi, singles = _load()
    tokens: list[str] = []
    index = 0
    length = len(sentence)
    while index < length:
        if _CJK.match(sentence[index]) is None:
            index += 1
            continue
        matched = ""
        for size in range(4, 1, -1):
            piece = sentence[index : index + size]
            if len(piece) != size or piece not in multi:
                continue
            if all(_CJK.match(char) for char in piece):
                matched = piece
                break
        if matched:
            tokens.append(matched)
            index += len(matched)
            continue
        if sentence[index] in singles:
            tokens.append(sentence[index])
        index += 1
    return tokens


def accounted(words: set[str], sentence: str) -> set[str]:
    """Content words of an English action that this Chinese sentence says.

    A word with no gloss is not counted. It does not vote to keep the action,
    and it does not vote to drop it. The caller compares how many words the
    beat accounts for with how many a later sentence accounts for.
    """
    if not words or not sentence or _CJK.search(sentence) is None:
        return set()
    tokens = set(_segment(sentence))
    if not tokens:
        return set()
    found: set[str] = set()
    for word in words:
        if not word.isascii() or not word.isalpha():
            continue
        if _forms(word) & tokens:
            found.add(word)
    return found
