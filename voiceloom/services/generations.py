"""Generations use cases (FR-6 to FR-8, FR-12, FR-15, FR-16): create, get, list/search, cancel, delete.

Voice ids: a ULID is a cloned voice (a `voices` row). Anything else is a stock voice id of the stock engine,
and `engine:voice` is accepted too. Each state change runs in one transaction with its jobs and events.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from voiceloom.config import Settings
from voiceloom.engines.registry import UnknownEngineError, stock_voices
from voiceloom.errors import AppError
from voiceloom.ids import is_valid_id
from voiceloom.queue import PRIORITY_BULK, JobQueue
from voiceloom.store import BlobStore, MetadataStore
from voiceloom.text.pacing import pause_for
from voiceloom.text.split import split_script

TITLE_WORDS = 8
TITLE_MAX = 120
ACTIVE = ("queued", "generating")


@dataclass(frozen=True)
class Backends:
    settings: Settings
    store: MetadataStore
    blobs: BlobStore
    queue: JobQueue


def not_found() -> AppError:
    return AppError("not_found", "Generation not found.", 404)


# -- voices ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class VoiceRef:
    id: str
    engine: str
    name: str


def resolve_voice(b: Backends, voice_id: str) -> VoiceRef:
    """The engine for a voice id, or 422 when the voice does not exist or cannot be used yet."""
    if is_valid_id(voice_id):
        row = b.store.get_voice(voice_id)
        if row is None or row["deleted_at"]:
            raise AppError("unknown_voice", "That voice does not exist.", 422, {"voice_id": voice_id})
        if row["status"] != "ready":
            raise AppError(
                "voice_not_ready", "That voice is not ready yet.", 422, {"voice_id": voice_id, "status": row["status"]}
            )
        return VoiceRef(voice_id, row["engine"], row["name"])
    engine, sep, stock_id = voice_id.partition(":")
    if not sep:
        engine, stock_id = b.settings.stock_engine, voice_id
    try:
        match = next((v for v in stock_voices(engine) if v.id == stock_id), None)
    except UnknownEngineError:
        match = None
    if match is None:
        raise AppError("unknown_voice", "That voice does not exist.", 422, {"voice_id": voice_id})
    return VoiceRef(voice_id, engine, match.name)


def resolve_voice_engine(b: Backends, voice_id: str) -> str:
    """The engine of an existing generation's voice (no readiness check: the worker reports a deleted voice)."""
    if is_valid_id(voice_id):
        row = b.store.get_voice(voice_id)
        return row["engine"] if row else b.settings.clone_engine
    engine, sep, _ = voice_id.partition(":")
    return engine if sep else b.settings.stock_engine


def voice_names(b: Backends) -> dict[str, tuple[str, bool]]:
    """voice id -> (name, deleted) for every stock and cloned voice, deleted ones included."""
    names: dict[str, tuple[str, bool]] = {}
    try:
        for v in stock_voices(b.settings.stock_engine):
            names[v.id] = (v.name, False)
            names[f"{v.engine}:{v.id}"] = (v.name, False)
    except UnknownEngineError:
        pass
    for row in b.store.list_voices(include_deleted=True):
        names[row["id"]] = (row["name"], bool(row["deleted_at"]))
    return names


# -- output shapes ---------------------------------------------------------------------------------------


def segment_out(row: dict[str, Any], position: int | None = None) -> dict[str, Any]:
    """Public segment shape. `idx` is the ordering rank (a float after inserts, as in SSE events);
    `position` is the 1-based place in the list, always contiguous."""
    out = {
        "id": row["id"],
        "generation_id": row["generation_id"],
        "idx": row["idx"],
        "text": row["text"],
        "status": row["status"],
        "error": row["error"],
        "duration_s": row["duration_s"],
        "take": row["take"],
        "updated_at": row["updated_at"],
        "brk": row.get("brk"),  # null for generations created before script pacing (FR-16)
        "pause_after_ms": row.get("pause_after_ms"),
    }
    if position is not None:
        out["position"] = position
    return out


def is_script_paced(row: dict[str, Any]) -> bool:
    return settings_of(row).get("pacing") == "script"


