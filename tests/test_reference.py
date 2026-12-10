"""Whole-sentence reference window picker (spec FR-2, FR-3, FR-6; AC-1, AC-2, AC-5 logic)."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass

import numpy as np
import pytest

from voiceloom.voice.reference import Sentence, pick_window, sentences_from_words, window_from

SR = 16000


@dataclass
class W:
    start_s: float
    end_s: float
    text: str


def words_for(text: str, start: float, end: float) -> list[W]:
    """Spread a sentence's words evenly over [start, end] with 40 ms between words."""
    toks = text.split()
    step = (end - start) / len(toks)
    return [W(round(start + k * step, 3), round(start + (k + 1) * step - 0.04, 3), t) for k, t in enumerate(toks)]


def tone(duration_s: float, spans: list[tuple[float, float]], amp: float = 0.3) -> np.ndarray:
    audio = np.zeros(int(duration_s * SR), dtype=np.float32)
    for a, b in spans:
        n = int(b * SR) - int(a * SR)
        audio[int(a * SR) : int(b * SR)] = amp * np.sin(np.linspace(0, 2 * np.pi * 220 * n / SR, n))
    return audio


def build(sentences: list[tuple[str, float, float]], tail: list[W] | None = None):
    words = [w for text, a, b in sentences for w in words_for(text, a, b)] + (tail or [])
    return words, sentences_from_words(words)



# ---------------------------------------------------------------------------- sentences_from_words


def test_sentence_ends_include_closing_quotes_and_ellipsis():
    words = [
        W(0.0, 0.4, "He"),
        W(0.5, 0.9, 'said "go."'),
        W(1.2, 1.5, "Wait..."),
        W(1.8, 2.0, "Really?”"),
        W(2.3, 2.6, "(Yes!)"),
        W(2.9, 3.2, "Hmm…"),
        W(3.5, 3.8, "and"),
    ]
    sents = sentences_from_words(words)
    assert [s.text for s in sents] == ['He said "go."', "Wait...", "Really?”", "(Yes!)", "Hmm…"]
    assert [s.index for s in sents] == [0, 1, 2, 3, 4]
    assert sents[0].gap_before is None  # sample start
    assert sents[-1].gap_after == pytest.approx(0.3)  # to the dangling "and"
    assert sents[1].gap_before == pytest.approx(0.3)
    assert sents[0].to_dict() == {"index": 0, "start_s": 0.0, "end_s": 0.9, "text": 'He said "go."'}


def test_no_words_gives_no_sentences_and_no_window():
    assert sentences_from_words([]) == []
    assert pick_window([], np.zeros(SR), SR) is None


# ---------------------------------------------------------------------------- AC-1


def test_dangling_word_excluded():
    # The sample ends inside a new sentence; "A" begins 100 ms after "…from Egypt." ends (86.06 → 86.16).
    # The old 15 s cut from 71.16 s would land in the middle of "A".
    tail = [W(86.16, 86.30, "A"), W(86.40, 86.90, "second"), W(87.00, 89.80, "caravan")]
    words, sents = build(
        [
            ("We walked along the quiet river for hours that morning.", 71.30, 78.00),
            ("The guide told us the old stories of traders from Egypt.", 78.30, 86.06),
        ],
        tail,
    )
    audio = tone(90.0, [(w.start_s, w.end_s) for w in words])
    win = pick_window(sents, audio, SR, target=15, min_s=12, max_s=20, hard_max=30)
    assert win is not None
    assert 86.06 < win.end_s < 86.16
    assert win.text.endswith("from Egypt.")
    assert "A" not in win.text.split() and "caravan" not in win.text
    assert (win.start_sentence, win.end_sentence) == (0, 1)
    assert win.start_s == pytest.approx(71.15)


# ---------------------------------------------------------------------------- AC-2


def _long_sample():
    # Ten sentences of 3.5 s with gaps that alternate between 60 ms (inside a breath) and 400 ms.
    spec, t = [], 0.5
    for k in range(10):
        spec.append((f"Sentence number {k} has a few plain words in it.", t, t + 3.5))
        t += 3.5 + (0.06 if k % 2 == 0 else 0.40)
    words, sents = build(spec)
    audio = tone(t + 1.0, [(w.start_s, w.end_s) for w in words])
    return words, sents, audio


def test_window_on_sentence_boundaries_in_gaps():
    words, sents, audio = _long_sample()
    win = pick_window(sents, audio, SR, target=15, min_s=12, max_s=20, hard_max=30)
    assert win is not None
    assert 12 <= win.duration_s <= 20
    first, last = sents[win.start_sentence], sents[win.end_sentence]
    assert win.start_s <= first.start_s and win.end_s >= last.end_s
    # Boundaries sit inside silences of at least 120 ms, never over a word.
    for w in words:
        assert not (w.start_s < win.start_s < w.end_s) and not (w.start_s < win.end_s < w.end_s)
    starts = {w.start_s for w in words}
    ends = {w.end_s for w in words}
    assert first.start_s in starts and last.end_s in ends
    before = [w for w in words if w.end_s <= first.start_s]
    after = [w for w in words if w.start_s >= last.end_s]
    if before:
        assert first.start_s - before[-1].end_s >= 0.12
        assert before[-1].end_s <= win.start_s
    if after:
        assert after[0].start_s - last.end_s >= 0.12
        assert win.end_s <= after[0].start_s
    assert win.text == " ".join(s.text for s in sents[win.start_sentence : win.end_sentence + 1])


