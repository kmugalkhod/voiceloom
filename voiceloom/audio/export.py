"""Export Builder (ADR-0006): narration WAV, MP3, timings JSON and SRT for a finished generation.

The WAV and the timings come from one in-memory concatenation, measured in integer sample counts:
segment i starts after the previous segments plus i pauses, and its start/end measure only its own audio,
so the pause belongs to no segment. Each joint gets a 5 ms fade (inside the segment audio, so lengths do not
change). The MP3 is encoded from that WAV with libmp3lame (CBR 192 kbps), resampled to 44.1 kHz: at the WAV's
24 kHz an MP3 is MPEG-2, whose bitrate tops out at 160 kbps (T-36). The WAV stays at 24 kHz. Builds are
serialised per generation and cached by `segments_hash`.
"""

from __future__ import annotations

import hashlib
import io as _io
import json
import logging
import subprocess
import tempfile
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from voiceloom.audio import io
from voiceloom.errors import AppError

log = logging.getLogger("voiceloom.export")

FORMATS = ("wav", "mp3", "json", "srt")
# 192 kbps needs MPEG-1 (32/44.1/48 kHz); MPEG-2 at the engines' 24 kHz caps at 160 kbps.
MP3_SAMPLE_RATE = 44_100
# Part of segments_hash: bump it whenever the encoders change, so cached exports get rebuilt.
# 2: MP3 at 44.1 kHz / 192 kbps (T-36); version 1 MP3s were 160 kbps at 24 kHz.
EXPORT_FORMAT_VERSION = 2
FADE_S = 0.005
DEFAULT_PAUSE_MS = 300
MEDIA_TYPES = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "json": "application/json",
    "srt": "application/x-subrip",
}

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def generation_lock(generation_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(generation_id, threading.Lock())


def export_key(generation_id: str, fmt: str) -> str:
    return f"exports/{generation_id}/narration.{fmt}"


def pause_ms_of(generation: dict[str, Any]) -> int:
    try:
        value = json.loads(generation.get("settings_json") or "{}").get("pause_ms", DEFAULT_PAUSE_MS)
        return max(0, min(5000, int(value)))
    except (TypeError, ValueError):
        return DEFAULT_PAUSE_MS


def segments_hash(
    segments: Sequence[dict[str, Any]],
    pause_ms: int,
    sample_rate: int,
    version: int | None = None,
    *,
    title: str = "",
    voice: str = "",
) -> str:
    """sha256 over (segment id, take, idx) in order, plus pause_ms, the sample rate, the export format version,
    and the title and voice name the timings JSON carries (renaming either rebuilds the exports)."""
    h = hashlib.sha256()
    for seg in sorted(segments, key=lambda s: (s["idx"], s["id"])):
        h.update(f"{seg['id']}|{seg['take']}|{float(seg['idx'])!r}\n".encode())
    v = EXPORT_FORMAT_VERSION if version is None else version
    h.update(f"pause={int(pause_ms)}|sr={int(sample_rate)}|v={int(v)}".encode())
    h.update(b"\0" + json.dumps([title or "", voice or ""], ensure_ascii=False).encode())
    return h.hexdigest()


@dataclass(frozen=True)
class Narration:
    audio: np.ndarray
    sample_rate: int
    spans: list[tuple[int, int]]  # (start, end) sample offsets of each segment's own audio

    @property
    def duration_s(self) -> float:
        return len(self.audio) / self.sample_rate

    def timings(self) -> list[tuple[float, float]]:
        return [(round(a / self.sample_rate, 3), round(b / self.sample_rate, 3)) for a, b in self.spans]


def _fade(x: np.ndarray, n: int, *, fade_in: bool, fade_out: bool) -> np.ndarray:
    n = min(n, len(x) // 2)
    if n <= 0:
        return x
    x = x.copy()
    ramp = np.linspace(0.0, 1.0, n, endpoint=False, dtype=np.float32)
    if fade_in:
        x[:n] *= ramp
    if fade_out:
        x[-n:] *= ramp[::-1]
    return x


def concatenate(clips: Sequence[np.ndarray], sample_rate: int, pause_ms: int) -> Narration:
    """Join clips with pause_ms of silence and a 5 ms fade at each joint."""
    pause = int(round(pause_ms * sample_rate / 1000))
    fade = int(round(FADE_S * sample_rate))
    parts: list[np.ndarray] = []
    spans: list[tuple[int, int]] = []
    pos = 0
    last = len(clips) - 1
    for i, clip in enumerate(clips):
        clip = np.asarray(clip, dtype=np.float32).reshape(-1)
        if i:
            parts.append(np.zeros(pause, dtype=np.float32))
            pos += pause
        parts.append(_fade(clip, fade, fade_in=i > 0, fade_out=i < last))
        spans.append((pos, pos + len(clip)))
        pos += len(clip)
    audio = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
    return Narration(audio=audio, sample_rate=sample_rate, spans=spans)


def timings_document(
    generation: dict[str, Any], voice: str, narration: Narration, texts: Sequence[str]
) -> dict[str, Any]:
    return {
        "generation_id": generation["id"],
        "title": generation.get("title") or "",
        "voice": voice,
        "sample_rate": narration.sample_rate,
        "duration": round(narration.duration_s, 3),
        "segments": [
            {"index": i, "text": text, "start": start, "end": end}
            for i, (text, (start, end)) in enumerate(zip(texts, narration.timings(), strict=True), start=1)
        ],
    }


def _srt_time(seconds: float) -> str:
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt(timings: Sequence[tuple[float, float]], texts: Sequence[str]) -> str:
    cues = [
        f"{i}\n{_srt_time(start)} --> {_srt_time(end)}\n{' '.join(text.split())}\n"
        for i, (text, (start, end)) in enumerate(zip(texts, timings, strict=True), start=1)
    ]
    return "\n".join(cues)


def encode_mp3(
    wav_path: Path,
    *,
    ffmpeg: str = "ffmpeg",
    bitrate: str = "192k",
    sample_rate: int = MP3_SAMPLE_RATE,
    timeout_s: float = 300.0,
) -> bytes:
    """Encode a local WAV to CBR MP3 (MPEG-1 layer III at `sample_rate`) with libmp3lame; returns the bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "narration.mp3"
        cmd = [
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-protocol_whitelist", "file",
            "-i", str(wav_path), "-codec:a", "libmp3lame", "-ar", str(sample_rate), "-b:a", bitrate,
            "-f", "mp3", str(out),
        ]  # fmt: skip
        try:
            proc = subprocess.run(
                cmd, capture_output=True, timeout=timeout_s, stdin=subprocess.DEVNULL, check=False
            )
        except FileNotFoundError as exc:
            raise AppError("ffmpeg_missing", f"{ffmpeg} is not installed.", 500) from exc
        except subprocess.TimeoutExpired as exc:
            raise AppError("export_timeout", "Encoding the MP3 took too long.", 500) from exc
        if proc.returncode != 0:
            # ffmpeg's stderr names local paths: log it, never return it to the client
            log.error("ffmpeg failed (%s): %s", proc.returncode, proc.stderr.decode(errors="replace")[-2000:])
            raise AppError("export_failed", "Encoding the MP3 failed.", 500)
        return out.read_bytes()


def _read_clip(blobs: Any, key: str) -> tuple[np.ndarray, int]:
    audio, sr = sf.read(_io.BytesIO(blobs.get(key)), dtype="float32", always_2d=False)
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return audio.astype(np.float32), int(sr)


def not_ready(segments: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"segment_id": s["id"], "index": i, "status": s["status"]}
        for i, s in enumerate(segments, start=1)
        if s["status"] != "done" or not s.get("audio_blob")
    ]


def build_exports(
    store: Any,
    blobs: Any,
    generation_id: str,
    *,
    voice: str | None = None,
    ffmpeg: str = "ffmpeg",
    bitrate: str = "192k",
) -> dict[str, str]:
    """Build (or reuse) all four exports for a generation and return {format: blob key}.

    Raises AppError 404 if the generation is gone and 409 `export_not_ready` listing the segments that are not
    done. Concurrent calls for one generation wait for each other and then reuse the cached result.
    """
    with generation_lock(generation_id):
        gen = store.get_generation(generation_id)
        if gen is None:
            raise AppError("not_found", "Generation not found.", 404)
        segments = store.list_segments(generation_id)
        pending = not_ready(segments)
        if pending or not segments:
            raise AppError(
                "export_not_ready", "Some segments are not ready yet.", 409, {"not_ready": pending}
            )
        pause_ms = pause_ms_of(gen)
        clips = [_read_clip(blobs, s["audio_blob"]) for s in segments]
        rates = {sr for _, sr in clips}
        if len(rates) != 1:
            raise AppError(
                "export_failed", "Segments have different sample rates.", 500, {"rates": sorted(rates)}
            )
        sample_rate = rates.pop()
        voice = voice or gen["voice_id"]
        digest = segments_hash(segments, pause_ms, sample_rate, title=gen.get("title") or "", voice=voice)
        cached = {row["format"]: row for row in store.list_exports(generation_id)}
        if all(
            f in cached and cached[f]["segments_hash"] == digest and blobs.exists(cached[f]["blob"])
            for f in FORMATS
        ):
            return {f: cached[f]["blob"] for f in FORMATS}

        narration = concatenate([c for c, _ in clips], sample_rate, pause_ms)
        texts = [s["text"] for s in segments]
        keys = {f: export_key(generation_id, f) for f in FORMATS}
        wav = io.wav_bytes(narration.audio, sample_rate)
        blobs.put(keys["wav"], wav)
        doc = timings_document(gen, voice, narration, texts)
        blobs.put(keys["json"], json.dumps(doc, ensure_ascii=False, indent=2).encode())
        blobs.put(keys["srt"], srt(narration.timings(), texts).encode())
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "narration.wav"
            wav_path.write_bytes(wav)
            blobs.put(keys["mp3"], encode_mp3(wav_path, ffmpeg=ffmpeg, bitrate=bitrate))
        for f in FORMATS:
            store.upsert_export(generation_id, f, keys[f], digest)
        return keys


def invalidate(store: Any, blobs: Any, generation_id: str) -> None:
    """Drop the cached exports (call on any segment change)."""
    for key in store.delete_exports(generation_id):
        blobs.delete(key)
