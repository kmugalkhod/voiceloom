"""Voices use cases (FR-1 to FR-5): list, preview, clone, rename, delete.

Voice ids: a ULID is a cloned voice (a `voices` row). Anything else is a stock voice id of the stock engine,
and `engine:voice` is accepted too. Stock voices come from the engine manifest, so listing them never loads a
model (AC-11).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from voiceloom.audio.io import wav_bytes
from voiceloom.audio.sample import prepare_sample
from voiceloom.config import Settings
from voiceloom.engines.registry import UnknownEngineError, stock_voices
from voiceloom.errors import AppError
from voiceloom.events import now_iso
from voiceloom.ids import is_valid_id, new_id
from voiceloom.queue import PRIORITY_VOICE, JobQueue
from voiceloom.store import BlobStore, MetadataStore

log = logging.getLogger("voiceloom.api")

NAME_MAX = 80
TRANSCRIPT_MAX = 2000
DEFAULT_LANGUAGE = "en"


@dataclass(frozen=True)
class Backends:
    settings: Settings
    store: MetadataStore
    blobs: BlobStore
    queue: JobQueue


def _not_found() -> AppError:
    return AppError("not_found", "Voice not found.", 404)


def sample_key(voice_id: str) -> str:
    return f"voices/{voice_id}/sample.wav"


def preview_key(engine: str, voice_id: str) -> str:
    """Same key the worker's preview_voice handler writes (ARCHITECTURE "Blob folder")."""
    return f"previews/{engine}/{voice_id.replace(':', '_')}.wav"


# -- list ------------------------------------------------------------------------------------------------


def _stock(settings: Settings) -> list[dict[str, Any]]:
    langs = [lang.strip() for lang in settings.kokoro_langs.split(",") if lang.strip()]
    try:
        voices = stock_voices(settings.stock_engine, langs or None)
    except UnknownEngineError:
        return []
    return [
        {
            "id": v.id,
            "name": v.name,
            "kind": "stock",
            "engine": v.engine,
            "engine_voice_id": v.id,
            "language": v.language,
            "status": "ready",
            "transcript": None,
            "error": None,
            "licence": v.licence,
            "created_at": None,
            "deleted_at": None,
        }
        for v in voices
    ]


def voice_out(row: dict[str, Any]) -> dict[str, Any]:
    """The public shape of a cloned voice row (no blob keys)."""
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "engine": row["engine"],
        "engine_voice_id": row.get("engine_voice_id"),
        "language": row.get("language"),
        "status": row["status"],
        "transcript": row.get("transcript"),
        "error": row.get("error"),
        "licence": None,
        "created_at": row.get("created_at"),
        "deleted_at": row.get("deleted_at"),
    }


def list_voices(b: Backends) -> list[dict[str, Any]]:
    """Stock voices of the stock engine, then every saved cloned voice (newest first)."""
    cloned = [voice_out(r) for r in b.store.list_voices() if r["kind"] == "cloned"]
    return _stock(b.settings) + cloned


def get_cloned(b: Backends, voice_id: str) -> dict[str, Any]:
    row = b.store.get_voice(voice_id)
    if row is None or row["deleted_at"] or row["kind"] != "cloned":
        raise _not_found()
    return row


# -- preview ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Preview:
    """Either the cached WAV key (`ready`) or the pending preview job (`pending`)."""

    key: str
    ready: bool


def _resolve_preview(b: Backends, voice_id: str) -> tuple[str, str]:
    """(engine, voice id as the worker expects it) for a previewable voice, or raise 404 / 409."""
    if is_valid_id(voice_id):
        row = get_cloned(b, voice_id)
        if row["status"] != "ready":
            raise AppError("voice_not_ready", "The voice is not ready yet.", 409, {"status": row["status"]})
        return row["engine"], voice_id
    engine, sep, stock_id = voice_id.partition(":")
    if not sep:
        engine, stock_id = b.settings.stock_engine, voice_id
    try:
        known = {v.id for v in stock_voices(engine)}
    except UnknownEngineError:
        known = set()
    if stock_id not in known:
        raise _not_found()
    return engine, voice_id


PREVIEW_RETRY_AFTER_S = 300  # a failed preview is reported, not retried, for this long
PREVIEW_FAILED_MESSAGE = "The preview could not be made. Try again in a few minutes."


def _latest_preview_job(b: Backends, key: str) -> dict[str, Any] | None:
    row = b.store.fetch_one(
        "SELECT status, error, finished_at FROM jobs WHERE kind = 'preview_voice' "
        "AND json_extract(payload_json, '$.blob') = ? ORDER BY created_at DESC, id DESC LIMIT 1",
        (key,),
    )
    return dict(row) if row is not None else None


