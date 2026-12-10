"""Voices use cases (FR-1 to FR-5): list, preview, clone, rename, delete; the clone reference (re-prepare, re-pick,
read the reference and its audio).

Voice ids: a ULID is a cloned voice (a `voices` row). Anything else is a stock voice id of the stock engine,
and `engine:voice` is accepted too. Stock voices come from the engine manifest, so listing them never loads a
model (AC-11).
"""

from __future__ import annotations

import json
import logging
import secrets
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


def reference_audio_key(voice_id: str) -> str:
    return f"voices/{voice_id}/ref.wav"


def reference_meta_key(voice_id: str) -> str:
    return f"voices/{voice_id}/ref.json"


def transcript_key(voice_id: str) -> str:
    return f"voices/{voice_id}/transcript.json"


def new_seed() -> int:
    """A clone's sampling seed, 0 <= seed < 2**31 (FR-11)."""
    return secrets.randbelow(2**31)


def _read_json(blobs: BlobStore, key: str) -> dict[str, Any] | None:
    """A JSON blob, or None when it is missing or unreadable."""
    try:
        if not blobs.exists(key):
            return None
        data = json.loads(blobs.get(key))
    except Exception:
        log.warning("could not read %s", key)
        return None
    return data if isinstance(data, dict) else None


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
            "ref_text": None,
            "reference_outdated": False,
            "error": None,
            "licence": v.licence,
            "created_at": None,
            "deleted_at": None,
        }
        for v in voices
    ]


def voice_out(row: dict[str, Any], blobs: BlobStore | None = None) -> dict[str, Any]:
    """The public shape of a cloned voice row (no blob keys). `reference_outdated` is true when the voice's
    ref.json exists but has no `method` (prepared before whole-sentence references)."""
    meta = _read_json(blobs, reference_meta_key(row["id"])) if blobs is not None else None
    return {
        "id": row["id"],
        "name": row["name"],
        "kind": row["kind"],
        "engine": row["engine"],
        "engine_voice_id": row.get("engine_voice_id"),
        "language": row.get("language"),
        "status": row["status"],
        "transcript": row.get("transcript"),
        "ref_text": row.get("ref_text"),
        "reference_outdated": meta is not None and not meta.get("method"),
        "error": row.get("error"),
        "licence": None,
        "created_at": row.get("created_at"),
        "deleted_at": row.get("deleted_at"),
    }


def list_voices(b: Backends) -> list[dict[str, Any]]:
    """Stock voices of the stock engine, then every saved cloned voice (newest first)."""
    cloned = [voice_out(r, b.blobs) for r in b.store.list_voices() if r["kind"] == "cloned"]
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
                seed=new_seed(),
            )
            b.queue.enqueue("prepare_voice", {"voice_id": voice_id}, priority=PRIORITY_VOICE, engine=engine)
    except BaseException:
        b.blobs.delete(key)
        raise
    return voice_out(row, b.blobs)


# -- rename / delete -------------------------------------------------------------------------------------


def rename(b: Backends, voice_id: str, name: str | None) -> dict[str, Any]:
    get_cloned(b, voice_id)
    row = b.store.update_voice(voice_id, name=clean_name(name))
    assert row is not None
    return voice_out(row, b.blobs)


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


# -- reference (FR-5 to FR-7) ----------------------------------------------------------------------------


def _cloned_by_any_id(b: Backends, voice_id: str) -> dict[str, Any]:
    """A cloned voice row; 404 for a stock id, a non-ULID, a deleted or an unknown voice."""
    if not is_valid_id(voice_id):
        raise _not_found()
    return get_cloned(b, voice_id)


def _require_ready(row: dict[str, Any]) -> None:
    if row["status"] != "ready":
        raise AppError("voice_not_ready", "The voice is not ready yet.", 409, {"status": row["status"]})


