"""Qwen3-TTS engine arguments (AC-7, AC-8): model and revision, sampling, lang_code and seed.

mlx_audio and mlx.core are replaced with stubs in sys.modules, so no model library is imported or loaded."""

from __future__ import annotations

import json
import sys
import types
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from voiceloom.config import Settings
from voiceloom.engines.qwen3tts import LANG_CODES, Qwen3TTSEngine, lang_code

BF16 = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16"
EIGHT_BIT = "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit"


class StubModel:
    def __init__(self):
        self.calls: list[dict] = []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        yield SimpleNamespace(audio=np.zeros(2400, dtype=np.float32))


@pytest.fixture
def mlx_stubs(monkeypatch):
    """Fake `mlx_audio.tts.utils.load` and `mlx.core.random.seed`; returns a record of what they saw."""
    rec = SimpleNamespace(loads=[], seeds=[], model=StubModel())

    def load(repo, revision=None, **kw):
        rec.loads.append((repo, revision))
        return rec.model

    utils = types.ModuleType("mlx_audio.tts.utils")
    utils.load = load
    core = types.ModuleType("mlx.core")
    core.random = SimpleNamespace(seed=lambda s: rec.seeds.append(s))
    mlx = types.ModuleType("mlx")
    mlx.core = core
    for name, mod in {
        "mlx_audio": types.ModuleType("mlx_audio"),
        "mlx_audio.tts": types.ModuleType("mlx_audio.tts"),
        "mlx_audio.tts.utils": utils,
        "mlx": mlx,
        "mlx.core": core,
    }.items():
        monkeypatch.setitem(sys.modules, name, mod)
    return rec


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    import os

    for var in list(os.environ):
        if var.startswith("VOICELOOM_"):
            monkeypatch.delenv(var)


def _voice(tmp_path, language="en"):
    folder = tmp_path / "voice"
    folder.mkdir()
    sf.write(folder / "ref.wav", np.zeros(24000 * 4, dtype=np.float32), 24000)
    (folder / "ref.json").write_text(json.dumps({"ref_text": "Hello there.", "language": language}))
    return folder


def test_default_bf16_revision(mlx_stubs):
    Qwen3TTSEngine(Settings()).load()
    assert mlx_stubs.loads == [(BF16, "a6eb4f68e4b056f1215157bb696209bc82a6db48")]


def test_8bit_model_gets_its_pin(mlx_stubs, monkeypatch):
    monkeypatch.setenv("VOICELOOM_QWEN3_MODEL", EIGHT_BIT)
    Qwen3TTSEngine(Settings()).load()
    assert mlx_stubs.loads == [(EIGHT_BIT, "e7dd0585652209fa0d7783659aad4e8a324de11c")]


def test_explicit_revision_is_used(mlx_stubs, monkeypatch):
    monkeypatch.setenv("VOICELOOM_QWEN3_REVISION", "abc123")
    Qwen3TTSEngine(Settings()).load()
    assert mlx_stubs.loads == [(BF16, "abc123")]


def test_sampling_lang_and_seed(mlx_stubs, tmp_path):
    engine = Qwen3TTSEngine(Settings())
    out = engine.synthesize("Hi.", _voice(tmp_path, "en"), seed=1234)
    call = mlx_stubs.model.calls[-1]
    assert (call["temperature"], call["top_p"], call["top_k"], call["repetition_penalty"]) == (0.6, 0.9, 50, 1.05)
    assert call["lang_code"] == "english" and call["ref_text"] == "Hello there."
    assert mlx_stubs.seeds == [1234]
    assert out.sample_rate == 24000 and out.audio.size == 2400
    (tmp_path / "gb").mkdir()
    engine.synthesize("Hi again.", _voice(tmp_path / "gb", "en-GB"), seed=1235)
    assert mlx_stubs.model.calls[-1]["lang_code"] == "english" and mlx_stubs.seeds == [1234, 1235]


def test_unknown_language_is_auto_and_no_seed_skips_seeding(mlx_stubs, tmp_path):
    engine = Qwen3TTSEngine(Settings())
    engine.synthesize("Hi.", _voice(tmp_path, "xx"))
    assert mlx_stubs.model.calls[-1]["lang_code"] == "auto"
    assert mlx_stubs.seeds == []


def test_sampling_follows_settings(mlx_stubs, tmp_path, monkeypatch):
    monkeypatch.setenv("VOICELOOM_QWEN3_TEMPERATURE", "0.3")
    monkeypatch.setenv("VOICELOOM_QWEN3_TOP_K", "20")
    Qwen3TTSEngine(Settings()).synthesize("Hi.", _voice(tmp_path), seed=0)
    call = mlx_stubs.model.calls[-1]
    assert call["temperature"] == 0.3 and call["top_k"] == 20
    assert mlx_stubs.seeds == [0]  # seed 0 is a seed, not "no seed"


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("en-GB", "english"),
        ("en", "english"),
        ("EN_us", "english"),
        ("zh-CN", "chinese"),
        ("pt-BR", "portuguese"),
        ("xx", "auto"),
        ("", "auto"),
        (None, "auto"),
    ],
)
def test_lang_code(language, expected):
    assert lang_code(language) == expected


def test_lang_codes_cover_fr12():
    assert set(LANG_CODES) == {"en", "zh", "ja", "ko", "de", "fr", "ru", "pt", "es", "it"}