def _recent(iso: str | None, seconds: float) -> bool:
    if not iso:
        return True
    return (datetime.now(UTC) - datetime.fromisoformat(iso)).total_seconds() < seconds


def preview(b: Backends, voice_id: str) -> Preview:
    """The cached preview, or enqueue `preview_voice` once (FR-2) and report it pending. If the last preview
    job for this voice failed, report it as 409 preview_failed (a fixed message; the job error is logged)
    instead of enqueueing another one on every poll; a request after PREVIEW_RETRY_AFTER_S tries again."""
    engine, worker_voice_id = _resolve_preview(b, voice_id)
    key = preview_key(engine, voice_id)
    if b.blobs.exists(key):
        return Preview(key, True)
    with b.store.transaction():
        last = _latest_preview_job(b, key)
        if last is not None and last["status"] == "failed" and _recent(last["finished_at"], PREVIEW_RETRY_AFTER_S):
            # the job error can carry local paths or engine internals: log it, send a fixed message
            log.warning("preview for %s failed: %s", voice_id, last["error"])
            raise AppError("preview_failed", PREVIEW_FAILED_MESSAGE, 409, {"retry_after_s": PREVIEW_RETRY_AFTER_S})
        if last is None or last["status"] not in ("queued", "running"):
            b.queue.enqueue(
                "preview_voice",
                {"voice_id": worker_voice_id, "engine": engine, "blob": key},
                priority=PRIORITY_VOICE,
                engine=engine,
            )
    return Preview(key, False)


# -- clone -----------------------------------------------------------------------------------------------


def clean_name(name: str | None) -> str:
    value = (name or "").strip()
    if not value:
        raise AppError("validation_error", "Give the voice a name.", 422, {"field": "name"})
    if len(value) > NAME_MAX:
        raise AppError("validation_error", f"The name can be at most {NAME_MAX} characters.", 422, {"field": "name"})
    return value


def clone(
    b: Backends,
    *,
    sample_path: Path,
    name: str | None,
    consent: bool,
    transcript: str | None = None,
    language: str = DEFAULT_LANGUAGE,
) -> dict[str, Any]:
    """Validate and normalise the sample, store it, insert the voice `preparing` and enqueue `prepare_voice`.

    The row and the job are written in one transaction; the sample blob is removed again if that fails.
    """
    if not consent:
        raise AppError(
            "consent_required",
            "Tick the box to confirm this is your voice or you have permission to use it.",
            422,
            {"field": "consent"},
        )
    clean = clean_name(name)
    text = (transcript or "").strip() or None
    if text and len(text) > TRANSCRIPT_MAX:
        raise AppError(
            "validation_error",
            f"The transcript can be at most {TRANSCRIPT_MAX} characters.",
            422,
            {"field": "transcript"},
        )
    prepared = prepare_sample(sample_path, b.settings)

    voice_id = new_id()
    key = sample_key(voice_id)
    engine = b.settings.clone_engine
    b.blobs.put(key, wav_bytes(prepared.audio, prepared.sample_rate))
    try:
        with b.store.transaction():
            row = b.store.insert_voice(
                id=voice_id,
                name=clean,
                kind="cloned",
                engine=engine,
                language=language,
                status="preparing",
                sample_blob=key,
                transcript=text,
            )
            b.queue.enqueue("prepare_voice", {"voice_id": voice_id}, priority=PRIORITY_VOICE, engine=engine)
    except BaseException:
        b.blobs.delete(key)
        raise
    return voice_out(row)


# -- rename / delete -------------------------------------------------------------------------------------


def rename(b: Backends, voice_id: str, name: str | None) -> dict[str, Any]:
    get_cloned(b, voice_id)
    row = b.store.update_voice(voice_id, name=clean_name(name))
    assert row is not None
    return voice_out(row)


def delete(b: Backends, voice_id: str) -> None:
    """Soft-delete the row (generations keep showing it as deleted) and remove the sample and derived blobs."""
    row = get_cloned(b, voice_id)
    with b.store.transaction():
        b.store.soft_delete_voice(voice_id)
        b.store.execute(
            "UPDATE jobs SET status = 'cancelled', finished_at = ? WHERE status = 'queued' "
            "AND kind IN ('prepare_voice', 'preview_voice') AND json_extract(payload_json, '$.voice_id') = ?",
            (now_iso(), voice_id),
        )
    b.blobs.delete_prefix(f"voices/{voice_id}")
    b.blobs.delete(preview_key(row["engine"], voice_id))
