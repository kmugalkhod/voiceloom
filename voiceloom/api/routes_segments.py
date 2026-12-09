"""Segments routes (FR-10, FR-11): edit, regenerate, insert, delete."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, Field

from voiceloom.api.routes_generations import backends
from voiceloom.ids import ULID_PATTERN, IdPath
from voiceloom.services import generations
from voiceloom.services import segments as svc

router = APIRouter(prefix="/api", tags=["segments"])


class EditSegment(BaseModel):
    text: str = Field(max_length=5000)


class InsertSegment(BaseModel):
    text: str = Field(max_length=5000)
    after_id: str | None = Field(default=None, pattern=ULID_PATTERN)


@router.patch("/generations/{generation_id}/segments/{segment_id}")
def edit_segment(
    generation_id: IdPath,
    segment_id: IdPath,
    body: EditSegment,
    b: generations.Backends = Depends(backends),
) -> dict[str, Any]:
    return svc.edit(b, generation_id, segment_id, body.text)


@router.post("/generations/{generation_id}/segments/{segment_id}/regenerate")
def regenerate_segment(
    generation_id: IdPath, segment_id: IdPath, b: generations.Backends = Depends(backends)
) -> dict[str, Any]:
    return svc.regenerate(b, generation_id, segment_id)


@router.post("/generations/{generation_id}/segments", status_code=201)
def insert_segment(
    generation_id: IdPath, body: InsertSegment, b: generations.Backends = Depends(backends)
) -> dict[str, Any]:
    return svc.insert(b, generation_id, body.text, body.after_id)


@router.delete("/generations/{generation_id}/segments/{segment_id}", status_code=204)
def delete_segment(generation_id: IdPath, segment_id: IdPath, b: generations.Backends = Depends(backends)) -> Response:
    svc.delete(b, generation_id, segment_id)
    return Response(status_code=204)
