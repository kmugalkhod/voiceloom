"""SSE progress stream (T-15, FR-6, ADR-0005, AC-4)."""

from __future__ import annotations

import asyncio
import json

from voiceloom.api.sse import EventPoller, event_stream, read_snapshot
from voiceloom.ids import new_id


def _gen(store, n=5):
    gen, segs = store.insert_generation(text="x", voice_id="fake_a", segments=[f"Sentence {i}." for i in range(n)])
    return gen, segs


def _done(store, seg_id):
    return store.update_segment(seg_id, status="done", take=1, duration_s=1.0)


def _parse(body: str) -> list[dict]:
    out = []
    for block in body.replace("\r\n", "\n").split("\n\n"):
        ev = {}
        for line in block.splitlines():
            if line.startswith(":") or ":" not in line:
                continue
            k, _, v = line.partition(":")
            ev[k] = v.strip()
        if "event" in ev:
            ev["data"] = json.loads(ev["data"])
            out.append(ev)
    return out


async def _collect(agen, until=None, timeout=5.0):
    got = []

    async def run():
        async for msg in agen:
            got.append({**msg, "data": json.loads(msg["data"])})
            if until and until(got):
                break

    await asyncio.wait_for(run(), timeout)
    return got


def test_snapshot_first(client, store):
    gen, segs = _gen(store, 3)
    for s in segs:
        _done(store, s["id"])
    seq = store.last_event_seq(gen["id"])
    with client.stream("GET", f"/api/generations/{gen['id']}/events") as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        evs = _parse(r.read().decode())
    assert evs[0]["event"] == "generation"
    assert evs[0]["data"]["status"] == "done"
    assert evs[0]["data"]["total"] == 3  # equals the number of segment events that follow
    assert [e["event"] for e in evs[1:]] == ["segment"] * 3
    assert [e["data"]["segment_id"] for e in evs[1:]] == [s["id"] for s in segs]
    assert evs[1]["data"]["text"] == "Sentence 0."
    assert {e["id"] for e in evs} == {str(seq)}  # all tagged with the snapshot's max seq
    # A terminal generation with nothing pending closes the stream.
    assert len(evs) == 4


def test_unknown_or_bad_id_is_404(client):
    assert client.get(f"/api/generations/{new_id()}/events").status_code == 404
    assert client.get("/api/generations/not-a-ulid/events").status_code == 404


def test_stream_emits_five_segments_then_done(store):
    gen, segs = _gen(store, 5)

    async def main():
        poller = EventPoller(store, 0.01)
        stream = event_stream(store, poller, gen["id"])

        async def produce():
            await asyncio.sleep(0.05)
            for s in segs:
                await asyncio.to_thread(_done, store, s["id"])
                await asyncio.sleep(0.02)

        producer = asyncio.create_task(produce())
        got = await _collect(stream)  # ends by itself once the generation is done
        await producer
        assert poller.subscriber_count == 0 and not poller.running
        return got

    got = asyncio.run(main())
    snapshot, live = got[:6], got[6:]
    assert snapshot[0]["event"] == "generation" and snapshot[0]["data"]["total"] == 5
    seg_live = [e for e in live if e["event"] == "segment"]
    assert [e["data"]["segment_id"] for e in seg_live] == [s["id"] for s in segs]
    assert all(e["data"]["status"] == "done" for e in seg_live)
    assert live[-1]["event"] == "generation"
    assert live[-1]["data"] == {"status": "done", "done_count": 5, "failed_count": 0, "total": 5}
    seqs = [int(e["id"]) for e in live]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert min(seqs) > int(snapshot[0]["id"])


