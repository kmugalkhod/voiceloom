"""Engine registry: name -> adapter factory, imported lazily so the API never loads a model (AC-11)."""

from __future__ import annotations

import importlib
import json
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import Any

from voiceloom.engines.base import Transcriber, TTSEngine, VoiceInfo

# "module:Class" strings; nothing is imported until an engine is created.
ENGINES: dict[str, str] = {
    "fake": "voiceloom.engines.fake:FakeEngine",
    "kokoro": "voiceloom.engines.kokoro:KokoroEngine",
    "qwen3tts": "voiceloom.engines.qwen3tts:Qwen3TTSEngine",
}
TRANSCRIBERS: dict[str, str] = {
    "fake": "voiceloom.engines.fake:FakeTranscriber",
    "whisper": "voiceloom.engines.whisper:WhisperTranscriber",
}
# Static stock-voice manifests next to this file, read without importing the adapter.
MANIFESTS: dict[str, str] = {"kokoro": "kokoro_voices.json"}

_HERE = Path(__file__).resolve().parent


class UnknownEngineError(KeyError):
    pass


def _load(target: str) -> Any:
    module, _, attr = target.partition(":")
    return getattr(importlib.import_module(module), attr)


def create_engine(name: str, **kwargs: Any) -> TTSEngine:
    """Instantiate an adapter (imports its module now; the model itself loads in .load())."""
    if name not in ENGINES:
        raise UnknownEngineError(name)
    return _load(ENGINES[name])(**kwargs)


def create_transcriber(name: str, **kwargs: Any) -> Transcriber:
    if name not in TRANSCRIBERS:
        raise UnknownEngineError(name)
    return _load(TRANSCRIBERS[name])(**kwargs)


@cache
def _manifest(engine: str) -> dict[str, Any]:
    return json.loads((_HERE / MANIFESTS[engine]).read_text(encoding="utf-8"))


def stock_voices(engine: str, langs: Iterable[str] | None = None) -> list[VoiceInfo]:
    """The engine's stock voices. Never imports the adapter (and so never imports mlx)."""
    if engine == "fake":
        from voiceloom.engines.fake import FAKE_VOICES

        voices = list(FAKE_VOICES)
    elif engine in MANIFESTS:
        data = _manifest(engine)
        voices = [
            VoiceInfo(
                id=v["id"],
                name=v["name"],
                engine=engine,
                language=v["language"],
                kind="stock",
                licence=v.get("licence", data.get("licence")),
                tags=tuple(t for t in (v.get("lang"), v.get("gender"), v.get("accent")) if t),
            )
            for v in data["voices"]
        ]
    elif engine in ENGINES:
        return []  # e.g. the clone-only engine has no stock voices
    else:
        raise UnknownEngineError(engine)
    if langs is not None:
        wanted = set(langs)
        voices = [v for v in voices if not v.tags or v.tags[0] in wanted]
    return voices
