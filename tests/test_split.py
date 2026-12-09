"""Sentence splitter (FR-7, AC-3)."""

from __future__ import annotations

import pytest

from voiceloom.text import split_text


def test_spec_example():
    assert split_text("Dr. Smith paid $3.50. Then he left!\n\nNew para") == [
        "Dr. Smith paid $3.50.",
        "Then he left!",
        "New para",
    ]


TABLE = [
    # abbreviations
    ("Mr. and Mrs. Jones met Prof. Lee at St. Paul's.", ["Mr. and Mrs. Jones met Prof. Lee at St. Paul's."]),
    ("Bring fruit, e.g. apples. Then go.", ["Bring fruit, e.g. apples.", "Then go."]),
    ("I woke at 7 a.m. and left.", ["I woke at 7 a.m. and left."]),
    ("We met at 7 a.m. Then we left.", ["We met at 7 a.m.", "Then we left."]),
    ("Pens, paper, etc. Bring them.", ["Pens, paper, etc.", "Bring them."]),
    ("J. K. Rowling wrote it. It sold.", ["J. K. Rowling wrote it.", "It sold."]),
    ("He lives in the U.S. now.", ["He lives in the U.S. now."]),
    ("See Fig. 3 for details. Done.", ["See Fig. 3 for details.", "Done."]),
    ("It was Jan. 5 already. Cold.", ["It was Jan. 5 already.", "Cold."]),
    ("I said no. Then he left.", ["I said no.", "Then he left."]),
    ("See No. 5 and p. 12 here. Fine.", ["See No. 5 and p. 12 here.", "Fine."]),
    ("He ate a fig. The sun set. We sat.", ["He ate a fig.", "The sun set.", "We sat."]),
    ("Born 3 Mar. 1990 in Leeds. Raised in York.", ["Born 3 Mar. 1990 in Leeds.", "Raised in York."]),
    # decimals and currency
    ("Pi is 3.14159 roughly. Next.", ["Pi is 3.14159 roughly.", "Next."]),
    ("It costs $1,000.25 today. Wow.", ["It costs $1,000.25 today.", "Wow."]),
    ("Version 2.0.1 shipped. Yes.", ["Version 2.0.1 shipped.", "Yes."]),
    ("Prices rose 4.5%. Then fell.", ["Prices rose 4.5%.", "Then fell."]),
    ("It was €3.50. Cheap.", ["It was €3.50.", "Cheap."]),
    # ellipses
    ("Wait... what happened?", ["Wait... what happened?"]),
    ("I thought so... Then it ended.", ["I thought so...", "Then it ended."]),
    ("Well… Maybe.", ["Well…", "Maybe."]),
    # quotes and brackets
    ('"Really?" she asked. "Yes!" he said.', ['"Really?" she asked.', '"Yes!" he said.']),
    ("He said “stop.” Then he left.", ["He said “stop.”", "Then he left."]),
    ("It ended (finally.) Good.", ["It ended (finally.)", "Good."]),
    ("She left. 'Why?' he asked.", ["She left.", "'Why?' he asked."]),
    ("Stop! Who goes there?", ["Stop!", "Who goes there?"]),
    ("What?! No way.", ["What?!", "No way."]),
    # line breaks
    ("Line one\nLine two", ["Line one", "Line two"]),
    ("Title\r\n\r\nBody text here. More.", ["Title", "Body text here.", "More."]),
    ("   \n\n  ", []),
    ("", []),
    ("No ending punctuation", ["No ending punctuation"]),
    ("Spaces   collapse\there.", ["Spaces collapse here."]),
    ("Chapter 1. The start.", ["Chapter 1.", "The start."]),
]


@pytest.mark.parametrize(("text", "expected"), TABLE)
def test_table(text, expected):
    assert split_text(text) == expected


def long_sentence(n_chars: int) -> str:
    words, out = ["alpha", "beta", "gamma", "delta", "epsilon"], []
    i = 0
    while len(" ".join(out)) < n_chars:
        out.append(words[i % 5] + ("," if i % 9 == 8 else ""))
        i += 1
    return " ".join(out)[:n_chars].rstrip(" ,") + "."


def test_900_char_sentence_splits_at_clauses():
    s = long_sentence(900)
    assert len(s) >= 890
    parts = split_text(s)
    assert len(parts) >= 3
    assert all(0 < len(p) <= 300 for p in parts)
    assert all(p.endswith((",", ".")) for p in parts)  # clause boundaries, not mid-clause
    assert " ".join(parts).split() == s.split()


def test_long_sentence_without_commas_splits_at_words():
    s = " ".join(["word"] * 200) + "."
    parts = split_text(s)
    assert len(parts) >= 3 and all(len(p) <= 300 for p in parts)
    assert " ".join(parts).split() == s.split()


def test_giant_word_is_cut():
    parts = split_text("x" * 700)
    assert [len(p) for p in parts] == [300, 300, 100]


def test_custom_max_chars():
    parts = split_text("one two three four five six seven eight nine ten.", max_chars=12)
    assert all(len(p) <= 12 for p in parts)
    assert " ".join(parts).split() == ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten."]
    with pytest.raises(ValueError):
        split_text("x", max_chars=0)


SAMPLES = [text for text, _ in TABLE] + [
    long_sentence(900),
    "Dr. Smith paid $3.50. Then he left!\n\nNew para",
    "A short one. " * 40 + "\n" + long_sentence(650) + " And then? Nothing... at all.",
]


@pytest.mark.parametrize("text", SAMPLES)
def test_idempotent_nonempty_and_lossless(text):
    parts = split_text(text)
    assert parts == split_text(text)  # deterministic
    assert all(p.strip() == p and p for p in parts)  # never empty
    assert " ".join(parts).split() == text.split()  # every word kept, in order
    for p in parts:
        assert split_text(p) == [p]  # re-splitting a segment changes nothing
    assert split_text("\n".join(parts)) == parts