def test_last_event_id_resumes_after_seq(store):
    gen, segs = _gen(store, 2)
    _done(store, segs[0]["id"])
    snap = read_snapshot(store, gen["id"])  # what a client saw at seq S
    _done(store, segs[1]["id"])  # S+1: segment event, then the generation "done" event
    after = store.events_after(gen["id"], snap[0])
    seg_seq = next(e["seq"] for e in after if e["type"] == "segment")

    async def main(last_id):
        return await _collect(event_stream(store, EventPoller(store, 0.01), gen["id"], last_id, snap))

    resumed = asyncio.run(main(seg_seq))[3:]  # skip the snapshot (1 generation + 2 segments)
    assert [int(e["id"]) for e in resumed] == [e["seq"] for e in after if e["seq"] > seg_seq]
    assert resumed[-1]["data"]["status"] == "done"

    # An older Last-Event-ID than the snapshot: the snapshot covers it, live starts after S.
    full = asyncio.run(main(1))[3:]
    assert [int(e["id"]) for e in full] == [e["seq"] for e in after]


def test_last_event_id_header_is_honoured(client, store):
    gen, segs = _gen(store, 1)
    _done(store, segs[0]["id"])
    with client.stream("GET", f"/api/generations/{gen['id']}/events", headers={"Last-Event-ID": "999999"}) as r:
        evs = _parse(r.read().decode())
    assert [e["event"] for e in evs] == ["generation", "segment"]  # snapshot only, nothing replayed


def test_one_poller_for_many_clients_and_disconnect_unsubscribes(store):
    gen, _ = _gen(store, 2)

    async def main():
        poller = EventPoller(store, 0.01)
        streams = [event_stream(store, poller, gen["id"]) for _ in range(3)]
        for s in streams:
            await anext(s)  # the snapshot's generation event: subscribed
        assert poller.subscriber_count == 3
        assert poller.loops_started == 1 and poller.running
        await streams[0].aclose()
        assert poller.subscriber_count == 2 and poller.running
        for s in streams[1:]:
            await s.aclose()
        assert poller.subscriber_count == 0
        assert not poller.running
        assert poller.loops_started == 1

    asyncio.run(main())


def test_cancelled_stream_stays_open_until_no_segment_is_generating(store):
    gen, segs = _gen(store, 2)
    store.update_segment(segs[0]["id"], status="generating")
    store.update_generation(gen["id"], status="cancelled")  # cancel while segment 1 is being generated

    async def main():
        poller = EventPoller(store, 0.01)
        stream = event_stream(store, poller, gen["id"])

        async def worker_discards():
            await asyncio.sleep(0.15)
            await asyncio.to_thread(store.update_segment, segs[0]["id"], status="queued")

        task = asyncio.create_task(worker_discards())
        got = await _collect(stream)  # must not end before the worker's segment event
        await task
        return got

    got = asyncio.run(main())
    assert got[0]["data"]["status"] == "cancelled"
    last_seg = [e for e in got[3:] if e["event"] == "segment"]
    assert last_seg, "the stream closed before the running segment settled"
    assert (last_seg[-1]["data"]["segment_id"], last_seg[-1]["data"]["status"]) == (segs[0]["id"], "queued")


def test_segment_events_carry_brk_and_pause(client, store):
    """FR-16/FR-20: the snapshot and live segment events carry the row's boundary and pause (null for legacy)."""
    gen, segs = store.insert_generation(
        text="x", voice_id="fake_a", segments=[("Why?", "paragraph", 900), ("Done.", "end", 0)]
    )
    legacy, _ = _gen(store, 1)
    for s in segs:
        _done(store, s["id"])
    _done(store, store.list_segments(legacy["id"])[0]["id"])
    with client.stream("GET", f"/api/generations/{gen['id']}/events") as r:
        evs = _parse(r.read().decode())
    segment_events = [e["data"] for e in evs if e["event"] == "segment"]
    assert [(d["brk"], d["pause_after_ms"]) for d in segment_events] == [("paragraph", 900), ("end", 0)]
    with client.stream("GET", f"/api/generations/{legacy['id']}/events") as r:
        evs = _parse(r.read().decode())
    assert [(e["data"]["brk"], e["data"]["pause_after_ms"]) for e in evs if e["event"] == "segment"] == [(None, None)]
    live = [e["payload"] for e in store.events_after(gen["id"]) if e["type"] == "segment"]
    assert live and all("brk" in p and "pause_after_ms" in p for p in live)
