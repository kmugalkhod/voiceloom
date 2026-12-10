"""Segment use cases (FR-10, FR-11, AC-6, AC-7): edit, regenerate, insert, delete.

Each runs as one transaction that writes the segment row, its single `generate_segment` job (priority 20),
the events and the export invalidation. Editing or regenerating bumps the segment's `rev`, so a take that
was already being generated for the old text is discarded by the worker.
"""

from __future__ import annotations

from typing import Any

from voiceloom.errors import AppError
from voiceloom.queue import PRIORITY_BULK, PRIORITY_INTERACTIVE
from voiceloom.services.generations import (
    Backends,
    get_row,
    is_script_paced,
    resolve_voice_engine,
    segment_out,
    settings_of,
)
from voiceloom.text.pacing import boundary_of, pause_for

RECOMPUTED_KINDS = ("sentence", "question")  # FR-18: the other kinds survive an edit


def _segment_not_found() -> AppError:
    return AppError("not_found", "Segment not found.", 404)


def _get(b: Backends, generation_id: str, segment_id: str) -> dict[str, Any]:
    seg = b.store.get_segment(segment_id)
    if seg is None or seg["generation_id"] != generation_id:
        raise _segment_not_found()
    return seg


def clean_text(b: Backends, text: str | None) -> str:
    value = " ".join((text or "").split())
    if not value:
        raise AppError("validation_error", "A sentence cannot be empty.", 422, {"field": "text"})
    limit = b.settings.segment_max_chars
    if len(value) > limit:
        raise AppError(
            "segment_too_long",
            f"A sentence can be at most {limit} characters.",
            422,
            {"field": "text", "max_chars": limit, "chars": len(value)},
        )
    return value


def _position(b: Backends, generation_id: str, segment_id: str) -> int:
    ids = [s["id"] for s in b.store.list_segments(generation_id)]
    return ids.index(segment_id) + 1


def _reopen(b: Backends, gen: dict[str, Any], skip: str | None = None) -> None:
    """Editing a cancelled generation resumes it: `cancelled` is sticky until then, and the segments the
    cancel left queued get their jobs back (bulk priority) so the narration can still finish."""
    if gen["status"] != "cancelled":
        return
    b.store.update_generation(gen["id"], status="queued")
    for seg in b.store.list_segments(gen["id"]):
        if seg["id"] == skip:
            continue
        if seg["status"] == "generating" and not b.queue.has_active_for_segment(seg["id"]):
            # stranded by a worker that died mid-job and a cancel that dropped its re-queued job
            seg = b.store.update_segment(seg["id"], expect_rev=seg["rev"], status="queued") or seg
        if seg["status"] == "queued":
            b.queue.enqueue(
                "generate_segment",
                {"generation_id": gen["id"], "segment_id": seg["id"], "rev": seg["rev"]},
                priority=PRIORITY_BULK,
                engine=resolve_voice_engine(b, gen["voice_id"]),
                generation_id=gen["id"],
                segment_id=seg["id"],
            )
    b.store.refresh_generation(gen["id"])


def _invalidate_exports(b: Backends, generation_id: str) -> list[str]:
    return b.store.delete_exports(generation_id)


def _enqueue(b: Backends, gen: dict[str, Any], seg: dict[str, Any]) -> str:
    return b.queue.enqueue(
        "generate_segment",
        {"generation_id": gen["id"], "segment_id": seg["id"], "rev": seg["rev"]},
        priority=PRIORITY_INTERACTIVE,
        engine=resolve_voice_engine(b, gen["voice_id"]),
        generation_id=gen["id"],
        segment_id=seg["id"],
    )


def _drop_blobs(b: Backends, keys: list[str]) -> None:
    for key in keys:
        b.blobs.delete(key)


def _pacing(b: Backends, gen: dict[str, Any], text: str) -> dict[str, Any]:
    """The boundary and pause implied by a group's own text, for a script-paced generation (FR-18)."""
    brk = boundary_of(text)
    return {"brk": brk, "pause_after_ms": pause_for(brk, b.settings, settings_of(gen).get("pause_ms"))}


def _requeue(b: Backends, generation_id: str, segment_id: str, text: str | None) -> dict[str, Any]:
    """Shared by edit and regenerate: drop the queued job, bump rev, queue the segment, enqueue one job."""
    with b.store.transaction():
        gen = get_row(b, generation_id)
        seg = _get(b, generation_id, segment_id)
        _reopen(b, gen, skip=segment_id)
        b.queue.drop_queued_for_segment(segment_id)
        fields: dict[str, Any] = {"status": "queued", "error": None, "rev": seg["rev"] + 1}
        if text is not None:
            fields["text"] = text  # never re-split (FR-18)
            if seg.get("brk") in RECOMPUTED_KINDS:
                fields.update(_pacing(b, gen, text))
        seg = b.store.update_segment(segment_id, **fields)
        assert seg is not None
        _enqueue(b, gen, seg)
        stale = _invalidate_exports(b, generation_id)
    _drop_blobs(b, stale)
    return segment_out(seg, _position(b, generation_id, segment_id))


def edit(b: Backends, generation_id: str, segment_id: str, text: str | None) -> dict[str, Any]:
    """New text for one segment: only that segment is regenerated (AC-6)."""
    return _requeue(b, generation_id, segment_id, clean_text(b, text))


def regenerate(b: Backends, generation_id: str, segment_id: str) -> dict[str, Any]:
    """A new take of the same text."""
    return _requeue(b, generation_id, segment_id, None)


def insert(b: Backends, generation_id: str, text: str | None, after_id: str | None = None) -> dict[str, Any]:
    """A new segment ordered right after `after_id` (or first); only it is generated (AC-7)."""
    value = clean_text(b, text)
    with b.store.transaction():
        gen = get_row(b, generation_id)
        if after_id is not None:
            _get(b, generation_id, after_id)
        _reopen(b, gen)
        pacing = _pacing(b, gen, value) if is_script_paced(gen) else {}
        # the row before keeps its boundary and pause (FR-18)
        seg = b.store.insert_segment(generation_id, value, after_id=after_id, **pacing)
        _enqueue(b, gen, seg)
        stale = _invalidate_exports(b, generation_id)
    _drop_blobs(b, stale)
    return segment_out(seg, _position(b, generation_id, seg["id"]))


def delete(b: Backends, generation_id: str, segment_id: str) -> None:
    """Remove a segment, its queued job and its audio; the remaining positions close up. The pause after
    the row before it is unchanged (FR-18)."""
    with b.store.transaction():
        get_row(b, generation_id)
        seg = _get(b, generation_id, segment_id)
        b.queue.drop_queued_for_segment(segment_id)
        b.store.delete_segment(segment_id)
        stale = _invalidate_exports(b, generation_id)
    if seg["audio_blob"]:
        stale.append(seg["audio_blob"])
    _drop_blobs(b, stale)
