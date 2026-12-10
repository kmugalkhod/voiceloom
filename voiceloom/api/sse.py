"""SSE progress stream: GET /api/generations/{id}/events (FR-6, ADR-0005).

Each connection gets a snapshot first (one `generation` event whose `total` is the number of `segment` events
that follow, then one `segment` event per segment, all tagged with the snapshot's max seq), then live events
with a greater seq. Live events come from one shared EventPoller per app, which reads the events table and fans
new rows out to the subscribers of each generation. A keep-alive comment goes out every
VOICELOOM_SSE_KEEPALIVE_S. The stream closes once the generation is terminal and nothing is pending; the client
reconnects (with Last-Event-ID) when it needs more.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Request
from sse_starlette import EventSourceResponse

from voiceloom import events
from voiceloom.api import get_settings, get_store
from voiceloom.config import Settings
from voiceloom.errors import AppError
from voiceloom.ids import is_valid_id
from voiceloom.store import MetadataStore

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["events"])

TERMINAL = frozenset({"done", "partial", "failed", "cancelled"})


class Subscription:
    """One client's queue of live events for one generation."""

    def __init__(self, generation_id: str) -> None:
        self.generation_id = generation_id
        self.queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()


class EventPoller:
    """One asyncio task per app that polls the events table and fans events out to subscribers.

    It runs only while someone is subscribed, so there is never more than one poll loop however many clients
    are connected.
    """

    def __init__(self, store: MetadataStore, poll_s: float) -> None:
        self.store = store
        self.poll_s = poll_s
        self._subs: dict[str, set[Subscription]] = {}
        self._task: asyncio.Task[None] | None = None
        self._cursor = 0
        self.loops_started = 0

    @property
    def subscriber_count(self) -> int:
        return sum(len(s) for s in self._subs.values())

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    async def subscribe(self, generation_id: str) -> Subscription:
        sub = Subscription(generation_id)
        start = None if self.running else await asyncio.to_thread(self.store.last_event_seq)
        self._subs.setdefault(generation_id, set()).add(sub)
        if not self.running:
            # Only the subscriber that starts the loop sets the cursor; each subscriber catches up from the
            # table itself, so starting at the current max loses nothing.
            if start is not None:
                self._cursor = start  # else keep the last run's cursor: older events are deduped by seq
            self.loops_started += 1
            self._task = asyncio.create_task(self._run(), name="voiceloom-event-poller")
        return sub

    async def unsubscribe(self, sub: Subscription) -> None:
        subs = self._subs.get(sub.generation_id)
        if subs is not None:
            subs.discard(sub)
            if not subs:
                del self._subs[sub.generation_id]
        if not self._subs and self._task is not None:
            task, self._task = self._task, None
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    async def poll_once(self) -> None:
        rows = await asyncio.to_thread(self.store.all_events_after, self._cursor)
        for ev in rows:
            self._cursor = max(self._cursor, ev["seq"])
            for sub in self._subs.get(ev["generation_id"], ()):
                sub.queue.put_nowait(ev)

    async def _run(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:  # a locked or briefly unavailable database: try again next tick
                log.exception("event poller: poll failed")
            await asyncio.sleep(self.poll_s)


def get_poller(request: Request) -> EventPoller:
    app = request.app
    poller = getattr(app.state, "event_poller", None)
    if poller is None:
        settings: Settings = app.state.settings
        poller = EventPoller(app.state.store, settings.sse_poll_ms / 1000)
        app.state.event_poller = poller
    return poller


def read_snapshot(store: MetadataStore, generation_id: str) -> tuple[int, dict[str, Any] | None, list[dict]]:
    """Max seq, the generation and its segments, read in one read transaction (a consistent view)."""
    conn = store.conn  # type: ignore[attr-defined]
    conn.execute("BEGIN")
    try:
        seq = store.last_event_seq(generation_id)
        gen = store.get_generation(generation_id)
        segs = store.list_segments(generation_id) if gen else []
    finally:
        conn.execute("COMMIT")
    return seq, gen, segs


def _message(type_: str, seq: int, payload: dict[str, Any]) -> dict[str, str]:
    return {"event": type_, "id": str(seq), "data": json.dumps(payload, separators=(",", ":"))}


def _parse_last_event_id(value: str | None) -> int:
    try:
        return max(0, int(value)) if value else 0
    except ValueError:
        return 0


async def event_stream(
    store: MetadataStore,
    poller: EventPoller,
    generation_id: str,
    last_event_id: int = 0,
    snapshot: tuple[int, dict[str, Any] | None, list[dict]] | None = None,
) -> AsyncIterator[dict[str, str]]:
    """Snapshot, then live events with seq > max(Last-Event-ID, snapshot seq), until terminal and drained."""
    seq, gen, segs = snapshot or await asyncio.to_thread(read_snapshot, store, generation_id)
    if gen is None:
        return
    sub = await poller.subscribe(generation_id)
    try:
        counts: dict[str, int] = {}
        for s in segs:
            counts[s["status"]] = counts.get(s["status"], 0) + 1
        counts["total"] = len(segs)
        yield _message("generation", seq, events.generation_payload(gen["status"], counts))
        for s in segs:
            yield _message("segment", seq, {**events.segment_payload(s), "text": s["text"]})

        sent = max(seq, last_event_id)
        status = gen["status"]
        # A cancel leaves the running segment generating until the worker finishes or discards it: keep the
        # stream open for that last segment event, so the client doesn't stop on a stale `generating` row.
        generating = {s["id"] for s in segs if s["status"] == "generating"}
        # Catch up from the table: events after the snapshot that the poller may already have passed.
        pending = await asyncio.to_thread(store.events_after, generation_id, sent)
        while True:
            for ev in pending:
                if ev["seq"] <= sent:
                    continue
                sent = ev["seq"]
                if ev["type"] == "generation":
                    status = ev["payload"]["status"]
                elif ev["type"] == "segment":
                    if ev["payload"].get("status") == "generating":
                        generating.add(ev["payload"]["segment_id"])
                    else:
                        generating.discard(ev["payload"].get("segment_id"))
                yield _message(ev["type"], ev["seq"], ev["payload"])
            settled = status != "cancelled" or not generating
            if status in TERMINAL and settled and sub.queue.empty():
                return
            pending = [await sub.queue.get()]
            while not sub.queue.empty():
                pending.append(sub.queue.get_nowait())
    finally:
        await poller.unsubscribe(sub)


@router.get("/generations/{generation_id}/events")
async def generation_events(
    generation_id: str,
    request: Request,
    settings: Settings = Depends(get_settings),
    store: MetadataStore = Depends(get_store),
) -> EventSourceResponse:
    if not is_valid_id(generation_id):
        raise AppError("not_found", "Generation not found.", 404)
    snapshot = await asyncio.to_thread(read_snapshot, store, generation_id)
    if snapshot[1] is None:
        raise AppError("not_found", "Generation not found.", 404)
    last = _parse_last_event_id(request.headers.get("last-event-id"))
    stream = event_stream(store, get_poller(request), generation_id, last, snapshot)
    return EventSourceResponse(
        stream,
        ping=settings.sse_keepalive_s,
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