def _require_idle(row: dict[str, Any]) -> None:
    if row["status"] == "preparing":
        raise AppError("voice_busy", "The voice is being prepared. Try again when it is ready.", 409)


def _enqueue_prepare(b: Backends, row: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Set the voice `preparing` and enqueue prepare_voice in one transaction (re-checking it is idle)."""
    with b.store.transaction():
        current = _cloned_by_any_id(b, row["id"])
        _require_idle(current)
        if "start_sentence" in payload:
            # A re-pick whose index the job finds out of range (no transcript.json to check it here) leaves a
            # ready voice ready with its old reference instead of failing it (the job reads previous_status).
            payload = {**payload, "previous_status": current["status"]}
        updated = b.store.update_voice(row["id"], status="preparing", error=None)
        b.queue.enqueue("prepare_voice", payload, priority=PRIORITY_VOICE, engine=current["engine"])
    assert updated is not None
    return voice_out(updated, b.blobs)


def prepare_again(b: Backends, voice_id: str) -> dict[str, Any]:
    """FR-5: transcribe the stored sample again and pick the window automatically."""
    row = _cloned_by_any_id(b, voice_id)
    _require_idle(row)
    if not row["sample_blob"] or not b.blobs.exists(row["sample_blob"]):
        raise AppError("no_sample", "This voice has no stored sample to prepare again.", 409)
    b.blobs.delete(transcript_key(voice_id))  # stale: the job must transcribe again
    return _enqueue_prepare(b, row, {"voice_id": voice_id})


def _sentences(b: Backends, voice_id: str) -> list[dict[str, Any]] | None:
    data = _read_json(b.blobs, transcript_key(voice_id))
    if data is None or not isinstance(data.get("sentences"), list):
        return None
    return [
        {"index": s.get("index"), "start_s": s.get("start_s"), "end_s": s.get("end_s"), "text": s.get("text")}
        for s in data["sentences"]
        if isinstance(s, dict)
    ]


def set_reference_start(b: Backends, voice_id: str, start_sentence: int) -> dict[str, Any]:
    """FR-6: re-pick the window starting at a sentence of transcript.json (the job transcribes first if the
    file is missing, and then checks the index itself)."""
    row = _cloned_by_any_id(b, voice_id)
    _require_idle(row)
    if not row["sample_blob"] or not b.blobs.exists(row["sample_blob"]):
        raise AppError("no_sample", "This voice has no stored sample to prepare again.", 409)
    sentences = _sentences(b, voice_id)
    count = len(sentences) if sentences is not None else None
    if start_sentence < 0 or (count is not None and start_sentence >= count):
        raise AppError(
            "validation_error",
            "That sentence is not in the sample.",
            422,
            {"field": "start_sentence", "sentences": count},
        )
    return _enqueue_prepare(b, row, {"voice_id": voice_id, "start_sentence": start_sentence})


def get_reference(b: Backends, voice_id: str) -> dict[str, Any]:
    """FR-7: the reference window and the sample's sentences. Only the listed fields: never a path."""
    row = _cloned_by_any_id(b, voice_id)
    _require_ready(row)
    meta = _read_json(b.blobs, reference_meta_key(voice_id)) or {}
    return {
        "ref_text": meta.get("ref_text", row.get("ref_text")),
        "start_s": meta.get("start_s"),
        "end_s": meta.get("end_s"),
        "method": meta.get("method"),
        "start_sentence": meta.get("start_sentence"),
        "end_sentence": meta.get("end_sentence"),
        "sentences": _sentences(b, voice_id),
    }


def reference_audio(b: Backends, voice_id: str) -> str:
    """The ref.wav blob key of a ready cloned voice (404 / 409 as for get_reference)."""
    row = _cloned_by_any_id(b, voice_id)
    _require_ready(row)
    key = reference_audio_key(voice_id)
    if not b.blobs.exists(key):
        raise AppError("not_found", "The voice has no reference clip.", 404)
    return key
