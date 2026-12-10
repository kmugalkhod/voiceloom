"""Qwen3-TTS (Base) voice cloning via mlx-audio: synthesise from ref.wav + ref_text (ADR-0001).

The worker's prepare_voice handler picks the reference window and writes `ref.wav` and `ref.json` into the
voice folder; synthesize() receives that folder. mlx is imported only inside load().
"""

from __future__ import annotations

import gc
import json
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from voiceloom.config import Settings
from voiceloom.engines.base import SynthResult, VoiceInfo, hf_cached
from voiceloom.engines.kokoro import to_numpy

MIN_REF_S = 3.0
MAX_REF_S = 30.0


class Qwen3TTSEngine:
    name = "qwen3tts"
    sample_rate = 24000
    max_chars = 300
    supports_cloning = True

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self._model: Any = None

    def load(self) -> None:
        if self._model is not None:
            return
        from mlx_audio.tts.utils import load

        self._model = load(self.settings.qwen3_model, revision=self.settings.resolved_qwen3_revision)

    def is_cached(self) -> bool:
        """Whether the pinned weights are already in the Hugging Face cache (the worker shows `downloading`)."""
        return hf_cached(self.settings.qwen3_model, self.settings.resolved_qwen3_revision)

    def unload(self) -> None:
        self._model = None
        gc.collect()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def voices(self) -> list[VoiceInfo]:
        return []  # the Base model has no preset voices

    def prepare_voice(self, sample: Path, transcript: str | None, out_dir: Path) -> dict[str, Any]:
        """Check the reference clip the handler chose (sf.info only: never loads the model); Qwen3 needs nothing
        else precomputed. The worker's prepare_voice does the same check itself and no longer calls this."""
        info = sf.info(str(sample))
        if not MIN_REF_S <= info.duration <= MAX_REF_S:
            raise ValueError(f"The reference clip is {info.duration:.1f} s; it must be {MIN_REF_S:g}-{MAX_REF_S:g} s.")
        if not (transcript or "").strip():
            raise ValueError("Qwen3-TTS needs the words spoken in the reference clip.")
        meta = {
            "engine": self.name,
            "model": self.settings.qwen3_model,
            "ref_seconds": round(info.duration, 2),
        }
        (out_dir / "qwen3tts.json").write_text(json.dumps(meta), encoding="utf-8")
        return meta

    @staticmethod
    def _reference(voice: str | Path) -> tuple[str, str]:
        folder = Path(voice)
        ref = folder / "ref.wav"
        meta = json.loads((folder / "ref.json").read_text(encoding="utf-8"))
        if not ref.is_file() or not meta.get("ref_text"):
            raise ValueError("The cloned voice has no reference clip; prepare it again.")
        return str(ref), meta["ref_text"]

    def synthesize(self, text: str, voice: str | Path, *, speed: float = 1.0) -> SynthResult:
        if self._model is None:
            self.load()
        ref_audio, ref_text = self._reference(voice)
        chunks = [
            to_numpy(r.audio)
            for r in self._model.generate(
                text=text,
                ref_audio=ref_audio,
                ref_text=ref_text,
                speed=speed,
                lang_code="auto",
                verbose=False,
            )
        ]
        if not chunks:
            raise RuntimeError("Qwen3-TTS produced no audio.")
        return SynthResult(audio=np.concatenate(chunks), sample_rate=self.sample_rate)
