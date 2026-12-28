"""Text-provider interface.

The default provider is extractive and fully offline: it selects and orders
sentences that already exist in the sources, so every claim in a report can
be traced to a citation. A real LLM provider can implement the same protocol
later; nothing else in the system needs to change. No API key is required
for the default path, and no model output is faked.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .text import keywords, score_sentence


@runtime_checkable
class TextProvider(Protocol):
    """What the agents need from a language backend."""

    name: str

    def summarize(self, sentences: list[str], focus: str, max_sentences: int) -> list[str]:
        """Return up to ``max_sentences`` sentences about ``focus``, best first."""
        ...


class ExtractiveProvider:
    """Deterministic extractive summarizer over source sentences."""

    name = "extractive-offline"

    def summarize(self, sentences: list[str], focus: str, max_sentences: int) -> list[str]:
        terms = keywords(focus)
        scored = [(score_sentence(s, terms), index, s) for index, s in enumerate(sentences)]
        scored = [item for item in scored if item[0] > 0]
        # Best score first; original order breaks ties, so output is stable.
        scored.sort(key=lambda item: (-item[0], item[1]))
        chosen: list[str] = []
        seen: set[str] = set()
        for _, _, sentence in scored:
            key = sentence.lower()
            if key in seen:
                continue
            seen.add(key)
            chosen.append(sentence)
            if len(chosen) >= max_sentences:
                break
        return chosen