def test_prefers_12_to_20s():
    # Sentences of 2, 9, 2, 2, 25 s: the 3-sentence 13 s run beats shorter and longer options.
    words, sents = build(
        [
            ("One two three.", 0.5, 2.5),
            ("A longer sentence with many words that runs for a while.", 3.0, 12.0),
            ("Short one here.", 12.5, 14.5),
            ("Another short.", 15.0, 17.0),
            ("A very long monologue " * 6 + "ends.", 17.5, 42.5),
        ]
    )
    audio = tone(43.0, [(w.start_s, w.end_s) for w in words])
    win = pick_window(sents, audio, SR, target=15, min_s=12, max_s=20, hard_max=30)
    assert win is not None
    assert 12 <= win.duration_s <= 20
    assert win.end_sentence < 4


def test_prefers_closer_to_target_and_even_loudness():
    words, sents = build([(f"Plain sentence {k} spoken calmly.", 0.5 + 4 * k, 4.0 + 4 * k) for k in range(8)])
    loud = tone(33.0, [(w.start_s, w.end_s) for w in words])
    win = pick_window(sents, loud, SR, target=15, min_s=12, max_s=20, hard_max=30)
    assert win is not None
    assert abs(win.duration_s - 15) <= 2.1
    # Make sentences 0..3 uneven in loudness: the picker moves to the even part of the sample.
    uneven = loud.copy()
    for k in (0, 2):
        a, b = int((0.5 + 4 * k) * SR), int((4.0 + 4 * k) * SR)
        uneven[a:b] *= 0.05
    win2 = pick_window(sents, uneven, SR, target=15, min_s=12, max_s=20, hard_max=30)
    assert win2 is not None and win2.start_sentence >= 3


def test_fallback_to_3_to_30s_closest_to_range():
    words, sents = build([("Hi there.", 0.2, 1.2), ("This is a short sample.", 1.6, 6.0)])
    audio = tone(6.5, [(w.start_s, w.end_s) for w in words])
    win = pick_window(sents, audio, SR, target=15, min_s=12, max_s=20, hard_max=30)
    assert win is not None
    assert (win.start_sentence, win.end_sentence) == (0, 1)
    assert 3 <= win.duration_s < 12


def test_none_when_no_whole_sentence_run_of_3_to_30s():
    words, sents = build([("Hi.", 0.2, 0.8), ("Ok.", 1.2, 1.8)])
    assert pick_window(sents, tone(2.0, [(0.2, 1.8)]), SR, target=15, min_s=12, max_s=20, hard_max=30) is None
    words, sents = build([("word " * 80 + "end.", 0.5, 35.0)])
    assert pick_window(sents, tone(36.0, [(0.5, 35.0)]), SR, target=15, min_s=12, max_s=20, hard_max=30) is None


def test_edges_clamped_to_sample():
    words, sents = build([("Starts right at the top of the clip and keeps going on.", 0.05, 13.0)])
    win = pick_window(sents, tone(13.1, [(0.05, 13.0)]), SR, target=15, min_s=12, max_s=20, hard_max=30)
    assert win is not None
    assert win.start_s == pytest.approx(0.0)
    assert win.end_s == pytest.approx(13.1)


# ---------------------------------------------------------------------------- window_from (FR-6)


def _sents(lengths: list[float], gap: float = 0.4) -> list[Sentence]:
    out, t = [], 0.5
    for k, n in enumerate(lengths):
        out.append(Sentence(k, t, t + n, f"S{k}."))
        t += n + gap
    return out


def test_window_from_starts_at_sentence_and_extends_towards_15s():
    sents = _sents([4, 4, 4, 4, 4, 4, 4])
    win = window_from(sents, 3)
    assert win is not None
    assert win.start_sentence == 3 and win.start_s <= sents[3].start_s
    assert win.start_s > sents[2].end_s
    assert 12 <= win.duration_s <= 20
    assert win.end_sentence == 6
    assert win.text == "S3. S4. S5. S6."


def test_window_from_never_passes_20s():
    sents = _sents([8, 8, 8, 8])
    win = window_from(sents, 0)
    assert win is not None and win.duration_s <= 20 and win.end_sentence == 1


def test_window_from_single_long_sentence_up_to_30s():
    sents = _sents([5, 26, 5, 31, 2])
    win = window_from(sents, 1)
    assert win is not None and (win.start_sentence, win.end_sentence) == (1, 1)
    assert 20 < win.duration_s <= 30
    assert window_from(sents, 3) is None


def test_window_from_last_sentence_and_out_of_range():
    sents = _sents([4, 4])
    win = window_from(sents, 1, duration_s=sents[-1].end_s + 0.1)
    assert win is not None and win.end_sentence == 1
    assert win.end_s == pytest.approx(sents[-1].end_s + 0.1)
    with pytest.raises(IndexError):
        window_from(sents, 2)
    with pytest.raises(IndexError):
        window_from(sents, -1)


def test_reference_module_is_light():
    probe = (
        "import sys, voiceloom.voice.reference\n"
        "bad = [m for m in ('torch','mlx','mlx_audio','misaki','spacy','transformers') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    subprocess.run([sys.executable, "-c", probe], check=True)
