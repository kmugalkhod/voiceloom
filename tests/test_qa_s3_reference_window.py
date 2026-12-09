"""QA (T-34): property check that the reference window's text always matches its audio.

Random transcripts mix short and over-long Whisper segments, with and without word timestamps. For every result:
the window lasts at most target + 1 s, starts and ends inside the audio, and its text is exactly the words spoken
inside it: whole segments, or for a trimmed segment, the words whose (real or evenly spread) time ends inside it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

import numpy as np
import pytest

from voiceloom.worker.handlers import pick_reference_window

SR = 16000


@dataclass
class Seg:
    start_s: float
    end_s: float
    text: str
    words: list[dict] = field(default_factory=list)


def _transcript(rng: random.Random, with_words: bool) -> tuple[list[Seg], float]:
    t, segs, n = 0.0, [], 0
    for _ in range(rng.randint(1, 8)):
        t += rng.uniform(0.0, 0.8)  # gap
        dur = rng.choice([rng.uniform(1, 6), rng.uniform(17, 30)])  # some longer than target + 1 s
        count = max(1, int(dur * rng.uniform(1.5, 3.0)))
        words = []
        for k in range(count):
            n += 1
            ws = t + dur * k / count
            words.append({"start_s": ws, "end_s": t + dur * (k + 1) / count, "text": f"w{n}"})
        segs.append(Seg(t, t + dur, " ".join(w["text"] for w in words), words if with_words else []))
        t += dur
    return segs, t + 0.5


def _expected_text(segs: list[Seg], start: float, end: float) -> str:
    words = []
    for s in segs:
        if s.end_s <= start + 1e-6 or s.start_s >= end - 1e-6:
            continue
        toks = s.text.split()
        if s.end_s <= end + 1e-6:
            words += toks
        elif s.words:
            words += [w["text"] for w in s.words if w["end_s"] <= end + 1e-6]
        else:  # evenly spread estimate
            per = (s.end_s - s.start_s) / len(toks)
            words += [tok for k, tok in enumerate(toks) if s.start_s + per * (k + 1) <= end + 1e-6]
    return " ".join(words)


@pytest.mark.parametrize("with_words", [True, False])
@pytest.mark.parametrize("seed", range(60))
def test_window_text_matches_its_audio(seed, with_words):
    rng = random.Random(seed * 2 + with_words)
    segs, total = _transcript(rng, with_words)
    audio = np.random.default_rng(seed).normal(0, 0.1, int(total * SR)).astype(np.float32)
    target = 15.0
    start, end, text = pick_reference_window(segs, audio, SR, target)
    assert 0 <= start < end <= total + 1e-6
    assert end - start <= target + 1.0 + 1e-6, (start, end)
    assert text.strip(), "empty ref_text"
    assert text == _expected_text(segs, start, end), (seed, start, end)
