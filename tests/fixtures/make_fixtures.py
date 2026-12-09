"""Generate audio fixtures at test time (only tone.wav is committed).

Run directly to regenerate tone.wav:  .venv/bin/python tests/fixtures/make_fixtures.py
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf

HERE = Path(__file__).resolve().parent


def voice_like(seconds: float, sr: int = 44100, amp: float = 0.3, seed: int = 0) -> np.ndarray:
    """A deterministic, speech-like signal: a few harmonics with a syllable-rate envelope."""
    t = np.arange(int(seconds * sr)) / sr
    rng = np.random.default_rng(seed)
    sig = sum(np.sin(2 * np.pi * f * t) / (i + 1) for i, f in enumerate((140, 280, 420, 700)))
    env = 0.6 + 0.4 * np.sin(2 * np.pi * 4 * t) ** 2
    sig = sig * env + 0.01 * rng.standard_normal(t.size)
    return (amp * sig / np.max(np.abs(sig))).astype(np.float32)


def write(path: Path, audio: np.ndarray, sr: int = 44100, stereo: bool = False) -> Path:
    data = np.stack([audio, audio], axis=1) if stereo else audio
    sf.write(path, data, sr, subtype="PCM_16")
    return path


def make_tone(path: Path, seconds: float, *, lead_silence_s: float = 0.0, stereo: bool = True) -> Path:
    sr = 44100
    audio = voice_like(seconds, sr)
    if lead_silence_s:
        pad = np.zeros(int(lead_silence_s * sr), dtype=np.float32)
        audio = np.concatenate([pad, audio, pad])
    return write(path, audio, sr, stereo=stereo)


def make_silence(path: Path, seconds: float = 30.0) -> Path:
    return write(path, np.zeros(int(seconds * 44100), dtype=np.float32))


def make_clipped(path: Path, seconds: float = 30.0) -> Path:
    audio = np.clip(voice_like(seconds, amp=1.0) * 4.0, -1.0, 1.0)
    return write(path, audio)


def make_not_audio(path: Path) -> Path:
    path.write_bytes(b"this is a text file, not audio\n" * 100)
    return path


if __name__ == "__main__":
    write(HERE / "tone.wav", voice_like(1.0, sr=24000), sr=24000)
    print(HERE / "tone.wav")