def settings_of(row: dict[str, Any]) -> dict[str, Any]:
    try:
        value = json.loads(row.get("settings_json") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def generation_out(
    row: dict[str, Any],
    segments: list[dict[str, Any]] | None,
    names: dict[str, tuple[str, bool]] | None = None,
) -> dict[str, Any]:
    name, deleted = (names or {}).get(row["voice_id"], (None, False))
    out: dict[str, Any] = {
        "id": row["id"],
        "title": row["title"],
        "voice_id": row["voice_id"],
        "voice_name": name,
        "voice_deleted": deleted,
        "text": row["text"],
        "settings": settings_of(row),
        "status": row["status"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if segments is not None:
        out["segments"] = [segment_out(s, i) for i, s in enumerate(segments, start=1)]
        out["segment_count"] = len(segments)
        out["total_duration_s"] = round(sum(s["duration_s"] or 0 for s in segments), 3)
    else:
        out["segment_count"] = row.get("segment_count", 0)
        out["total_duration_s"] = round(row.get("duration_s") or 0, 3)
    return out


# -- create ----------------------------------------------------------------------------------------------


def default_title(text: str) -> str:
    words = text.split()
    title = " ".join(words[:TITLE_WORDS])
    if len(words) > TITLE_WORDS:
        title += "…"
    return title[:TITLE_MAX]


def clean_settings(settings: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in (settings or {}).items():
        if key == "speed" and value is not None:
            if not 0.7 <= float(value) <= 1.3:
                raise AppError("validation_error", "Speed must be between 0.7 and 1.3.", 422, {"field": "speed"})
            out["speed"] = float(value)
        elif key == "pause_ms" and value is not None:
            if not 0 <= int(value) <= 2000:
                raise AppError(
                    "validation_error", "The pause must be between 0 and 2000 ms.", 422, {"field": "pause_ms"}
                )
            out["pause_ms"] = int(value)
    return out


def create(
    b: Backends,
    *,
    text: str,
    voice_id: str,
    title: str | None = None,
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Split the script into pieces (FR-14) with their boundary and pause (FR-15, FR-16), then insert the
    generation, its segments, one job per segment (in order) and the
    opening events in one transaction."""
    limit = b.settings.max_script_chars
    if len(text) > limit:
        raise AppError(
            "script_too_long",
            f"The script can be at most {limit:,} characters.",
            422,
            {"max_chars": limit, "chars": len(text)},
        )
    pieces = split_script(text, b.settings.segment_max_chars)
    if not pieces:
        raise AppError("empty_script", "Write something to narrate first.", 422, {"field": "text"})
    voice = resolve_voice(b, voice_id)
    clean_title = (title or "").strip()[:TITLE_MAX] or default_title(text)
    opts = {**clean_settings(settings), "pacing": "script"}
    segments = [(p.text, p.brk, pause_for(p.brk, b.settings, opts.get("pause_ms"))) for p in pieces]
    with b.store.transaction():
        gen, segs = b.store.insert_generation(
            text=text, voice_id=voice.id, segments=segments, title=clean_title, settings=opts
        )
        for seg in segs:
            b.queue.enqueue(
                "generate_segment",
                {"generation_id": gen["id"], "segment_id": seg["id"], "rev": seg["rev"]},
                priority=PRIORITY_BULK,
                engine=voice.engine,
                generation_id=gen["id"],
                segment_id=seg["id"],
            )
    return generation_out(gen, segs, {voice.id: (voice.name, False)})


# -- read ------------------------------------------------------------------------------------------------


def get_row(b: Backends, generation_id: str) -> dict[str, Any]:
    row = b.store.get_generation(generation_id)
    if row is None:
        raise not_found()
    return row


def get(b: Backends, generation_id: str) -> dict[str, Any]:
    row = get_row(b, generation_id)
    return generation_out(row, b.store.list_segments(generation_id), voice_names(b))


def list_page(b: Backends, *, page: int = 1, q: str | None = None) -> dict[str, Any]:
    result = b.store.list_generations(q=q, page=page)
    names = voice_names(b)
    return {**result, "items": [generation_out(r, None, names) for r in result["items"]]}


# -- cancel / delete -------------------------------------------------------------------------------------


def cancel(b: Backends, generation_id: str) -> dict[str, Any]:
    """Drop the queued jobs and mark the generation cancelled; the running segment finishes or is discarded."""
    with b.store.transaction():
        row = get_row(b, generation_id)
        if row["status"] not in ACTIVE and row["status"] != "cancelled":
            raise AppError("not_cancellable", "This generation has already finished.", 409, {"status": row["status"]})
        b.queue.cancel_for_generation(generation_id)
        for seg in b.store.list_segments(generation_id):
            # a segment left `generating` with no job behind it (its worker died) is just waiting again
            if seg["status"] == "generating" and not b.queue.has_active_for_segment(seg["id"]):
                b.store.update_segment(seg["id"], expect_rev=seg["rev"], status="queued")
        if row["status"] != "cancelled":
            b.store.update_generation(generation_id, status="cancelled")
    return get(b, generation_id)


def delete(b: Backends, generation_id: str) -> None:
    """Delete the rows (segments, exports and events go with it), drop queued jobs, then the audio files."""
    with b.store.transaction():
        get_row(b, generation_id)
        b.queue.cancel_for_generation(generation_id)
        keys = b.store.delete_generation(generation_id)
    for key in keys:
        b.blobs.delete(key)
    b.blobs.delete_prefix(f"segments/{generation_id}")
    b.blobs.delete_prefix(f"exports/{generation_id}")
