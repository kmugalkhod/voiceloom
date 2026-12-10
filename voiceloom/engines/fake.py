"""Fake TTS engine and transcriber for tests and QA: deterministic audio, no models."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from voiceloom.engines.base import SynthResult, TranscriptResult, TranscriptSegment, TranscriptWord, VoiceInfo

FAKE_VOICES: tuple[VoiceInfo, ...] = (
    VoiceInfo(id="fake_a", name="Fake A", engine="fake", language="en-us", licence="CC0", tags=("a",)),
    VoiceInfo(id="fake_b", name="Fake B", engine="fake", language="en-gb", licence="CC0", tags=("b",)),
)


class FakeEngineError(RuntimeError):
    pass


def _seed(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("\x00".join(parts).encode()).digest()[:8], "little")


class FakeEngine:
    """Sine plus a little noise; duration grows with the text length.

    fail_on_text: synthesize raises when this substring is in the text.
    fail_on_index: synthesize raises on this call number (0-based) only.
    delay_s: sleep this long per call (to simulate a slow model).
    """

    name = "fake"
    supports_cloning = True

    def __init__(
        self,
        *,
        sample_rate: int = 24000,
        max_chars: int = 300,
        chars_per_s: float = 15.0,
        fail_on_text: str | None = None,
        fail_on_index: int | None = None,
        delay_s: float = 0.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.max_chars = max_chars
        self.chars_per_s = chars_per_s
        self.fail_on_text = fail_on_text
        self.fail_on_index = fail_on_index
        self.delay_s = delay_s
        self.calls = 0
        self.last_seed: int | None = None
        self.seeds: list[int | None] = []
        self.load_count = 0
        self.unload_count = 0
        self._loaded = False

    def load(self) -> None:
        self._loaded = True
        self.load_count += 1

    def unload(self) -> None:
        self._loaded = False
        self.unload_count += 1

    @property
    def loaded(self) -> bool:
        return self._loaded

    def voices(self) -> list[VoiceInfo]:
        return list(FAKE_VOICES)

    def prepare_voice(self, sample: Path, transcript: str | None, out_dir: Path) -> dict[str, Any]:
        out_dir.mkdir(parents=True, exist_ok=True)
        ref_text = transcript or "fake reference text"
        meta = {"ref_text": ref_text, "sample": Path(sample).name}
        (out_dir / "ref.json").write_text(json.dumps(meta), encoding="utf-8")
        return meta

    def duration_for(self, text: str, speed: float = 1.0) -> float:
        return max(0.25, len(text.strip()) / self.chars_per_s) / max(speed, 0.1)

    def synthesize(self, text: str, voice: str | Path, *, speed: float = 1.0, seed: int | None = None) -> SynthResult:
        index = self.calls
        self.calls += 1
        self.last_seed = seed
        self.seeds.append(seed)
        if self.delay_s:
            time.sleep(self.delay_s)
        if self.fail_on_index is not None and index == self.fail_on_index:
            raise FakeEngineError(f"fake failure on call {index}")
        if self.fail_on_text and self.fail_on_text in text:
            raise FakeEngineError(f"fake failure on text containing {self.fail_on_text!r}")
        n = int(round(self.duration_for(text, speed) * self.sample_rate))
        rng = np.random.default_rng(_seed(str(voice), text))
        freq = 180.0 + (_seed(str(voice)) % 120)
        t = np.arange(n, dtype=np.float64) / self.sample_rate
        audio = 0.3 * np.sin(2 * np.pi * freq * t) + 0.02 * rng.standard_normal(n)
        return SynthResult(audio=audio.astype(np.float32), sample_rate=self.sample_rate)


def _fake_words(sentence: str, start: float, end: float) -> tuple[TranscriptWord, ...]:
    """Spread the sentence's words evenly over [start, end], each followed by a short gap."""
    tokens = sentence.split()
    if not tokens:
        return ()
    slot = (end - start) / len(tokens)
    return tuple(
        TranscriptWord(start_s=round(start + i * slot, 3), end_s=round(start + (i + 0.8) * slot, 3), text=tok)
        for i, tok in enumerate(tokens)
    )


class FakeTranscriber:
    """Returns a fixed transcript split into timed segments over the audio length."""

    name = "fake"

    def __init__(self, *, text: str = "This is a fake transcript. It has two sentences.") -> None:
        self.text = text
        self._loaded = False

    def load(self) -> None:
        self._loaded = True

    def unload(self) -> None:
        self._loaded = False

    @property
    def loaded(self) -> bool:
        return self._loaded

    def transcribe(self, audio: Path, language: str | None = None, *, words: bool = False) -> TranscriptResult:
        try:
            import soundfile as sf

            duration = float(sf.info(str(audio)).duration)
        except Exception:
            duration = 10.0
        sentences = [s.strip() + "." for s in self.text.split(".") if s.strip()]
        step = duration / max(len(sentences), 1)
        segments = [
            TranscriptSegment(
                start_s=round(i * step, 3),
                end_s=round((i + 1) * step, 3),
                text=s,
                words=_fake_words(s, i * step, (i + 1) * step) if words else (),
            )
            for i, s in enumerate(sentences)
        ]
        return TranscriptResult(text=self.text, segments=segments, language=language or "en")
