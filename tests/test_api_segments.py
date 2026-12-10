"""Segments REST API (FR-10, FR-11, AC-6, AC-7)."""

from __future__ import annotations

import json

import pytest

from voiceloom.queue import PRIORITY_INTERACTIVE

# one sentence per line: script pacing packs sentences that share a line into one segment (FR-14)
TWENTY = "\n".join(f"Sentence number {i}." for i in range(1, 21))
MISSING = "01ARZ3NDEKTSV4RRFFQ69G5FAV"


def queued(store, gen_id=None) -> list[dict]:
    rows = store.fetch_all("SELECT * FROM jobs WHERE status = 'queued' ORDER BY created_at, id")
    return [r for r in rows if gen_id is None or r["generation_id"] == gen_id]


def drain(settings, store, blobs, queue) -> int:
    from voiceloom.worker.runner import Worker

    return Worker(settings, store, blobs, queue, worker_id="w-test").drain()


@pytest.fixture
def done_gen(client, settings, store, blobs, queue):
    """A done 20-segment generation (AC-6 Given)."""
    gen = client.post("/api/generations", json={"text": TWENTY, "voice_id": "fake_a"}).json()
    assert drain(settings, store, blobs, queue) == 20
    got = client.get(f"/api/generations/{gen['id']}").json()
    assert got["status"] == "done"
    return got


def base(gen) -> str:
    return f"/api/generations/{gen['id']}/segments"


# -- edit (AC-6) -----------------------------------------------------------------------------------------


def test_patch_enqueues_exactly_one_job(client, store, done_gen):
    seg7 = done_gen["segments"][6]
    r = client.patch(f"{base(done_gen)}/{seg7['id']}", json={"text": "Segment seven, rewritten."})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "queued" and out["text"] == "Segment seven, rewritten." and out["position"] == 7
    jobs = queued(store)
    assert len(jobs) == 1
    job = jobs[0]
    assert job["kind"] == "generate_segment" and job["segment_id"] == seg7["id"]
    assert job["priority"] == PRIORITY_INTERACTIVE
    assert json.loads(job["payload_json"])["rev"] == store.get_segment(seg7["id"])["rev"] == 2


def test_only_that_segment_changes(client, settings, store, blobs, queue, done_gen):
    before = {s["id"]: s for s in store.list_segments(done_gen["id"])}
    seg7 = done_gen["segments"][6]["id"]
    client.patch(f"{base(done_gen)}/{seg7}", json={"text": "Segment seven, rewritten."})
    assert client.get(f"/api/generations/{done_gen['id']}").json()["status"] == "generating"
    assert drain(settings, store, blobs, queue) == 1
    after = {s["id"]: s for s in store.list_segments(done_gen["id"])}
    for sid, old in before.items():
        new = after[sid]
        if sid == seg7:
            assert new["take"] == old["take"] + 1 and new["audio_blob"] != old["audio_blob"]
            assert new["status"] == "done" and new["text"] == "Segment seven, rewritten."
            assert not blobs.exists(old["audio_blob"]) and blobs.exists(new["audio_blob"])
        else:
            assert (new["take"], new["audio_blob"], new["rev"], new["text"]) == (
                old["take"],
                old["audio_blob"],
                old["rev"],
                old["text"],
            )
    assert client.get(f"/api/generations/{done_gen['id']}").json()["status"] == "done"


def test_patch_twice_keeps_one_queued_job(client, store, done_gen):
    sid = done_gen["segments"][0]["id"]
    client.patch(f"{base(done_gen)}/{sid}", json={"text": "First edit."})
    client.patch(f"{base(done_gen)}/{sid}", json={"text": "Second edit."})
    jobs = queued(store)
    assert len(jobs) == 1 and json.loads(jobs[0]["payload_json"])["rev"] == 3


def test_patch_event_carries_the_text(client, store, done_gen):
    sid = done_gen["segments"][2]["id"]
    client.patch(f"{base(done_gen)}/{sid}", json={"text": "New words."})
    seg_events = [e for e in store.events_after(done_gen["id"]) if e["type"] == "segment"]
    assert seg_events[-1]["payload"]["segment_id"] == sid
    assert seg_events[-1]["payload"]["status"] == "queued" and seg_events[-1]["payload"]["text"] == "New words."


