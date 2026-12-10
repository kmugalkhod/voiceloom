"""Whisper (large-v3-turbo) transcription via mlx-audio STT, with segment timestamps (ADR-0002)."""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Any

from voiceloom.config import Settings
from voiceloom.engines.base import TranscriptResult, TranscriptSegment, hf_cached


class WhisperTranscriber:
    name = "whisper"

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self._model: Any = None

    def load(self) -> None:
        if self._model is not None:
            return
        from mlx_audio.stt.utils import load

        self._model = load(self.settings.asr_model, revision=self.settings.asr_revision)

    def is_cached(self) -> bool:
        """Whether the pinned weights are already in the Hugging Face cache (the worker shows `downloading`)."""
        return hf_cached(self.settings.asr_model, self.settings.asr_revision)

    def unload(self) -> None:
        self._model = None
        gc.collect()

    @property
    def loaded(self) -> bool:
        return self._model is not None

    def transcribe(self, audio: Path, language: str | None = None) -> TranscriptResult:
        if self._model is None:
            self.load()
        lang = (language or "").split("-")[0] or None
        out = self._model.generate(str(audio), language=lang, return_timestamps=True, verbose=False)
        segments = [
            TranscriptSegment(start_s=float(s["start"]), end_s=float(s["end"]), text=str(s["text"]).strip())
            for s in (out.segments or [])
            if str(s.get("text", "")).strip()
        ]
        return TranscriptResult(
            text=(out.text or "").strip(), segments=segments, language=out.language or lang
        )
