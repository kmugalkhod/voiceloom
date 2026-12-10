"""Kokoro-82M stock voices via mlx-audio (ADR-0001, ADR-0003). mlx is imported only inside load()."""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Any

import numpy as np

from voiceloom.config import Settings
from voiceloom.engines.base import SynthResult, VoiceInfo, hf_cached


def to_numpy(audio: Any) -> np.ndarray:
    return np.asarray(audio, dtype=np.float32).reshape(-1)


class KokoroEngine:
    name = "kokoro"
    sample_rate = 24000
    max_chars = 300
    supports_cloning = False

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self._model: Any = None
        langs = {lang.strip() for lang in self.settings.kokoro_langs.split(",") if lang.strip()}
        from voiceloom.engines.registry import stock_voices

        self._voices = {v.id: v for v in stock_voices("kokoro", langs=langs)}

    def load(self) -> None:
        if self._model is not None:
            return
        from mlx_audio.tts.utils import load  # heavy: imports mlx, misaki, spaCy

        self._model = load(self.settings.kokoro_model, revision=self.settings.kokoro_revision)

    def is_cached(self) -> bool:
        """Whether the pinned weights are already in the Hugging Face cache (the worker shows `downloading`)."""
        return hf_cached(self.settings.kokoro_model, self.settings.kokoro_revision)

    def unload(self) -> None:
        self._model = None
        gc.collect()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def voices(self) -> list[VoiceInfo]:
        return list(self._voices.values())

    def prepare_voice(self, sample: Path, transcript: str | None, out_dir: Path) -> dict[str, Any]:
        raise NotImplementedError("Kokoro has stock voices only; cloning uses qwen3tts.")

    def synthesize(self, text: str, voice: str | Path, *, speed: float = 1.0, seed: int | None = None) -> SynthResult:
        del seed  # Kokoro is deterministic; the seed is accepted for the protocol and ignored
        if self._model is None:
            self.load()
        voice_id = str(voice)
        if voice_id not in self._voices:
            raise ValueError(f"Unknown Kokoro voice {voice_id!r}.")
        chunks = [
            to_numpy(r.audio)
            for r in self._model.generate(text=text, voice=voice_id, speed=speed, lang_code=voice_id[0], verbose=False)
        ]
        if not chunks:
            raise RuntimeError("Kokoro produced no audio.")
        return SynthResult(audio=np.concatenate(chunks), sample_rate=self.sample_rate)