def test_patch_validates_text(client, settings, done_gen):
    sid = done_gen["segments"][0]["id"]
    assert client.patch(f"{base(done_gen)}/{sid}", json={"text": "  "}).status_code == 422
    long = "x" * (settings.segment_max_chars + 1)
    r = client.patch(f"{base(done_gen)}/{sid}", json={"text": long})
    assert r.status_code == 422 and r.json()["error"]["code"] == "segment_too_long"


def test_exports_invalidated(client, store, blobs, done_gen):
    key = f"exports/{done_gen['id']}/narration.wav"
    blobs.put(key, b"RIFF")
    store.upsert_export(done_gen["id"], "wav", key, "hash")
    sid = done_gen["segments"][0]["id"]
    client.patch(f"{base(done_gen)}/{sid}", json={"text": "Changed."})
    assert store.list_exports(done_gen["id"]) == [] and not blobs.exists(key)

    for call in (
        lambda: client.post(f"{base(done_gen)}/{sid}/regenerate"),
        lambda: client.post(base(done_gen), json={"text": "Inserted.", "after_id": sid}),
        lambda: client.delete(f"{base(done_gen)}/{done_gen['segments'][5]['id']}"),
    ):
        blobs.put(key, b"RIFF")
        store.upsert_export(done_gen["id"], "wav", key, "hash")
        assert call().status_code in (200, 201, 204)
        assert store.list_exports(done_gen["id"]) == [] and not blobs.exists(key)


# -- regenerate ------------------------------------------------------------------------------------------


def test_regenerate_makes_a_new_take(client, settings, store, blobs, queue, done_gen):
    seg = done_gen["segments"][3]
    r = client.post(f"{base(done_gen)}/{seg['id']}/regenerate")
    assert r.status_code == 200 and r.json()["status"] == "queued" and r.json()["text"] == seg["text"]
    assert [j["segment_id"] for j in queued(store)] == [seg["id"]]
    drain(settings, store, blobs, queue)
    assert store.get_segment(seg["id"])["take"] == seg["take"] + 1


def test_retry_a_failed_segment(client, settings, store, blobs, queue):
    s = settings.model_copy(update={"fake_fail_on_text": "boom"})
    gen = client.post("/api/generations", json={"text": "Fine.\nThis goes boom.", "voice_id": "fake_a"}).json()
    from voiceloom.worker.runner import Worker

    Worker(s, store, blobs, queue, worker_id="w-test").drain()
    got = client.get(f"/api/generations/{gen['id']}").json()
    assert got["status"] == "partial"
    failed = got["segments"][1]
    client.patch(f"{base(gen)}/{failed['id']}", json={"text": "This one is fine now."})
    drain(settings, store, blobs, queue)
    assert client.get(f"/api/generations/{gen['id']}").json()["status"] == "done"


# -- insert (AC-7) ---------------------------------------------------------------------------------------


def test_insert_between_and_enqueue_only_it(client, settings, store, blobs, queue, done_gen):
    seg2, seg3 = done_gen["segments"][1], done_gen["segments"][2]
    r = client.post(base(done_gen), json={"text": "A brand new sentence.", "after_id": seg2["id"]})
    assert r.status_code == 201, r.text
    new = r.json()
    assert new["status"] == "queued" and new["position"] == 3
    assert seg2["idx"] < new["idx"] < seg3["idx"]
    assert [j["segment_id"] for j in queued(store)] == [new["id"]]
    assert queued(store)[0]["priority"] == PRIORITY_INTERACTIVE

    assert drain(settings, store, blobs, queue) == 1
    got = client.get(f"/api/generations/{done_gen['id']}").json()
    assert [s["id"] for s in got["segments"]][1:4] == [seg2["id"], new["id"], seg3["id"]]
    assert [s["position"] for s in got["segments"]] == list(range(1, 22))
    assert got["status"] == "done"


def test_insert_first_without_after_id(client, done_gen):
    new = client.post(base(done_gen), json={"text": "Opening line."}).json()
    got = client.get(f"/api/generations/{done_gen['id']}").json()
    assert got["segments"][0]["id"] == new["id"] and new["position"] == 1


def test_insert_after_unknown_segment_404(client, store, done_gen):
    assert client.post(base(done_gen), json={"text": "x", "after_id": MISSING}).status_code == 404
    assert queued(store) == []


def test_insert_after_a_segment_of_another_generation_404(client, done_gen):
    other = client.post("/api/generations", json={"text": "Other one.", "voice_id": "fake_a"}).json()
    r = client.post(base(done_gen), json={"text": "x", "after_id": other["segments"][0]["id"]})
    assert r.status_code == 404


