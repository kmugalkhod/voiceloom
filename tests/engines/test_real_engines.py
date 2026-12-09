"""AC-17: the real MLX engines (run by hand on Apple Silicon: `.venv/bin/pytest -m engine`).

Downloads about 1.5 GB of models on first run and a public-domain LibriVox clip. Never part of verify.
"""

from __future__ import annotations

import json
import os
import subprocess
import urllib.request
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from voiceloom.config import Settings

pytestmark = [pytest.mark.engine, pytest.mark.timeout(1800)]

# "The Count of Monte Cristo", chapter 1, LibriVox (public domain). Override with VOICELOOM_TEST_CLIP=/path.
CLIP_URL = "https://archive.org/download/count_monte_cristo_0711_librivox/count_of_monte_cristo_001_dumas.mp3"


@pytest.fixture(scope="module")
def clip(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("clip") / "clip.wav"
    src = os.environ.get("VOICELOOM_TEST_CLIP")
    if not src:
        src = str(out.with_suffix(".mp3"))
        urllib.request.urlretrieve(CLIP_URL, src)
    # 25 s of narration after the LibriVox preamble, mono 24 kHz
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-loglevel",
            "error",
            "-ss",
            "40",
            "-t",
            "25",
            "-i",
            src,
            "-ac",
            "1",
            "-ar",
            "24000",
            str(out),
        ],
        check=True,
    )
    return out


def _non_silent(audio: np.ndarray) -> bool:
    return audio.size > 0 and float(np.sqrt(np.mean(audio.astype(np.float64) ** 2))) > 0.01


def test_kokoro_two_sentences_24k():
    from voiceloom.engines.kokoro import KokoroEngine

    engine = KokoroEngine(Settings())
    engine.load()
    try:
        out = engine.synthesize("Hello from Voiceloom. This is the second sentence.", "af_heart")
        assert out.sample_rate == 24000
        assert _non_silent(out.audio) and 2.0 < out.duration_s < 10.0
        british = engine.synthesize("Good evening.", "bm_george")
        assert _non_silent(british.audio)
    finally:
        engine.unload()
    assert not engine.loaded


def test_whisper_transcribes_with_timestamps(clip):
    from voiceloom.engines.whisper import WhisperTranscriber

    asr = WhisperTranscriber(Settings())
    try:
        result = asr.transcribe(clip, "en")
    finally:
        asr.unload()
    assert len(result.text.split()) > 20
    assert result.segments and all(s.end_s > s.start_s for s in result.segments)
    assert result.segments[-1].end_s <= 26


def test_qwen3_prepares_and_synthesises_from_public_domain_clip(clip, tmp_path):
    from voiceloom.engines.qwen3tts import Qwen3TTSEngine
    from voiceloom.engines.whisper import WhisperTranscriber

    asr = WhisperTranscriber(Settings())
    tr = asr.transcribe(clip, "en")
    asr.unload()
    audio, sr = sf.read(str(clip), dtype="float32")
    chosen = [s for s in tr.segments if s.end_s <= tr.segments[0].start_s + 15] or tr.segments[:1]
    start, end = chosen[0].start_s, chosen[-1].end_s
    voice = tmp_path / "voice"
    voice.mkdir()
    sf.write(voice / "ref.wav", audio[int(start * sr) : int(end * sr)], sr, subtype="PCM_16")
    ref_text = " ".join(s.text for s in chosen)
    (voice / "ref.json").write_text(json.dumps({"ref_text": ref_text, "language": "en"}))

    engine = Qwen3TTSEngine(Settings())
    meta = engine.prepare_voice(voice / "ref.wav", ref_text, tmp_path)
    assert meta["ref_seconds"] > 3
    engine.load()
    try:
        out = engine.synthesize("This voice was cloned from a public domain recording.", voice)
    finally:
        engine.unload()
    assert out.sample_rate == 24000 and _non_silent(out.audio) and out.duration_s > 1.0
