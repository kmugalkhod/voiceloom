"""Deterministic sentence splitter (FR-7, AC-3): one segment per sentence, at most `max_chars` each.

Rules:
- Every line break ends a segment; blank lines are dropped.
- A sentence ends at `.`, `!`, `?` or an ellipsis (plus any closing quotes or brackets) followed by
  whitespace, but only when the next word does not start with a lowercase letter.
- `.` after a known abbreviation (Dr., e.g., Jan.) or a single initial (J. K.) is not an ending. Words
  that double as abbreviations (No., Fig., Mar.) only count as abbreviations before a number.
- Decimals and currency (3.50, $1,000.25) never end a sentence: the dot is not followed by whitespace.
- A sentence longer than `max_chars` is split at clause punctuation (, ; : and dashes), then at word
  boundaries, packing as much as fits. A single word longer than `max_chars` is cut.
"""

from __future__ import annotations

import re
from typing import NamedTuple

DEFAULT_MAX_CHARS = 300

# Never end a sentence after these (case-insensitive, without the trailing dot).
_ABBREVIATIONS = """
mr mrs ms mx dr prof sr jr st mt ft lt sgt capt cmdr gov pres vs e.g i.e cf approx dept univ assn bros
jan feb apr jun jul aug sep sept oct nov tue tues thu thur thurs fri u.s u.k u.n
"""
ABBREVIATIONS = frozenset(_ABBREVIATIONS.split())
# Abbreviations that are also ordinary words: not an ending only when a number follows ("No. 5", "Fig. 3").
NUMERIC_ABBREVIATIONS = frozenset(
    ["no", "nos", "fig", "figs", "p", "pp", "ch", "vol", "vols", "v", "art", "sec", "mar", "dec"]
)
# These end a sentence only when the next word starts with a capital (e.g. "... and so on, etc. Then").
SOFT_ABBREVIATIONS = frozenset({"etc", "inc", "ltd", "co", "corp", "llc", "plc", "a.m", "p.m"})

_CLOSERS = "\"'”’»)]}"
_OPENERS = "\"'“‘«([{"
# terminator run, optional closers, then whitespace
_BOUNDARY = re.compile(r"(\.{3,}|…|[.!?]+)([" + re.escape(_CLOSERS) + r"]*)(?=\s)")
_CLAUSE = re.compile(r"(?<=[,;:])\s+|\s+(?=[—–-]\s)|(?<=[—–])\s+")


def _word_before(text: str, end: int) -> str:
    """The token just before position `end` (the terminator), without leading openers."""
    start = end
    while start > 0 and not text[start - 1].isspace():
        start -= 1
    return text[start:end].lstrip(_OPENERS)


def _next_char(text: str, pos: int) -> str:
    m = re.compile(r"\s*([" + re.escape(_OPENERS) + r"]*)(\S?)").match(text, pos)
    return m.group(2) if m else ""


def _is_boundary(text: str, m: re.Match[str]) -> bool:
    term = m.group(1)
    nxt = _next_char(text, m.end())
    if not nxt:
        return True
    if nxt.islower():
        return False
    if term != ".":
        return True  # ! ? and ellipses end a sentence before a non-lowercase word
    word = _word_before(text, m.start()).lower()
    if word in SOFT_ABBREVIATIONS:
        return nxt.isupper()
    if word in ABBREVIATIONS:
        return False
    if word in NUMERIC_ABBREVIATIONS:
        return not nxt.isdigit()
    if len(word) == 1 and word.isalpha():
        return False  # an initial: "J. K. Rowling"
    # a dotted acronym like "e.g" / "u.s.a" is not an ending
    return not re.fullmatch(r"(?:[a-z]\.)+[a-z]", word)


def _sentences(line: str) -> list[str]:
    out: list[str] = []
    start = 0
    for m in _BOUNDARY.finditer(line):
        if _is_boundary(line, m):
            piece = line[start : m.end()].strip()
            if piece:
                out.append(piece)
            start = m.end()
    tail = line[start:].strip()
    if tail:
        out.append(tail)
    return out


def _pack(parts: list[str], max_chars: int) -> list[str]:
    """Greedily join parts with single spaces while they fit."""
    out: list[str] = []
    cur = ""
    for part in parts:
        if not cur:
            cur = part
        elif len(cur) + 1 + len(part) <= max_chars:
            cur = f"{cur} {part}"
        else:
            out.append(cur)
            cur = part
    if cur:
        out.append(cur)
    return out