# -- delete ----------------------------------------------------------------------------------------------


def test_delete_reindexes_the_rest(client, store, blobs, done_gen):
    seg5 = done_gen["segments"][4]
    blob = store.get_segment(seg5["id"])["audio_blob"]
    assert client.delete(f"{base(done_gen)}/{seg5['id']}").status_code == 204
    got = client.get(f"/api/generations/{done_gen['id']}").json()
    assert len(got["segments"]) == 19 and seg5["id"] not in [s["id"] for s in got["segments"]]
    assert [s["position"] for s in got["segments"]] == list(range(1, 20))
    assert got["segments"][4]["id"] == done_gen["segments"][5]["id"]
    assert not blobs.exists(blob)
    assert store.events_after(done_gen["id"])[-2]["payload"]["status"] == "deleted"


def test_delete_drops_its_queued_job(client, store):
    gen = client.post("/api/generations", json={"text": "One.\nTwo.", "voice_id": "fake_a"}).json()
    sid = gen["segments"][0]["id"]
    client.delete(f"{base(gen)}/{sid}")
    assert [j["segment_id"] for j in queued(store)] == [gen["segments"][1]["id"]]


def test_out_of_range_segment_404(client, done_gen):
    for method, path, body in (
        ("PATCH", f"{base(done_gen)}/{MISSING}", {"text": "x"}),
        ("POST", f"{base(done_gen)}/{MISSING}/regenerate", None),
        ("DELETE", f"{base(done_gen)}/{MISSING}", None),
        ("PATCH", f"/api/generations/{MISSING}/segments/{done_gen['segments'][0]['id']}", {"text": "x"}),
    ):
        assert client.request(method, path, json=body).status_code == 404, (method, path)


def test_non_ulid_segment_ids_422(client, done_gen):
    assert client.patch(f"{base(done_gen)}/7", json={"text": "x"}).status_code == 422
    assert client.delete(f"{base(done_gen)}/seg-7").status_code == 422
    assert client.post(base(done_gen), json={"text": "x", "after_id": "7"}).status_code == 422


def test_editing_a_cancelled_generation_resumes_it(client, settings, store, blobs, queue):
    gen = client.post("/api/generations", json={"text": "One.\nTwo.\nThree.", "voice_id": "fake_a"}).json()
    client.post(f"/api/generations/{gen['id']}/cancel")
    client.post(f"{base(gen)}/{gen['segments'][0]['id']}/regenerate")
    assert sorted(j["segment_id"] for j in queued(store)) == sorted(s["id"] for s in gen["segments"])
    assert drain(settings, store, blobs, queue) == 3
    got = client.get(f"/api/generations/{gen['id']}").json()
    assert got["status"] == "done"


# -- segment audio (T-33) --------------------------------------------------------------------------------


def test_segment_audio_streams_the_current_take(client, settings, store, blobs, queue, done_gen):
    import io

    import soundfile as sf

    seg = done_gen["segments"][0]
    r = client.get(f"/api/segments/{seg['id']}/audio")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert "content-disposition" not in r.headers
    audio, sr = sf.read(io.BytesIO(r.content))
    assert abs(len(audio) / sr - seg["duration_s"]) < 0.01

    client.post(f"{base(done_gen)}/{seg['id']}/regenerate")
    assert client.get(f"/api/segments/{seg['id']}/audio?take=1").status_code == 200  # old take until replaced
    drain(settings, store, blobs, queue)
    assert client.get(f"/api/segments/{seg['id']}/audio?take=2").status_code == 200
    assert store.get_segment(seg["id"])["audio_blob"].endswith("-2.wav")


def test_segment_audio_404_without_audio_unknown_or_deleted(client, done_gen):
    queued = client.post("/api/generations", json={"text": "Not yet.", "voice_id": "fake_a"}).json()
    r = client.get(f"/api/segments/{queued['segments'][0]['id']}/audio")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert client.get(f"/api/segments/{MISSING}/audio").status_code == 404
    sid = done_gen["segments"][0]["id"]
    client.delete(f"{base(done_gen)}/{sid}")
    assert client.get(f"/api/segments/{sid}/audio").status_code == 404


def test_segment_audio_non_ulid_422(client):
    for bad in ("7", "not-a-ulid", "01ARZ3NDEKTSV4RRFFQ69G5FAI"):
        assert client.get(f"/api/segments/{bad}/audio").status_code == 422


def test_voice_preview_route_still_served(client):
    assert client.get("/api/voices/fake_a/preview").status_code == 202


