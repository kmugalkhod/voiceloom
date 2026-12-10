"""Voices routes (FR-1 to FR-7): list, preview, clone, rename, delete, re-prepare and the clone reference."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from voiceloom.api import get_blobs, get_queue, get_settings, get_store
from voiceloom.config import Settings
from voiceloom.errors import AppError
from voiceloom.ids import IdPath
from voiceloom.queue import JobQueue
from voiceloom.services import voices as svc
from voiceloom.store import BlobStore, MetadataStore

router = APIRouter(prefix="/api", tags=["voices"])

# Room for the multipart boundaries and the small text fields on top of the file cap.
FORM_OVERHEAD = 64 * 1024
TRUE_VALUES = frozenset({"true", "1", "on", "yes"})


def backends(
    settings: Settings = Depends(get_settings),
    store: MetadataStore = Depends(get_store),
    blobs: BlobStore = Depends(get_blobs),
    queue: JobQueue = Depends(get_queue),
) -> svc.Backends:
    return svc.Backends(settings, store, blobs, queue)


class RenameBody(BaseModel):
    name: str


class ReferenceBody(BaseModel):
    start_sentence: int = Field(strict=True, ge=0)


def _too_large(cap_mb: int) -> AppError:
    return AppError("payload_too_large", f"The file is larger than {cap_mb} MB.", 413, {"max_mb": cap_mb})


async def _capped_form(request: Request, cap_mb: int) -> Any:
    """Parse the multipart body, refusing it (413) as soon as more than the cap has been streamed in."""
    limit = cap_mb * 1024 * 1024 + FORM_OVERHEAD
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise _too_large(cap_mb)
    received = 0
    upstream = request.receive

    async def receive() -> Any:
        nonlocal received
        message = await upstream()
        if message["type"] == "http.request":
            received += len(message.get("body", b""))
            if received > limit:
                raise _too_large(cap_mb)
        return message

    return await Request(request.scope, receive).form(max_files=1, max_fields=8)


def _text(form: Any, field: str) -> str | None:
    value = form.get(field)
    return value if isinstance(value, str) else None


@router.get("/voices")
def list_voices(b: svc.Backends = Depends(backends)) -> list[dict[str, Any]]:
    return svc.list_voices(b)


@router.post("/voices", status_code=202)
async def clone_voice(request: Request, b: svc.Backends = Depends(backends)) -> JSONResponse:
    form = await _capped_form(request, b.settings.max_upload_mb)
    try:
        consent = (_text(form, "consent") or "").strip().lower() in TRUE_VALUES
        upload = form.get("file")
        if consent and not isinstance(upload, UploadFile):
            raise AppError("validation_error", "Attach an audio sample.", 422, {"field": "file"})
        tmp_dir = Path(tempfile.mkdtemp(prefix="voiceloom-upload-"))
        try:
            sample = tmp_dir / "sample"
            if isinstance(upload, UploadFile):
                with open(sample, "wb") as out:
                    await run_in_threadpool(shutil.copyfileobj, upload.file, out)
            voice = await run_in_threadpool(
                lambda: svc.clone(
                    b,
                    sample_path=sample,
                    name=_text(form, "name"),
                    consent=consent,
                    transcript=_text(form, "transcript"),
                )
            )
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
    finally:
        await form.close()
    return JSONResponse(voice, status_code=202)


def _blob_response(b: svc.Backends, key: str, headers: dict[str, str] | None = None) -> Response:
    local = getattr(b.blobs, "local_path", None)
    if local is not None:
        path = local(key)
        if os.path.isfile(path):
            return FileResponse(path, media_type="audio/wav", headers=headers)
    return StreamingResponse(b.blobs.open(key), media_type="audio/wav", headers=headers)


@router.get("/voices/{voice_id}/preview", response_model=None)
def voice_preview(voice_id: str, b: svc.Backends = Depends(backends)) -> Response:
    """The cached preview WAV, or 202 while the worker renders it (enqueued once)."""
    if len(voice_id) > 128:
        raise AppError("not_found", "Voice not found.", 404)
    result = svc.preview(b, voice_id)
    if not result.ready:
        return JSONResponse({"status": "pending"}, status_code=202, headers={"Retry-After": "1"})
    return _blob_response(b, result.key)


@router.patch("/voices/{voice_id}")
def rename_voice(voice_id: IdPath, body: RenameBody, b: svc.Backends = Depends(backends)) -> dict[str, Any]:
    return svc.rename(b, voice_id, body.name)


@router.delete("/voices/{voice_id}", status_code=204)
def delete_voice(voice_id: IdPath, b: svc.Backends = Depends(backends)) -> Response:
    svc.delete(b, voice_id)
    return Response(status_code=204)


# -- clone reference (FR-5 to FR-7). Ids are checked as ULIDs in the service: stock or malformed ids get 404. --


@router.post("/voices/{voice_id}/prepare", status_code=202)
def prepare_voice(voice_id: str, b: svc.Backends = Depends(backends)) -> dict[str, Any]:
    return svc.prepare_again(b, voice_id)


@router.get("/voices/{voice_id}/reference")
def get_reference(voice_id: str, b: svc.Backends = Depends(backends)) -> dict[str, Any]:
    return svc.get_reference(b, voice_id)


@router.post("/voices/{voice_id}/reference", status_code=202)
def set_reference(voice_id: str, body: ReferenceBody, b: svc.Backends = Depends(backends)) -> dict[str, Any]:
    return svc.set_reference_start(b, voice_id, body.start_sentence)


@router.get("/voices/{voice_id}/reference/audio", response_model=None)
def reference_audio(voice_id: str, b: svc.Backends = Depends(backends)) -> Response:
    return _blob_response(b, svc.reference_audio(b, voice_id), {"Cache-Control": "no-store"})