def _split_words(text: str, max_chars: int) -> list[str]:
    words: list[str] = []
    for w in text.split():
        while len(w) > max_chars:
            words.append(w[:max_chars])
            w = w[max_chars:]
        if w:
            words.append(w)
    return _pack(words, max_chars)


def _split_long(sentence: str, max_chars: int) -> list[str]:
    if len(sentence) <= max_chars:
        return [sentence]
    clauses = [c.strip() for c in _CLAUSE.split(sentence) if c.strip()]
    pieces: list[str] = []
    for clause in clauses:
        pieces.extend([clause] if len(clause) <= max_chars else _split_words(clause, max_chars))
    return _pack(pieces, max_chars)


def split_text(text: str, max_chars: int = DEFAULT_MAX_CHARS) -> list[str]:
    """Split a script into segments: one per sentence, each at most max_chars, none empty."""
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    segments: list[str] = []
    for line in text.split("\n"):
        line = re.sub(r"[ \t\f\v ]+", " ", line).strip()
        if not line:
            continue
        for sentence in _sentences(line):
            segments.extend(_split_long(sentence, max_chars))
    return segments


# --------------------------------------------------------------------------- script-aware pieces (FR-14)

BOUNDARY_KINDS = ("sentence", "question", "ellipsis", "clause", "line", "paragraph", "end")


class Piece(NamedTuple):
    """One synthesis unit and the kind of boundary after it (one of BOUNDARY_KINDS)."""

    text: str
    brk: str


_ELLIPSIS_END = re.compile(r"(?:\.{3,}|…)[" + re.escape(_CLOSERS) + r"]*(?=\s)")
_ELLIPSIS_AT_END = re.compile(r"(?:\.{3,}|…)[" + re.escape(_CLOSERS) + r"]*$")


def sentence_boundary(text: str) -> str:
    return "question" if text.rstrip().rstrip(_CLOSERS).endswith("?") else "sentence"


def _units(line: str) -> list[tuple[str, bool]]:
    """The line's sentences, also cut after every ellipsis followed by whitespace; True marks an ellipsis end."""
    out: list[tuple[str, bool]] = []
    for sentence in _sentences(line):
        start = 0
        for m in _ELLIPSIS_END.finditer(sentence):
            part = sentence[start : m.end()].strip()
            if part:
                out.append((part, True))
            start = m.end()
        tail = sentence[start:].strip()
        if tail:
            out.append((tail, bool(_ELLIPSIS_AT_END.search(tail))))
    return out


def _line_pieces(line: str, max_chars: int) -> list[Piece]:
    pieces: list[Piece] = []
    cur = ""

    def flush() -> None:
        nonlocal cur
        if cur:
            pieces.append(Piece(cur, sentence_boundary(cur)))
            cur = ""

    for unit, ellipsis in _units(line):
        if len(unit) > max_chars:
            parts = _split_long(unit, max_chars)
            flush()
            pieces.extend(Piece(p, "clause") for p in parts[:-1])
            unit = parts[-1]
        if cur and len(cur) + 1 + len(unit) <= max_chars:
            cur = f"{cur} {unit}"
        else:
            flush()
            cur = unit
        if ellipsis:
            pieces.append(Piece(cur, "ellipsis"))
            cur = ""
    flush()
    return pieces


def split_script(text: str, max_chars: int = DEFAULT_MAX_CHARS) -> list[Piece]:
    """Split a script into pieces of at most max_chars, each with the boundary after it (FR-14).

    A blank line is a paragraph break, a single line break a line break, an ellipsis before whitespace always
    ends a piece. Sentences of a line are packed greedily; cuts inside a long sentence are clauses. The last
    piece is `end`. A line break after an ellipsis stays `ellipsis`; a paragraph break wins over it."""
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    pieces: list[Piece] = []
    blank_since_last = False
    for raw in text.split("\n"):
        line = re.sub(r"[ \t\f\v ]+", " ", raw).strip()
        if not line:
            blank_since_last = True
            continue
        if pieces:
            last = pieces[-1]
            if blank_since_last:
                pieces[-1] = Piece(last.text, "paragraph")
            elif last.brk != "ellipsis":
                pieces[-1] = Piece(last.text, "line")
        blank_since_last = False
        pieces.extend(_line_pieces(line, max_chars))
    if pieces:
        pieces[-1] = Piece(pieces[-1].text, "end")
    return pieces
