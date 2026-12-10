"""pause_for and boundary_of (FR-15, FR-18)."""

from __future__ import annotations

import pytest

from voiceloom.config import Settings
from voiceloom.text.pacing import boundary_of, pause_for
from voiceloom.text.split import BOUNDARY_KINDS

S = Settings()


@pytest.mark.parametrize(
    ("brk", "default", "with_500"),
    [
        ("sentence", 350, 500),
        ("line", 350, 500),
        ("question", 450, 600),
        ("ellipsis", 800, 800),
        ("paragraph", 900, 900),
        ("clause", 150, 150),
        ("end", 0, 0),
    ],
)
def test_pause_for_every_kind(brk, default, with_500):
    assert pause_for(brk, S) == default
    assert pause_for(brk, S, None) == default
    assert pause_for(brk, S, 500) == with_500


def test_every_kind_is_covered_and_settings_are_used():
    custom = Settings(pause_ellipsis_ms=700, pause_question_ms=420, pause_sentence_ms=300)
    assert {k: pause_for(k, custom) for k in BOUNDARY_KINDS}["ellipsis"] == 700
    assert pause_for("question", custom) == 420 and pause_for("line", custom) == 300
    assert pause_for("sentence", S, 0) == 0 and pause_for("question", S, 0) == 100
    with pytest.raises(ValueError):
        pause_for("comma", S)


def test_boundary_of():
    assert boundary_of("Is it?") == "question"
    assert boundary_of('She said "why?"  ') == "question"
    assert boundary_of("It is.") == "sentence"
    assert boundary_of("no ending") == "sentence"
    assert boundary_of("Wait...") == "sentence"
