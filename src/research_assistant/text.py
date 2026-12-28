"""Small deterministic text helpers. No external dependencies."""

from __future__ import annotations

import re
from collections import Counter

STOPWORDS = frozenset(
    """
    a about above after again against all am an and any are as at be because
    been before being below between both but by can could did do does doing
    down during each few for from further had has have having he her here hers
    herself him himself his how i if in into is it its itself just me more
    most my myself no nor not now of off on once only or other our ours
    ourselves out over own same she should so some such than that the their
    theirs them themselves then there these they this those through to too
    under until up very was we were what when where which while who whom why
    will with would you your yours yourself yourselves should would could
    """.split()
)

_WORD_RE = re.compile(r"[a-z0-9][a-z0-9\-']*")
_SENTENCE_RE = re.compile(r"[^.!?]+[.!?]")


def tokenize(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def keywords(text: str, limit: int = 12) -> list[str]:
    """Most frequent meaningful words, in frequency then alphabetical order."""
    counts = Counter(w for w in tokenize(text) if w not in STOPWORDS and len(w) > 2)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [word for word, _ in ranked[:limit]]


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", text).strip()
    sentences = [s.strip() for s in _SENTENCE_RE.findall(cleaned)]
    return [s for s in sentences if len(s.split()) >= 5]


def score_sentence(sentence: str, terms: list[str]) -> float:
    """Overlap score: distinct query terms present, weighted by rarity in-sentence."""
    words = set(tokenize(sentence))
    if not words or not terms:
        return 0.0
    hits = [t for t in terms if t in words]
    return len(set(hits)) + 0.1 * len(hits)
