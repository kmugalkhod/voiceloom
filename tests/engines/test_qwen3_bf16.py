"""AC-7/AC-8 on the real model (manual, Apple Silicon: `.venv/bin/pytest -m engine tests/engines/test_qwen3_bf16.py`).

Loads the default bf16 Qwen3-TTS at its pinned revision, synthesises with the sampling defaults, and checks a fixed
seed gives the same take twice and a different seed gives a different take. Downloads ~3.5 GB on first run."""

from __future__ import annotations

import json

import numpy as np
import pytest
import soundfile as sf

from voiceloom.config import KNOWN_QWEN3_REVISIONS, QWEN3_BF16, Settings

pytestmark = [pytest.mark.engine, pytest.mark.timeout(1800)]


@pytest.fixture(scope="module")
def engine():
    from voiceloom.engines.qwen3tts import Qwen3TTSEngine

    settings = Settings(qwen3_model=QWEN3_BF16, qwen3_revision="")
    assert settings.resolved_qwen3_revision == KNOWN_QWEN3_REVISIONS[QWEN3_BF16]
    e = Qwen3TTSEngine(settings)
    e.load()
    yield e
    e.unload()


@pytest.fixture(scope="module")
def voice(engine, tmp_path_factory):
    """A reference made by the engine itself (no download beyond the model)."""
    folder = tmp_path_factory.mktemp("voice")
    seed_folder = tmp_path_factory.mktemp("seed")
    # bootstrap: a 5 s tone reference is enough for the model to run; quality is not under test here
    t = np.arange(24000 * 5) / 24000
    sf.write(seed_folder / "ref.wav", (0.2 * np.sin(2 * np.pi * 180 * t)).astype(np.float32), 24000)
    (seed_folder / "ref.json").write_text(json.dumps({"ref_text": "Hello.", "language": "en"}))
    out = engine.synthesize("The river flows east, and the town waits by the water.", seed_folder, seed=1)
    sf.write(folder / "ref.wav", out.audio, out.sample_rate)
    (folder / "ref.json").write_text(
        json.dumps({"ref_text": "The river flows east, and the town waits by the water.", "language": "en-GB"})
    )
    return folder


def test_bf16_synthesises_and_the_seed_is_reproducible(engine, voice):
    a = engine.synthesize("A short sentence for the test.", voice, seed=42)
    b = engine.synthesize("A short sentence for the test.", voice, seed=42)
    c = engine.synthesize("A short sentence for the test.", voice, seed=43)
    assert a.sample_rate == 24000 and a.duration_s > 0.5
    assert float(np.sqrt(np.mean(a.audio**2))) > 1e-3
    assert a.audio.shape == b.audio.shape and np.allclose(a.audio, b.audio, atol=1e-4)
    assert a.audio.shape != c.audio.shape or not np.allclose(a.audio, c.audio, atol=1e-4)
