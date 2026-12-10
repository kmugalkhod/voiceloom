"""Pick a clone reference window made of whole sentences (spec FR-2, FR-3, FR-6).

Pure numpy: no model imports. Words are duck-typed objects with ``start_s``, ``end_s`` and ``text``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

SENTENCE_END = (".", "!", "?", "…")
CLOSERS = "\"'”’»)]}"
START_PAD_S = 0.15
END_PAD_S = 0.20
MIN_SILENCE_S = 0.12
FALLBACK_MIN_S = 3.0


@dataclass(frozen=True)
class Sentence:
    """A whole sentence. ``gap_before``/``gap_after`` are the silences to the neighbouring words;
    ``None`` means the sentence touches the sample's start/end (or the gap is derived from the
    neighbouring sentence in the list, when there is one)."""

    index: int
    start_s: float
    end_s: float
    text: str
    speech_s: float | None = None
    gap_before: float | None = None
    gap_after: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"index": self.index, "start_s": self.start_s, "end_s": self.end_s, "text": self.text}


@dataclass(frozen=True)
class Window:
    start_s: float
    end_s: float
    start_sentence: int
    end_sentence: int
    text: str
    score: float = 0.0

    @property
    def duration_s(self) -> float:
        return self.end_s - self.start_s


def _ends_sentence(text: str) -> bool:
    t = text.strip().rstrip(CLOSERS)
    return t.endswith(SENTENCE_END)


def sentences_from_words(words: Iterable[Any]) -> list[Sentence]:
    """Group words into whole sentences. Trailing words without sentence-end punctuation (a sentence cut
    off by the end of the sample) are not a sentence; they only shorten the last sentence's gap after."""
    ws = [w for w in words if str(w.text).strip()]
    groups: list[list[Any]] = []
    cur: list[Any] = []
    for w in ws:
        cur.append(w)
        if _ends_sentence(str(w.text)):
            groups.append(cur)
            cur = []
    dangling = cur
    out: list[Sentence] = []
    for i, g in enumerate(groups):
        first, last = g[0], g[-1]
        gap_before = None if i == 0 else float(first.start_s) - float(groups[i - 1][-1].end_s)
        if i + 1 < len(groups):
            gap_after: float | None = float(groups[i + 1][0].start_s) - float(last.end_s)
        elif dangling:
            gap_after = float(dangling[0].start_s) - float(last.end_s)
        else:
            gap_after = None
        out.append(
            Sentence(
                index=i,
                start_s=float(first.start_s),
                end_s=float(last.end_s),
                text=" ".join(str(w.text).strip() for w in g),
                speech_s=sum(max(0.0, float(w.end_s) - float(w.start_s)) for w in g),
                gap_before=None if gap_before is None else max(0.0, gap_before),
                gap_after=None if gap_after is None else max(0.0, gap_after),
            )
        )
    return out


def _gap_before(sentences: Sequence[Sentence], i: int) -> float | None:
    s = sentences[i]
    if s.gap_before is not None:
        return s.gap_before
    if i > 0:
        return max(0.0, s.start_s - sentences[i - 1].end_s)
    return None


def _gap_after(sentences: Sequence[Sentence], j: int) -> float | None:
    s = sentences[j]
    if s.gap_after is not None:
        return s.gap_after
    if j + 1 < len(sentences):
        return max(0.0, sentences[j + 1].start_s - s.end_s)
    return None


def _edges(sentences: Sequence[Sentence], i: int, j: int, duration_s: float | None) -> tuple[float, float]:
    first, last = sentences[i], sentences[j]
    gb = _gap_before(sentences, i)
    start = first.start_s - (min(START_PAD_S, first.start_s) if gb is None else min(START_PAD_S, gb / 2))
    ga = _gap_after(sentences, j)
    if ga is not None:
        end = last.end_s + min(END_PAD_S, ga / 2)
    elif duration_s is not None:
        end = last.end_s + min(END_PAD_S, max(0.0, duration_s - last.end_s))
    else:
        end = last.end_s + END_PAD_S
    return max(0.0, start), end


def _in_silence(gap: float | None) -> bool:
    return gap is None or gap >= MIN_SILENCE_S


def _text(sentences: Sequence[Sentence], i: int, j: int) -> str:
    return " ".join(s.text for s in sentences[i : j + 1])


