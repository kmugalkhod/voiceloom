"""Exports (FR-14) and segment audio routes.

GET (or POST) /api/generations/{id}/export/{wav|mp3|json|srt} builds or reuses the exports and streams one
as a download; 409 `export_not_ready` lists the segments that are not done. GET /api/segments/{sid}/audio
streams a segment's current take.
"""

from __future__ import annotations

import os
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response, StreamingResponse

from voiceloom.api.routes_generations import backends
from voiceloom.ids import IdPath
from voiceloom.services import exports as svc
from voiceloom.services.generations import Backends

router = APIRouter(prefix="/api", tags=["exports"])

ExportFormat = Literal["wav", "mp3", "json", "srt"]


def _send(b: Backends, f: svc.BlobFile, *, download: bool) -> Response:
    headers = {"Cache-Control": "no-cache"}
    if download and f.filename:
        headers["Content-Disposition"] = f"attachment; filename=\"{f.filename}\"; filename*=UTF-8''{quote(f.filename)}"
    local = getattr(b.blobs, "local_path", None)
    if local is not None:
        path = local(f.key)
        if os.path.isfile(path):
            return FileResponse(path, media_type=f.media_type, headers=headers)
    return StreamingResponse(b.blobs.open(f.key), media_type=f.media_type, headers=headers)


@router.get("/generations/{generation_id}/export/{fmt}", response_model=None)
def export_generation(generation_id: IdPath, fmt: ExportFormat, b: Backends = Depends(backends)) -> Response:
    return _send(b, svc.export(b, generation_id, fmt), download=True)


router.add_api_route(
    "/generations/{generation_id}/export/{fmt}",
    export_generation,
    methods=["POST"],
    response_model=None,
    name="export_generation_post",
    operation_id="export_generation_post",
)


@router.get("/segments/{segment_id}/audio", response_model=None)
def segment_audio(segment_id: IdPath, b: Backends = Depends(backends)) -> Response:
    return _send(b, svc.segment_audio(b, segment_id), download=False)
