"""Pause after each script boundary (FR-15) and the boundary implied by a text's ending (FR-18)."""

from __future__ import annotations

from typing import Any

from voiceloom.text.split import BOUNDARY_KINDS, sentence_boundary

QUESTION_EXTRA_MS = 100


def pause_for(brk: str, settings: Any, pause_ms: int | None = None) -> int:
    """Milliseconds of silence after a piece whose boundary is `brk`.

    A generation's `pause_ms` replaces the sentence/line pause and makes the question pause `pause_ms + 100`;
    ellipsis, paragraph and clause keep their settings; `end` is always 0."""
    if brk not in BOUNDARY_KINDS:
        raise ValueError(f"unknown boundary kind: {brk!r}")
    if brk == "end":
        return 0
    if brk in ("sentence", "line"):
        return int(pause_ms) if pause_ms is not None else int(settings.pause_sentence_ms)
    if brk == "question":
        return int(pause_ms) + QUESTION_EXTRA_MS if pause_ms is not None else int(settings.pause_question_ms)
    return int(getattr(settings, f"pause_{brk}_ms"))


def boundary_of(text: str) -> str:
    """`question` when the text ends in "?" (before any closing quote or bracket), else `sentence`."""
    return sentence_boundary(text)