# -- script pacing: edit / insert / delete rules (FR-18, AC-13) ------------------------------------------

AC9 = "The Ganga. It flows east.\nWhy?\n\nIt waits... and then it floods. Done."


@pytest.fixture
def paced(client, settings, store, blobs, queue):
    questions = " ".join(f"Is this question number {k}?" for k in range(20))
    gen = client.post("/api/generations", json={"text": f"{questions}\n{AC9}", "voice_id": "fake_a"}).json()
    drain(settings, store, blobs, queue)
    return client.get(f"/api/generations/{gen['id']}").json()


def _segs(client, gen):
    return client.get(f"/api/generations/{gen['id']}").json()["segments"]


def test_edit_recomputes_question_pause(client, paced):
    seg = paced["segments"][0]
    assert (seg["brk"], seg["pause_after_ms"]) == ("question", 450)
    r = client.patch(f"{base(paced)}/{seg['id']}", json={"text": "Now this ends with a full stop."})
    assert (r.json()["brk"], r.json()["pause_after_ms"]) == ("sentence", 350)
    r = client.patch(f"{base(paced)}/{seg['id']}", json={"text": "And now it asks again?"})
    assert (r.json()["brk"], r.json()["pause_after_ms"]) == ("question", 450)
    # an edit with "..." in the middle is never re-split
    r = client.patch(f"{base(paced)}/{seg['id']}", json={"text": "Wait... then go?"})
    assert r.json()["text"] == "Wait... then go?" and len(_segs(client, paced)) == len(paced["segments"])


def test_edit_keeps_paragraph_pause(client, paced):
    by_brk = {s["brk"]: s for s in paced["segments"]}
    for brk, pause in (("paragraph", 900), ("line", 350), ("ellipsis", 800), ("end", 0)):
        seg = by_brk[brk]
        r = client.patch(f"{base(paced)}/{seg['id']}", json={"text": "Rewritten as a question?"})
        assert (r.json()["brk"], r.json()["pause_after_ms"]) == (brk, pause)


def test_edit_uses_the_generation_pause_ms(client, settings, store, blobs, queue):
    questions = " ".join(f"Is this question number {k}?" for k in range(20))
    gen = client.post(
        "/api/generations", json={"text": questions, "voice_id": "fake_a", "settings": {"pause_ms": 500}}
    ).json()
    seg = gen["segments"][0]
    r = client.patch(f"{base(gen)}/{seg['id']}", json={"text": "A statement."})
    assert (r.json()["brk"], r.json()["pause_after_ms"]) == ("sentence", 500)


def test_insert_derives_its_boundary_and_keeps_the_previous_row(client, paced):
    before = paced["segments"][-3]  # "Why?" (paragraph, 900)
    r = client.post(base(paced), json={"text": "Is it new?", "after_id": before["id"]})
    assert r.status_code == 201
    assert (r.json()["brk"], r.json()["pause_after_ms"]) == ("question", 450)
    r = client.post(base(paced), json={"text": "Plain.", "after_id": before["id"]})
    assert (r.json()["brk"], r.json()["pause_after_ms"]) == ("sentence", 350)
    after = {s["id"]: s for s in _segs(client, paced)}[before["id"]]
    assert (after["brk"], after["pause_after_ms"]) == ("paragraph", 900)


def test_delete_keeps_the_previous_pause(client, paced):
    segs = paced["segments"]
    prev, victim = segs[-4], segs[-3]
    assert client.delete(f"{base(paced)}/{victim['id']}").status_code == 204
    now = {s["id"]: s for s in _segs(client, paced)}[prev["id"]]
    assert (now["brk"], now["pause_after_ms"]) == (prev["brk"], prev["pause_after_ms"])


def test_legacy_generation_edit_and_insert_stay_null(client, store):
    gen, _ = store.insert_generation(text="Old one. Old two.", voice_id="fake_a", segments=["Old one.", "Old two."])
    seg = client.get(f"/api/generations/{gen['id']}").json()["segments"][0]
    r = client.patch(f"/api/generations/{gen['id']}/segments/{seg['id']}", json={"text": "Now a question?"})
    assert (r.json()["brk"], r.json()["pause_after_ms"]) == (None, None)
    r = client.post(f"/api/generations/{gen['id']}/segments", json={"text": "Added?", "after_id": seg["id"]})
    assert (r.json()["brk"], r.json()["pause_after_ms"]) == (None, None)
