"""split_script (FR-14; AC-9, AC-10)."""

from __future__ import annotations

import pytest

from voiceloom.text.split import BOUNDARY_KINDS, Piece, split_script, split_text

AC9 = "The Ganga. It flows east.\nWhy?\n\nIt waits... and then it floods. Done."


def test_ac9_four_pieces():
    assert split_script(AC9, 300) == [
        Piece("The Ganga. It flows east.", "line"),
        Piece("Why?", "paragraph"),
        Piece("It waits...", "ellipsis"),
        Piece("and then it floods. Done.", "end"),
    ]


def test_question_and_sentence_kinds_and_packing_limit():
    pieces = split_script("Is it far? Yes it is. Why ask?\nOk.", 12)
    assert pieces == [
        Piece("Is it far?", "question"),
        Piece("Yes it is.", "sentence"),
        Piece("Why ask?", "line"),
        Piece("Ok.", "end"),
    ]
    assert split_script("Is it far? Yes.\nNo.", 300)[0] == Piece("Is it far? Yes.", "line")
    assert split_script("Yes. Is it far?\nNo.", 50)[0].brk == "line"
    assert split_script("Yes. Is it far? No.", 16) == [Piece("Yes. Is it far?", "question"), Piece("No.", "end")]
    assert split_script('He asked "why?" Then left.', 18)[0] == Piece('He asked "why?"', "question")


def test_ellipsis_variants_and_line_ends():
    assert split_script("Wait… now. And so...\nMore", 300) == [
        Piece("Wait…", "ellipsis"),
        Piece("now. And so...", "ellipsis"),
        Piece("More", "end"),
    ]
    assert [p.brk for p in split_script("So...\n\nNext.", 300)] == ["paragraph", "end"]
    assert [p.brk for p in split_script("A.\n\n\n\nB.\r\nC.", 300)] == ["paragraph", "line", "end"]


def test_ac10_long_paragraph_packs_without_splitting_sentences():
    sentences = [f"This is short sentence number {k} of the paragraph." for k in range(20)]
    pieces = split_script(" ".join(sentences), 300)
    assert len(pieces) > 1
    assert all(len(p.text) <= 300 for p in pieces)
    assert " ".join(p.text for p in pieces) == " ".join(sentences)
    for p in pieces:
        assert p.text.endswith("paragraph.")  # every piece ends on a whole sentence
    assert [p.brk for p in pieces] == ["sentence"] * (len(pieces) - 1) + ["end"]


def test_long_sentence_is_cut_at_clauses():
    long = "C" + ", ".join(f"clause number {k} goes here" for k in range(20))[1:] + "."
    pieces = split_script(f"Short one. {long} Tail.", 100)
    assert pieces[0] == Piece("Short one.", "sentence")
    inner = pieces[1:-1]
    assert all(len(p.text) <= 100 for p in pieces)
    assert {p.brk for p in inner[:-1]} == {"clause"}
    assert " ".join(p.text for p in pieces) == f"Short one. {long} Tail."
    assert pieces[-1].brk == "end"


def test_edge_cases():
    assert split_script("", 300) == []
    assert split_script("\n \n", 300) == []
    assert split_script("Just one", 300) == [Piece("Just one", "end")]
    with pytest.raises(ValueError):
        split_script("x", 0)
    assert all(p.brk in BOUNDARY_KINDS for p in split_script(AC9))


def test_split_text_unchanged():
    assert split_text(AC9) == ["The Ganga.", "It flows east.", "Why?", "It waits... and then it floods.", "Done."]
