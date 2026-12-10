"""Generations REST API (FR-6 to FR-8, FR-12, AC-4, AC-5, AC-7 cancel, AC-11)."""

from __future__ import annotations

import json
import threading
import time

import pytest

# one sentence per line: script pacing packs sentences that share a line into one segment (FR-14)
FIVE = "One fish.\nTwo fish.\nRed fish.\nBlue fish.\nThis one has a little star."


def jobs(store, **where) -> list[dict]:
    rows = store.fetch_all("SELECT * FROM jobs ORDER BY created_at, id")
    return [r for r in rows if all(r[k] == v for k, v in where.items())]


def create(client, text=FIVE, voice_id="fake_a", **extra):
    return client.post("/api/generations", json={"text": text, "voice_id": voice_id, **extra})


def run_worker(settings, store, blobs, queue, **overrides) -> int:
    from voiceloom.worker.runner import Worker

    s = settings.model_copy(update=overrides) if overrides else settings
    return Worker(s, store, blobs, queue, worker_id="w-test").drain()


def test_create_returns_201_with_5_queued_segments_and_5_jobs(client, store):
    r = create(client, title="Fish")
    assert r.status_code == 201, r.text
    gen = r.json()
    assert gen["title"] == "Fish" and gen["status"] == "queued" and gen["voice_id"] == "fake_a"
    assert gen["voice_name"] == "Fake A"
    segs = gen["segments"]
    assert [s["text"] for s in segs] == [
        "One fish.",
        "Two fish.",
        "Red fish.",
        "Blue fish.",
        "This one has a little star.",
    ]
    assert all(s["status"] == "queued" for s in segs)
    assert [s["position"] for s in segs] == [1, 2, 3, 4, 5]
    created = jobs(store, kind="generate_segment", generation_id=gen["id"])
    assert len(created) == 5 and all(j["status"] == "queued" for j in created)
    assert [j["segment_id"] for j in created] == [s["id"] for s in segs]  # one job per segment, in order
    assert json.loads(created[0]["payload_json"]) == {"generation_id": gen["id"], "segment_id": segs[0]["id"], "rev": 1}


def test_create_writes_the_opening_events(client, store):
    gen = create(client).json()
    events = store.events_after(gen["id"])
    assert sum(e["type"] == "segment" for e in events) == 5
    assert events[-1]["type"] == "generation" and events[-1]["payload"]["total"] == 5


def test_default_title_is_the_first_words(client):
    gen = create(client, text="In 1838 Alan Stevenson began building a lighthouse on a reef.").json()
    assert gen["title"] == "In 1838 Alan Stevenson began building a lighthouse…"


def test_settings_are_kept_and_validated(client):
    gen = create(client, settings={"speed": 1.1, "pause_ms": 500}).json()
    assert gen["settings"] == {"speed": 1.1, "pause_ms": 500, "pacing": "script"}
    assert create(client, settings={"speed": 2}).status_code == 422
    assert create(client, settings={"pause_ms": 5000}).status_code == 422


def test_over_length_script_422(client, settings, store):
    r = create(client, text="a" * (settings.max_script_chars + 1))
    assert r.status_code == 422 and r.json()["error"]["code"] == "script_too_long"
    assert jobs(store) == []


def test_empty_script_422(client):
    r = create(client, text="  \n ")
    assert r.status_code == 422 and r.json()["error"]["code"] == "empty_script"


@pytest.mark.parametrize("voice_id", ["nobody", "fake:nobody", "nosuchengine:fake_a", "01ARZ3NDEKTSV4RRFFQ69G5FAV"])
def test_unknown_voice_422(client, store, voice_id):
    r = create(client, voice_id=voice_id)
    assert r.status_code == 422 and r.json()["error"]["code"] == "unknown_voice"
    assert jobs(store) == []


def test_cloned_voice_must_be_ready(client, store):
    preparing = store.insert_voice(name="Soon", kind="cloned", engine="fake", status="preparing")
    assert create(client, voice_id=preparing["id"]).json()["error"]["code"] == "voice_not_ready"
    ready = store.insert_voice(name="Me", kind="cloned", engine="fake", status="ready")
    r = create(client, voice_id=ready["id"])
    assert r.status_code == 201 and r.json()["voice_name"] == "Me"
    assert {j["engine"] for j in jobs(store)} == {"fake"}


def test_engine_prefixed_stock_voice(client):
    assert create(client, voice_id="fake:fake_b").status_code == 201


def test_get_returns_the_generation_with_its_segments_until_done(client, settings, store, blobs, queue):
    gen = create(client).json()
    assert run_worker(settings, store, blobs, queue) == 5
    got = client.get(f"/api/generations/{gen['id']}").json()
    assert got["status"] == "done"
    assert all(s["status"] == "done" and s["duration_s"] > 0 and s["take"] == 1 for s in got["segments"])
    assert got["total_duration_s"] == pytest.approx(sum(s["duration_s"] for s in got["segments"]), abs=0.01)
    assert "audio_blob" not in got["segments"][0]


def test_get_unknown_404(client):
    assert client.get("/api/generations/01ARZ3NDEKTSV4RRFFQ69G5FAV").status_code == 404


