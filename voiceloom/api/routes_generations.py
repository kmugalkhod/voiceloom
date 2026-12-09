"""Generations routes (FR-6 to FR-8, FR-12, FR-15, FR-16): create, get, list/search, cancel, delete."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from voiceloom.api import get_blobs, get_queue, get_settings, get_store
from voiceloom.config import Settings
from voiceloom.ids import IdPath
from voiceloom.queue import JobQueue
from voiceloom.services import generations as svc
from voiceloom.store import BlobStore, MetadataStore

router = APIRouter(prefix="/api", tags=["generations"])


def backends(
    settings: Settings = Depends(get_settings),
    store: MetadataStore = Depends(get_store),
    blobs: BlobStore = Depends(get_blobs),
    queue: JobQueue = Depends(get_queue),
) -> svc.Backends:
    return svc.Backends(settings, store, blobs, queue)


class GenerationSettings(BaseModel):
    model_config = ConfigDict(extra="ignore")

    speed: float | None = Field(default=None, ge=0.7, le=1.3)
    pause_ms: int | None = Field(default=None, ge=0, le=2000)


class CreateGeneration(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    text: str
    voice_id: str = Field(min_length=1, max_length=128)
    settings: GenerationSettings | None = None


@router.post("/generations", status_code=201)
def create_generation(body: CreateGeneration, b: svc.Backends = Depends(backends)) -> dict[str, Any]:
    settings = body.settings.model_dump(exclude_none=True) if body.settings else None
    return svc.create(b, text=body.text, voice_id=body.voice_id, title=body.title, settings=settings)


@router.get("/generations")
def list_generations(
    page: int = Query(default=1, ge=1, le=100_000),
    q: str | None = Query(default=None, max_length=200),
    b: svc.Backends = Depends(backends),
) -> dict[str, Any]:
    return svc.list_page(b, page=page, q=q)


@router.get("/generations/{generation_id}")
def get_generation(generation_id: IdPath, b: svc.Backends = Depends(backends)) -> dict[str, Any]:
    return svc.get(b, generation_id)


@router.post("/generations/{generation_id}/cancel")
def cancel_generation(generation_id: IdPath, b: svc.Backends = Depends(backends)) -> dict[str, Any]:
    return svc.cancel(b, generation_id)


@router.delete("/generations/{generation_id}", status_code=204)
def delete_generation(generation_id: IdPath, b: svc.Backends = Depends(backends)) -> Response:
    svc.delete(b, generation_id)
    return Response(status_code=204)
