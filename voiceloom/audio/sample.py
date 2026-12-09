"""Clone sample validation and normalisation (FR-4).

Order: allowlisted audio -> silent -> clipped -> trim silence -> length bounds -> LUFS normalise.
Each rejection is an AppError (422) with its own code.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np
import pyloudnorm as pyln

from voiceloom.audio import io
from voiceloom.config import Settings
from voiceloom.errors import AppError

SILENT_PEAK = 10 ** (-50 / 20)  # whole sample quieter than -50 dBFS peak
TRIM_THRESHOLD_DB = -45.0  # frames below this (RMS, dBFS) at either end are trimmed
TRIM_FRAME_S = 0.02
TRIM_PAD_S = 0.1
CLIP_LEVEL = 0.999
CLIP_MAX_FRACTION = 0.001  # more than 0.1 % of samples at full scale = clipped
PEAK_CEILING = 10 ** (-1 / 20)  # keep a -1 dBFS ceiling after loudness gain


@dataclass(frozen=True)
class PreparedSample:
    audio: np.ndarray
    sample_rate: int
    duration_s: float
    trimmed_s: float
    loudness_in: float
    loudness_out: float


def _reject(code: str, message: str, **details: object) -> AppError:
    return AppError(code, message, 422, details or None)


def trim_silence(audio: np.ndarray, sample_rate: int) -> np.ndarray:
    frame = max(1, int(TRIM_FRAME_S * sample_rate))
    n = len(audio) // frame
    if n == 0:
        return audio[:0]
    frames = audio[: n * frame].reshape(n, frame).astype(np.float64)
    rms = np.sqrt(np.mean(frames**2, axis=1))
    loud = np.nonzero(20 * np.log10(np.maximum(rms, 1e-10)) > TRIM_THRESHOLD_DB)[0]
    if loud.size == 0:
        return audio[:0]
    pad = int(TRIM_PAD_S * sample_rate)
    start = max(0, loud[0] * frame - pad)
    end = min(len(audio), (loud[-1] + 1) * frame + pad)
    return audio[start:end]


def is_clipped(audio: np.ndarray) -> bool:
    if audio.size == 0:
        return False
    return float(np.mean(np.abs(audio) >= CLIP_LEVEL)) > CLIP_MAX_FRACTION


def normalise_loudness(
    audio: np.ndarray, sample_rate: int, target_lufs: float
) -> tuple[np.ndarray, float, float]:
    meter = pyln.Meter(sample_rate)
    data = audio.astype(np.float64)
    before = float(meter.integrated_loudness(data))
    if not np.isfinite(before):
        raise _reject("silent", "The sample is silent.")
    out = data * 10 ** ((target_lufs - before) / 20)
    peak = float(np.max(np.abs(out))) if out.size else 0.0
    if peak > PEAK_CEILING:
        out *= PEAK_CEILING / peak
    after = float(meter.integrated_loudness(out))
    return out.astype(np.float32), before, after


def prepare_sample(path: str | os.PathLike[str], settings: Settings) -> PreparedSample:
    """Validate an uploaded sample file and return it trimmed, mono, 24 kHz and loudness-normalised."""
    sr = io.DEFAULT_SR
    info = io.probe(path, ffprobe=settings.ffprobe)
    if 0 < info.duration_s < settings.sample_min_s:
        raise _reject(
            "too_short",
            f"The sample must be at least {settings.sample_min_s:g} s.",
            duration_s=info.duration_s,
        )
    # Decode at most a bit past the maximum: longer than that is too long however much silence it has.
    cap = settings.sample_max_s * 2 + 5
    audio = io.decode(path, sample_rate=sr, ffmpeg=settings.ffmpeg, ffprobe=settings.ffprobe, max_s=cap)
    if audio.size == 0 or float(np.max(np.abs(audio))) < SILENT_PEAK:
        raise _reject("silent", "The sample is silent.")
    if is_clipped(audio):
        raise _reject("clipped", "The sample is clipped (too loud). Record it a little quieter.")
    raw_s = len(audio) / sr
    trimmed = trim_silence(audio, sr)
    duration = len(trimmed) / sr
    if trimmed.size == 0:
        raise _reject("silent", "The sample is silent.")
    if duration < settings.sample_min_s:
        raise _reject(
            "too_short", f"The sample must be at least {settings.sample_min_s:g} s.", duration_s=duration
        )
    if duration > settings.sample_max_s or info.duration_s > cap:
        raise _reject(
            "too_long", f"The sample must be at most {settings.sample_max_s:g} s.", duration_s=duration
        )
    normalised, before, after = normalise_loudness(trimmed, sr, settings.target_lufs)
    return PreparedSample(
        audio=normalised,
        sample_rate=sr,
        duration_s=round(duration, 3),
        trimmed_s=round(raw_s - duration, 3),
        loudness_in=before,
        loudness_out=after,
    )
