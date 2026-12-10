"""Engine Protocols (NFR-6). Implementations: fake (tests), kokoro, qwen3tts, whisper."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

import numpy as np


@dataclass(frozen=True)
class SynthResult:
    """Mono float32 audio in [-1, 1] at `sample_rate`."""

    audio: np.ndarray
    sample_rate: int

    @property
    def duration_s(self) -> float:
        return len(self.audio) / self.sample_rate if self.sample_rate else 0.0


@dataclass(frozen=True)
class VoiceInfo:
    """A voice the engine offers (stock) or a prepared clone."""

    id: str
    name: str
    engine: str
    language: str
    kind: str = "stock"
    licence: str | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class TranscriptWord:
    """One recognised word with its timing (only when transcribe(..., words=True))."""

    start_s: float
    end_s: float
    text: str


@dataclass(frozen=True)
class TranscriptSegment:
    start_s: float
    end_s: float
    text: str
    words: tuple[TranscriptWord, ...] = ()


@dataclass(frozen=True)
class TranscriptResult:
    text: str
    segments: list[TranscriptSegment]
    language: str | None = None


def hf_cached(repo_id: str, revision: str | None = None) -> bool:
    """True when the pinned Hugging Face snapshot is already in the local cache (no network).

    Engines may expose an optional `is_cached()` built on this; the worker reports `downloading` instead of
    `loading` while it loads an engine whose weights are not cached yet. If the check itself cannot run, the
    model is assumed cached (the state is cosmetic; load() still does the real work)."""
    try:
        from huggingface_hub import snapshot_download
        from huggingface_hub.errors import LocalEntryNotFoundError
    except ImportError:
        return True
    try:
        snapshot_download(repo_id, revision=revision, local_files_only=True)
    except LocalEntryNotFoundError:
        return False
    except Exception:
        return True
    return True


@runtime_checkable
class TTSEngine(Protocol):
    name: str
    sample_rate: int
    max_chars: int
    supports_cloning: bool

    def load(self) -> None:
        """Load model weights (may download on first use)."""
        ...

    def unload(self) -> None:
        """Free the model and its memory."""
        ...

    @property
    def loaded(self) -> bool: ...

    def voices(self) -> list[VoiceInfo]:
        """Stock voices; must not need the model loaded."""
        ...

    def prepare_voice(self, sample: Path, transcript: str | None, out_dir: Path) -> dict[str, Any]:
        """Build clone artifacts (reference window and text) in out_dir; return metadata."""
        ...

    def synthesize(self, text: str, voice: str | Path, *, speed: float = 1.0, seed: int | None = None) -> SynthResult:
        """Synthesize `text`. `seed`, when given, makes sampling engines reproducible; others ignore it."""
        ...


@runtime_checkable
class Transcriber(Protocol):
    name: str

    def load(self) -> None: ...

    def unload(self) -> None: ...

    @property
    def loaded(self) -> bool: ...

    def transcribe(self, audio: Path, language: str | None = None, *, words: bool = False) -> TranscriptResult:
        """Transcribe `audio`. With words=True, each segment also carries its word timings."""
        ...
