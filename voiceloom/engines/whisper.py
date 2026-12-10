"""Whisper (large-v3-turbo) transcription via mlx-audio STT: segment and, on request, word timestamps (ADR-0002)."""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Any

from voiceloom.config import Settings
from voiceloom.engines.base import TranscriptResult, TranscriptSegment, TranscriptWord, hf_cached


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

    def transcribe(self, audio: Path, language: str | None = None, *, words: bool = False) -> TranscriptResult:
        if self._model is None:
            self.load()
        lang = (language or "").split("-")[0] or None
        kwargs: dict[str, Any] = {"language": lang, "return_timestamps": True, "verbose": False}
        if words:
            kwargs["word_timestamps"] = True
        out = self._model.generate(str(audio), **kwargs)
        segments = [
            TranscriptSegment(
                start_s=float(s["start"]),
                end_s=float(s["end"]),
                text=str(s["text"]).strip(),
                words=_words(s) if words else (),
            )
            for s in (out.segments or [])
            if str(s.get("text", "")).strip()
        ]
        return TranscriptResult(text=(out.text or "").strip(), segments=segments, language=out.language or lang)


def _words(segment: Any) -> tuple[TranscriptWord, ...]:
    """Map a segment's `words` (dicts or objects with word/text, start, end) to TranscriptWord, skipping any entry
    that is malformed, empty or untimed."""
    out: list[TranscriptWord] = []
    raw = segment.get("words") if isinstance(segment, dict) else getattr(segment, "words", None)
    for w in raw or ():
        get = w.get if isinstance(w, dict) else (lambda k, _w=w: getattr(_w, k, None))
        text = str(get("word") or get("text") or "").strip()
        try:
            start, end = float(get("start")), float(get("end"))
        except (TypeError, ValueError):
            continue
        if text and end >= start:
            out.append(TranscriptWord(start_s=start, end_s=end, text=text))
    return tuple(out)