@pytest.mark.parametrize(
    "bad", ["123", "not-a-ulid", "01ARZ3NDEKTSV4RRFFQ69G5FAVX", "01ARZ3NDEKTSV4RRFFQ69G5FAI", "fake_a"]
)
def test_non_ulid_ids_rejected(client, bad):
    for method, path in (
        ("GET", f"/api/generations/{bad}"),
        ("DELETE", f"/api/generations/{bad}"),
        ("POST", f"/api/generations/{bad}/cancel"),
    ):
        r = client.request(method, path)
        assert r.status_code == 422, (method, path, r.status_code)
        assert r.json()["error"]["code"] == "validation_error"


def test_cancel_drops_queued_and_sets_cancelled(client, settings, store, blobs, queue):
    gen = create(client).json()
    from voiceloom.worker.runner import Worker

    Worker(settings, store, blobs, queue, worker_id="w-test").run_once()  # one segment done, four queued
    r = client.post(f"/api/generations/{gen['id']}/cancel")
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    assert jobs(store, generation_id=gen["id"], status="queued") == []
    assert len(jobs(store, generation_id=gen["id"], status="cancelled")) == 4
    assert run_worker(settings, store, blobs, queue) == 0
    got = client.get(f"/api/generations/{gen['id']}").json()
    assert got["status"] == "cancelled"
    assert [s["status"] for s in got["segments"]].count("done") == 1
    assert store.events_after(gen["id"])[-1]["payload"]["status"] == "cancelled"


def test_cancel_finished_generation_409(client, settings, store, blobs, queue):
    gen = create(client).json()
    run_worker(settings, store, blobs, queue)
    r = client.post(f"/api/generations/{gen['id']}/cancel")
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_cancellable"


def test_list_fast_while_worker_busy(client, settings, store, blobs, queue):
    """AC-11: while a slow fake job runs, GET /api/generations answers in < 200 ms."""
    from voiceloom.worker.runner import Worker

    create(client, text="A slow sentence.")
    worker = Worker(settings.model_copy(update={"fake_delay_s": 1.0}), store, blobs, queue, worker_id="w-slow")
    t = threading.Thread(target=worker.run_once)
    t.start()
    try:
        deadline = time.monotonic() + 5
        while not jobs(store, status="running") and time.monotonic() < deadline:
            time.sleep(0.01)
        assert jobs(store, status="running"), "the slow job never started"
        client.get("/api/generations")  # warm-up
        start = time.perf_counter()
        r = client.get("/api/generations")
        elapsed = time.perf_counter() - start
        assert jobs(store, status="running"), "the job finished before the timed request"
    finally:
        t.join()
    assert r.status_code == 200
    assert elapsed < 0.2, f"{elapsed * 1000:.0f} ms"


# -- script pacing (FR-14 to FR-16) ----------------------------------------------------------------------

AC9 = "The Ganga. It flows east.\nWhy?\n\nIt waits... and then it floods. Done."


def test_create_script_paced_pieces_and_pauses(client):
    r = create(client, text=AC9)
    assert r.status_code == 201, r.text
    gen = r.json()
    assert gen["settings"]["pacing"] == "script"
    segs = client.get(f"/api/generations/{gen['id']}").json()["segments"]
    texts = ["The Ganga. It flows east.", "Why?", "It waits...", "and then it floods. Done."]
    assert [s["text"] for s in segs] == texts
    assert [s["brk"] for s in segs] == ["line", "paragraph", "ellipsis", "end"]
    assert [s["pause_after_ms"] for s in segs] == [350, 900, 800, 0]


def test_pause_ms_overrides_sentence_line_and_question(client):
    gen = create(client, text="Line one.\nIs it? Yes.\nWhy not? Ok\n\nEnd.", settings={"pause_ms": 500}).json()
    segs = gen["segments"]
    assert [(s["brk"], s["pause_after_ms"]) for s in segs] == [
        ("line", 500),
        ("line", 500),
        ("paragraph", 900),
        ("end", 0),
    ]
    # more than 300 characters of short questions: the packed pieces end in "?" -> question = pause_ms + 100
    questions = " ".join(f"Is this question number {k}?" for k in range(20))
    q = create(client, text=questions, settings={"pause_ms": 500}).json()["segments"]
    assert len(q) > 1
    assert [(s["brk"], s["pause_after_ms"]) for s in q[:-1]] == [("question", 600)] * (len(q) - 1)
    d = create(client, text=questions).json()["segments"]
    assert d[0]["pause_after_ms"] == 450


def test_pause_ms_out_of_range_rejected(client):
    r = create(client, text="Hi.", settings={"pause_ms": 5000})
    assert r.status_code == 422
    assert "pause_ms" in r.text


def test_legacy_segments_have_null_brk_and_pause(client, store):
    gen, _ = store.insert_generation(text="Old one. Old two.", voice_id="fake_a", segments=["Old one.", "Old two."])
    got = client.get(f"/api/generations/{gen['id']}").json()
    assert [(s["brk"], s["pause_after_ms"]) for s in got["segments"]] == [(None, None), (None, None)]
