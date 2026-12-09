"""Audio IO and clone sample validation (FR-4, AC-2, AC-15 uploads)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pyloudnorm as pyln
import pytest
import soundfile as sf
from fixtures.make_fixtures import (
    HERE,
    make_clipped,
    make_not_audio,
    make_silence,
    make_tone,
    voice_like,
)

from voiceloom.audio import io
from voiceloom.audio.sample import prepare_sample
from voiceloom.config import Settings
from voiceloom.errors import AppError


@pytest.fixture
def cfg(tmp_path) -> Settings:
    return Settings(data=tmp_path / "data")


@pytest.fixture
def ff_calls(monkeypatch):
    """Record every subprocess the audio module starts."""
    calls: list[list[str]] = []
    real = subprocess.run

    def spy(cmd, *a, **kw):
        calls.append(list(cmd))
        return real(cmd, *a, **kw)

    monkeypatch.setattr(io.subprocess, "run", spy)
    return calls


def code_of(fn, *args) -> str:
    with pytest.raises(AppError) as exc:
        fn(*args)
    assert exc.value.status == 422
    return exc.value.code


def test_valid_sample_decodes_to_24k_mono_and_normalises(tmp_path, cfg):
    src = make_tone(tmp_path / "voice.wav", 30, lead_silence_s=2.0, stereo=True)
    s = prepare_sample(src, cfg)
    assert s.sample_rate == 24000
    assert s.audio.ndim == 1 and s.audio.dtype == np.float32
    assert 29.5 <= s.duration_s <= 30.5  # leading/trailing silence trimmed
    assert s.trimmed_s >= 3.5
    measured = pyln.Meter(24000).integrated_loudness(s.audio.astype(np.float64))
    assert abs(measured - cfg.target_lufs) <= 1.0
    assert abs(s.loudness_out - cfg.target_lufs) <= 1.0
    assert np.max(np.abs(s.audio)) < 1.0


def test_rejections_have_distinct_codes(tmp_path, cfg):
    codes = {
        "too_short": code_of(prepare_sample, make_tone(tmp_path / "short.wav", 5), cfg),
        "too_long": code_of(prepare_sample, make_tone(tmp_path / "long.wav", 120, stereo=False), cfg),
        "silent": code_of(prepare_sample, make_silence(tmp_path / "silent.wav"), cfg),
        "clipped": code_of(prepare_sample, make_clipped(tmp_path / "clipped.wav"), cfg),
        "not_audio": code_of(prepare_sample, make_not_audio(tmp_path / "notes.wav"), cfg),
    }
    assert codes == {k: k for k in codes}
    assert len(set(codes.values())) == 5


def test_silence_padding_does_not_rescue_a_short_sample(tmp_path, cfg):
    src = make_tone(tmp_path / "padded.wav", 6, lead_silence_s=5.0)
    assert code_of(prepare_sample, src, cfg) == "too_short"


def test_decode_resamples_to_mono_24k(tmp_path):
    src = make_tone(tmp_path / "stereo.wav", 2.0, stereo=True)
    audio = io.decode(src)
    assert audio.ndim == 1 and audio.dtype == np.float32
    assert abs(len(audio) - 48000) <= 50


def test_committed_tone_fixture_decodes():
    audio = io.decode(HERE / "tone.wav")
    assert abs(len(audio) - 24000) <= 10
    assert np.max(np.abs(audio)) > 0.1


def test_wav_bytes_and_write_wav_are_pcm16(tmp_path):
    audio = voice_like(0.5, sr=24000)
    out = io.write_wav(tmp_path / "x" / "out.wav", audio)
    info = sf.info(str(out))
    assert (info.samplerate, info.channels, info.subtype) == (24000, 1, "PCM_16")
    assert not list(out.parent.glob(".*.tmp"))
    assert io.wav_bytes(audio)[:4] == b"RIFF"


def test_container_outside_allowlist_refused_before_ffmpeg(tmp_path, ff_calls):
    aiff = tmp_path / "voice.wav"
    sf.write(aiff, voice_like(12.0), 44100, format="AIFF")
    with pytest.raises(AppError) as exc:
        io.decode(aiff)
    assert exc.value.code == "unsupported_format"
    assert [c[0] for c in ff_calls] == ["ffprobe"]  # only probed, never decoded


@pytest.mark.parametrize(
    "src",
    [
        "http://example.com/a.wav",
        "concat:/etc/passwd|/tmp/a.wav",
        "file:/tmp/a.wav",
        "pipe:0",
        "https://x/y.m3u8",
    ],
)
def test_url_and_protocol_inputs_refused_before_any_subprocess(src, ff_calls):
    with pytest.raises(AppError) as exc:
        io.decode(src)
    assert exc.value.code == "invalid_input"
    with pytest.raises(AppError):
        io.probe(src)
    assert ff_calls == []


def test_ffmpeg_invocations_are_locked_down(tmp_path, ff_calls):
    io.decode(make_tone(tmp_path / "a.wav", 1.0))
    ffprobe, ffmpeg = ff_calls
    for cmd in (ffprobe, ffmpeg):
        i = cmd.index("-protocol_whitelist")
        assert cmd[i + 1] == "file"
    assert "-nostdin" in ffmpeg


def test_timeout_becomes_app_error(tmp_path, monkeypatch):
    def slow(cmd, *a, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(io.subprocess, "run", slow)
    with pytest.raises(AppError) as exc:
        io.probe(make_tone(tmp_path / "a.wav", 1.0))
    assert exc.value.code == "decode_timeout"


def test_missing_file_is_not_audio(tmp_path):
    with pytest.raises(AppError) as exc:
        io.probe(Path(tmp_path / "nope.wav"))
    assert exc.value.code == "not_audio"
