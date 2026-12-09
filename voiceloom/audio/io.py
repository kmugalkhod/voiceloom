"""ffprobe/ffmpeg wrappers (ARCHITECTURE Security, Uploads).

Inputs must be local files in an allowlisted container. Every call uses `-nostdin`,
`-protocol_whitelist file` and a timeout, so playlists, concat tricks and URLs cannot fetch anything.
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from voiceloom.errors import AppError

DEFAULT_SR = 24000
DEFAULT_TIMEOUT_S = 60.0
# ffprobe format_name tokens we accept: wav, mp3, mov/mp4 (m4a), flac, ogg, matroska/webm.
ALLOWED_FORMATS = frozenset({"wav", "mp3", "mov", "mp4", "m4a", "flac", "ogg", "matroska", "webm"})
_PROTOCOL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")


@dataclass(frozen=True)
class ProbeInfo:
    format_name: str
    duration_s: float
    sample_rate: int | None
    channels: int | None


def _local_input(path: str | os.PathLike[str]) -> Path:
    """Refuse URLs, protocol prefixes (concat:, http:, pipe:) and anything that isn't a regular file."""
    raw = os.fspath(path)
    if _PROTOCOL_RE.match(raw) or "://" in raw:
        raise AppError("invalid_input", "Only local files can be read.", 400)
    p = Path(raw).resolve()
    if not p.is_file():
        raise AppError("not_audio", "The file could not be read as audio.", 422)
    return p


def _run(cmd: list[str], timeout_s: float, what: str) -> bytes:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=timeout_s, stdin=subprocess.DEVNULL, check=False
        )
    except FileNotFoundError as exc:
        raise AppError("ffmpeg_missing", f"{cmd[0]} is not installed.", 500) from exc
    except subprocess.TimeoutExpired as exc:
        raise AppError("decode_timeout", f"{what} took too long.", 422) from exc
    if proc.returncode != 0:
        raise AppError("not_audio", "The file could not be read as audio.", 422)
    return proc.stdout


def probe(path: str | os.PathLike[str], *, ffprobe: str = "ffprobe", timeout_s: float = 20.0) -> ProbeInfo:
    """Identify the container by content and check it against the allowlist."""
    src = _local_input(path)
    out = _run(
        [
            ffprobe, "-v", "error", "-protocol_whitelist", "file",
            "-show_entries", "format=format_name,duration:stream=codec_type,sample_rate,channels",
            "-of", "json", str(src),
        ],
        timeout_s,
        "Reading the file",
    )  # fmt: skip
    try:
        data = json.loads(out or b"{}")
    except ValueError as exc:
        raise AppError("not_audio", "The file could not be read as audio.", 422) from exc
    fmt = data.get("format") or {}
    format_name = str(fmt.get("format_name") or "")
    tokens = set(format_name.split(","))
    audio = [s for s in data.get("streams") or [] if s.get("codec_type") == "audio"]
    if not format_name or not audio:
        raise AppError("not_audio", "The file contains no audio.", 422)
    if not tokens & ALLOWED_FORMATS:
        raise AppError(
            "unsupported_format",
            "Use a WAV, MP3, M4A, FLAC, OGG or WebM file.",
            422,
            {"format": format_name},
        )
    try:
        duration = float(fmt.get("duration") or 0.0)
    except ValueError:
        duration = 0.0
    sr = audio[0].get("sample_rate")
    return ProbeInfo(
        format_name=format_name,
        duration_s=duration,
        sample_rate=int(sr) if sr else None,
        channels=audio[0].get("channels"),
    )


def decode(
    path: str | os.PathLike[str],
    *,
    sample_rate: int = DEFAULT_SR,
    ffmpeg: str = "ffmpeg",
    ffprobe: str = "ffprobe",
    timeout_s: float = DEFAULT_TIMEOUT_S,
    max_s: float | None = None,
) -> np.ndarray:
    """Probe (allowlist), then decode to mono float32 at sample_rate. max_s caps how much is decoded."""
    src = _local_input(path)
    probe(src, ffprobe=ffprobe)
    cmd = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file",
        "-i",
        str(src),
    ]
    if max_s is not None:
        cmd += ["-t", f"{max_s:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "-acodec", "pcm_f32le", "pipe:1"]
    raw = _run(cmd, timeout_s, "Decoding the file")
    return np.frombuffer(raw, dtype="<f4").astype(np.float32)


def wav_bytes(audio: np.ndarray, sample_rate: int = DEFAULT_SR) -> bytes:
    """Mono float audio -> 16-bit PCM WAV bytes."""
    buf = io.BytesIO()
    sf.write(
        buf,
        np.clip(np.asarray(audio, dtype=np.float32), -1.0, 1.0),
        sample_rate,
        format="WAV",
        subtype="PCM_16",
    )
    return buf.getvalue()


def write_wav(path: str | os.PathLike[str], audio: np.ndarray, sample_rate: int = DEFAULT_SR) -> Path:
    """Write PCM16 WAV atomically (temp name, then os.replace)."""
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp")
    tmp.write_bytes(wav_bytes(audio, sample_rate))
    os.replace(tmp, dest)
    return dest