def _mono(audio: np.ndarray) -> np.ndarray:
    a = np.asarray(audio, dtype=np.float64)
    return a.mean(axis=1) if a.ndim > 1 else a


def _loudness_db(audio: np.ndarray, sr: int, s: Sentence) -> float:
    a = audio[int(s.start_s * sr) : max(int(s.start_s * sr) + 1, int(s.end_s * sr))]
    rms = float(np.sqrt(np.mean(a * a))) if a.size else 0.0
    return 20.0 * np.log10(max(rms, 1e-6))


def pick_window(
    sentences: Sequence[Sentence],
    audio: np.ndarray,
    sr: int,
    *,
    target: float = 15.0,
    min_s: float = 12.0,
    max_s: float = 20.0,
    hard_max: float = 30.0,
    fallback_min: float = FALLBACK_MIN_S,
) -> Window | None:
    """Best run of whole consecutive sentences whose edges lie in silences (FR-2, FR-3).

    Edges in a silence (gap >= 120 ms, or the sample's edge) rank first; a run whose edge gap is shorter
    is still whole sentences and is only taken when no silent run of that range exists (AC-1's
    "Egypt."/"A" joint is 100 ms). Windows of ``min_s``..``max_s`` win, by score (closeness to
    ``target``, speech ratio, loudness evenness). Otherwise the run of ``fallback_min``..``hard_max``
    closest to the range wins. ``None`` when no such run exists (the caller then falls back to the
    segment picker)."""
    if not sentences:
        return None
    mono = _mono(audio)
    duration = mono.shape[0] / float(sr) if sr else None
    loud = [_loudness_db(mono, sr, s) for s in sentences]
    preferred: list[tuple[bool, float, Window]] = []
    fallback: list[tuple[bool, float, float, Window]] = []
    n = len(sentences)
    for i in range(n):
        silent_start = _in_silence(_gap_before(sentences, i))
        for j in range(i, n):
            start, end = _edges(sentences, i, j, duration)
            dur = end - start
            if dur > hard_max:
                break
            if dur < fallback_min:
                continue
            silent = silent_start and _in_silence(_gap_after(sentences, j))
            speech = sum(
                (s.speech_s if s.speech_s is not None else s.end_s - s.start_s) for s in sentences[i : j + 1]
            )
            ratio = min(1.0, speech / dur) if dur > 0 else 0.0
            closeness = max(0.0, 1.0 - abs(dur - target) / target)
            spread = float(np.std(loud[i : j + 1])) if j > i else 0.0
            evenness = max(0.0, 1.0 - spread / 12.0)
            score = closeness + 0.5 * ratio + 0.5 * evenness
            w = Window(round(start, 3), round(end, 3), i, j, _text(sentences, i, j), round(score, 4))
            if min_s <= dur <= max_s:
                preferred.append((silent, score, w))
            else:
                distance = min_s - dur if dur < min_s else dur - max_s
                fallback.append((silent, distance, -score, w))
    if preferred:
        return max(preferred, key=lambda t: (t[0], t[1]))[2]
    if fallback:
        return min(fallback, key=lambda t: (not t[0], t[1], t[2]))[3]
    return None


def window_from(
    sentences: Sequence[Sentence],
    start_index: int,
    *,
    target: float = 15.0,
    max_s: float = 20.0,
    hard_max: float = 30.0,
    duration_s: float | None = None,
) -> Window | None:
    """The window starting at sentence ``start_index`` (FR-6): extend over whole sentences towards
    ``target`` without passing ``max_s``. A single sentence longer than ``max_s`` is taken whole if it is
    at most ``hard_max``; otherwise ``None``. Raises IndexError for an out-of-range index."""
    if not 0 <= start_index < len(sentences):
        raise IndexError(f"start sentence {start_index} out of range 0..{len(sentences) - 1}")
    i = start_index
    start, end = _edges(sentences, i, i, duration_s)
    if end - start > max_s:
        if end - start > hard_max:
            return None
        return Window(round(start, 3), round(end, 3), i, i, _text(sentences, i, i))
    j = i
    while end - start < target and j + 1 < len(sentences):
        s2, e2 = _edges(sentences, i, j + 1, duration_s)
        if e2 - s2 > max_s:
            break
        j, start, end = j + 1, s2, e2
    return Window(round(start, 3), round(end, 3), i, j, _text(sentences, i, j))
