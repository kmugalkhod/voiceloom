"""Exports (FR-14) and segment audio: built in the API by the Export Builder (ADR-0006), cached by segments_hash.

Each joint's pause is the `pause_after_ms` of the segment before it, or the generation's `pause_ms` for legacy
segments: `build_exports` reads both from the same rows it concatenates (FR-19). Exports are rebuilt only when the
segments (or a pause) change: every segment edit, regenerate, insert or
delete drops the cached rows, and `build_exports` also compares the hash before reusing a blob.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from voiceloom.audio.export import MEDIA_TYPES, build_exports
from voiceloom.errors import AppError
from voiceloom.services.generations import Backends, get_row, voice_names

FILENAME_MAX = 80


@dataclass(frozen=True)
class BlobFile:
    key: str
    media_type: str
    filename: str | None = None


def filename_for(title: str, generation_id: str, fmt: str) -> str:
    """A safe download name from the title: ASCII letters, digits, dashes and underscores only."""
    ascii_title = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode()
    stem = re.sub(r"[^A-Za-z0-9]+", "-", ascii_title).strip("-").lower()[:FILENAME_MAX].strip("-")
    return f"{stem or 'voiceloom-' + generation_id.lower()}.{fmt}"


def export(b: Backends, generation_id: str, fmt: str) -> BlobFile:
    """Build (or reuse) the exports and return the requested one. 409 `export_not_ready` lists the segments
    that are not done yet."""
    gen = get_row(b, generation_id)
    name = voice_names(b).get(gen["voice_id"], (None, False))[0]
    keys = build_exports(
        b.store,
        b.blobs,
        generation_id,
        voice=name or gen["voice_id"],
        ffmpeg=b.settings.ffmpeg,
        bitrate=b.settings.mp3_bitrate,
    )
    return BlobFile(keys[fmt], MEDIA_TYPES[fmt], filename_for(gen["title"], generation_id, fmt))


def segment_audio(b: Backends, segment_id: str) -> BlobFile:
    """The segment's current take. 404 when the segment is unknown or deleted, or has no audio yet."""
    seg = b.store.get_segment(segment_id)
    if seg is None or not seg["audio_blob"] or not b.blobs.exists(seg["audio_blob"]):
        raise AppError("not_found", "This sentence has no audio yet.", 404)
    return BlobFile(seg["audio_blob"], "audio/wav")
