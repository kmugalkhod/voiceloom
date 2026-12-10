"""SQLite metadata store: derived generation status, events, cascade delete, history listing."""

from __future__ import annotations

import threading
import time

import pytest

from voiceloom.store.sqlite import SqliteMetadataStore, derive_status


def make_gen(store, n=3, **kw):
    return store.insert_generation(text=" ".join(f"S{i}." for i in range(n)), voice_id="af_heart",
                                   segments=[f"S{i}." for i in range(n)], **kw)  # fmt: skip


def test_pragmas(store):
    assert store.fetch_one("PRAGMA journal_mode")["journal_mode"] == "wal"
    assert store.fetch_one("PRAGMA foreign_keys")["foreign_keys"] == 1
    assert store.fetch_one("PRAGMA busy_timeout")["timeout"] == 5000


@pytest.mark.parametrize(
    ("counts", "current", "expected"),
    [
        ({"total": 3, "queued": 3}, "queued", "queued"),
        ({"total": 3, "queued": 2, "generating": 1}, "queued", "generating"),
        ({"total": 3, "queued": 2, "done": 1}, "generating", "generating"),
        ({"total": 3, "done": 3}, "generating", "done"),
        ({"total": 3, "done": 2, "failed": 1}, "generating", "partial"),
        ({"total": 3, "failed": 2, "generating": 1}, "generating", "generating"),
        ({"total": 2, "failed": 2}, "generating", "failed"),
        ({"total": 3, "done": 3}, "cancelled", "cancelled"),
    ],
)
def test_derive_status(counts, current, expected):
    assert derive_status(counts, current) == expected


def test_generation_status_follows_segments(store):
    gen, segs = make_gen(store, 3)
    assert gen["status"] == "queued" and [s["idx"] for s in segs] == [1.0, 2.0, 3.0]
    assert all(s["rev"] == 1 and s["status"] == "queued" for s in segs)
    store.update_segment(segs[0]["id"], status="generating")
    assert store.get_generation(gen["id"])["status"] == "generating"
    store.update_segment(segs[0]["id"], status="done", duration_s=1.0, take=1)
    store.update_segment(segs[1]["id"], status="failed", error="boom")
    assert store.get_generation(gen["id"])["status"] == "generating"  # segment 3 still queued
    store.update_segment(segs[2]["id"], status="done", duration_s=1.5, take=1)
    assert store.get_generation(gen["id"])["status"] == "partial"
    store.update_segment(segs[1]["id"], status="done", error=None, duration_s=2.0, take=1)
    assert store.get_generation(gen["id"])["status"] == "done"


def test_status_derived_in_same_transaction(store):
    gen, segs = make_gen(store, 1)
    with pytest.raises(RuntimeError), store.transaction():
        store.update_segment(segs[0]["id"], status="done", duration_s=1.0)
        assert store.get_generation(gen["id"])["status"] == "done"  # visible inside the transaction
        raise RuntimeError("roll back")
    assert store.get_segment(segs[0]["id"])["status"] == "queued"
    assert store.get_generation(gen["id"])["status"] == "queued"  # rolled back together


def test_expect_rev_guards_stale_writes(store):
    _, segs = make_gen(store, 1)
    sid = segs[0]["id"]
    store.update_segment(sid, rev=2, text="Edited.")
    assert store.update_segment(sid, expect_rev=1, status="done") is None
    assert store.get_segment(sid)["status"] == "queued"
    assert store.update_segment(sid, expect_rev=2, status="done")["status"] == "done"


def test_events_seq_monotonic_per_generation(store):
    gen, segs = make_gen(store, 3)
    other, other_segs = make_gen(store, 2)
    for s in segs:
        store.update_segment(s["id"], status="generating")
        store.update_segment(other_segs[0]["id"], status="generating")
        store.update_segment(s["id"], status="done", duration_s=1.0, take=1)
    evs = store.events_after(gen["id"])
    seqs = [e["seq"] for e in evs]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    assert evs[-1]["type"] == "generation" and evs[-1]["payload"]["status"] == "done"
    assert evs[-1]["payload"] == {"status": "done", "done_count": 3, "failed_count": 0, "total": 3}
    seg_ev = next(e for e in evs if e["type"] == "segment")
    # brk and pause_after_ms (FR-16) travel with every segment event, so a live-inserted row has its pause
    keys = {"segment_id", "idx", "status", "take", "duration_s", "error", "text", "brk", "pause_after_ms"}
    assert set(seg_ev["payload"]) == keys
    assert seg_ev["payload"]["text"] == "S0."  # created segments carry their text
    later = [e for e in evs if e["type"] == "segment" and e["payload"]["status"] == "done"]
    assert "text" not in later[0]["payload"]  # status-only changes stay small
    mid = seqs[len(seqs) // 2]
    assert [e["seq"] for e in store.events_after(gen["id"], mid)] == [s for s in seqs if s > mid]
    assert store.last_event_seq(gen["id"]) == seqs[-1]
    store.update_segment(segs[0]["id"], text="Edited.", rev=2, status="queued")
    assert store.events_after(gen["id"])[-2]["payload"]["text"] == "Edited."


def test_insert_segment_between_neighbours(store):
    gen, segs = make_gen(store, 3)
    store.update_segment(segs[0]["id"], status="done", duration_s=1.0)
    new = store.insert_segment(gen["id"], "Inserted.", after_id=segs[1]["id"])
    assert segs[1]["idx"] < new["idx"] < segs[2]["idx"]
    assert [s["text"] for s in store.list_segments(gen["id"])] == ["S0.", "S1.", "Inserted.", "S2."]
    last = store.insert_segment(gen["id"], "Last.", after_id=segs[2]["id"])
    assert last["idx"] > segs[2]["idx"]


def test_delete_generation_cascades(store):
    gen, segs = make_gen(store, 2)
    store.update_segment(segs[0]["id"], status="done", audio_blob=f"segments/{gen['id']}/a-1.wav")
    store.upsert_export(gen["id"], "wav", f"exports/{gen['id']}/narration.wav", "h")
    keep, _ = make_gen(store, 1)
    blobs = store.delete_generation(gen["id"])
    assert set(blobs) == {f"segments/{gen['id']}/a-1.wav", f"exports/{gen['id']}/narration.wav"}
    assert store.get_generation(gen["id"]) is None
    for table in ("segments", "exports", "events"):
        assert store.fetch_one(f"SELECT COUNT(*) AS n FROM {table} WHERE generation_id = ?", (gen["id"],))["n"] == 0
    assert store.get_generation(keep["id"]) is not None and store.events_after(keep["id"])


def test_list_newest_first_50_per_page_and_q(store):
    ids = []
    for i in range(53):
        g, _ = store.insert_generation(
            text=f"Body {i} {'special words' if i == 7 else 'plain'}.",
            voice_id="af_heart",
            segments=["x"],
            title="Chapter 100%" if i == 9 else f"Gen {i}",
        )
        ids.append(g["id"])
    first = store.list_generations()
    assert set(first) == {"items", "page", "page_size", "total"}
    assert first["total"] == 53 and len(first["items"]) == 50 and first["page_size"] == 50
    assert [g["id"] for g in first["items"]] == ids[::-1][:50]
    assert first["items"][0]["segment_count"] == 1
    second = store.list_generations(page=2)
    assert [g["id"] for g in second["items"]] == ids[::-1][50:]
    assert [g["id"] for g in store.list_generations(q="special")["items"]] == [ids[7]]
    assert [g["id"] for g in store.list_generations(q="Gen 1")["items"]][-1] == ids[1]
    assert [g["id"] for g in store.list_generations(q="100%")["items"]] == [ids[9]]
    assert store.list_generations(q="nothing-like-this")["total"] == 0


def test_voices_crud_and_soft_delete(store):
    v = store.insert_voice(name="Me", kind="cloned", engine="qwen3tts", sample_blob="voices/x/sample.wav")
    assert v["status"] == "preparing"
    store.update_voice(v["id"], status="ready", ref_text="hello")
    assert store.get_voice(v["id"])["ref_text"] == "hello"
    assert store.soft_delete_voice(v["id"])
    assert store.list_voices() == []
    assert store.list_voices(include_deleted=True)[0]["deleted_at"]
    with pytest.raises(ValueError):
        store.update_voice(v["id"], bogus=1)


def test_exports_upsert(store):
    gen, _ = make_gen(store, 1)
    store.upsert_export(gen["id"], "mp3", "k1", "h1")
    store.upsert_export(gen["id"], "mp3", "k2", "h2")
    assert store.get_export(gen["id"], "mp3")["segments_hash"] == "h2"
    assert store.delete_exports(gen["id"]) == ["k2"]


def test_heartbeat_row(store):
    assert store.worker_status() is None
    store.write_heartbeat(worker_id="w1", pid=1, state="idle", loaded_engine=None, current_job_id=None, rss_mb=50.0)
    store.write_heartbeat(worker_id="w1", pid=1, state="generating", loaded_engine="fake", current_job_id="j")
    row = store.worker_status()
    assert row["state"] == "generating" and row["loaded_engine"] == "fake" and row["last_seen"]
    assert store.fetch_one("SELECT COUNT(*) AS n FROM worker_status")["n"] == 1


def test_threads_get_own_connections(store, settings):
    gen, segs = make_gen(store, 4)
    errors = []

    def work(seg):
        try:
            store.update_segment(seg["id"], status="done", duration_s=1.0)
        except Exception as exc:  # pragma: no cover - surfaced below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(s,)) for s in segs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert store.get_generation(gen["id"])["status"] == "done"


def test_busy_writer_waits_instead_of_failing(settings):
    a = SqliteMetadataStore(settings.db_path)
    a.init_schema()
    b = SqliteMetadataStore(settings.db_path)
    gen, segs = make_gen(a, 1)
    done = threading.Event()

    def hold():
        with a.transaction():
            a.update_segment(segs[0]["id"], status="generating")
            time.sleep(0.3)
        done.set()

    t = threading.Thread(target=hold)
    t.start()
    time.sleep(0.05)
    b.update_segment(segs[0]["id"], status="done", duration_s=1.0)  # waits for a's lock
    t.join()
    assert done.is_set() and b.get_generation(gen["id"])["status"] == "done"
    a.close()
    b.close()


def test_insert_generation_plain_strings_store_null_pacing(store):
    _, segs = make_gen(store, 2)
    assert [(s["brk"], s["pause_after_ms"]) for s in segs] == [(None, None), (None, None)]


def test_insert_generation_with_pieces(store):
    _, segs = store.insert_generation(
        text="Hi? Yes.", voice_id="af_heart", segments=[("Hi?", "question", 450), ("Yes.", "end", 0), "Plain."]
    )
    assert [(s["text"], s["brk"], s["pause_after_ms"]) for s in segs] == [
        ("Hi?", "question", 450), ("Yes.", "end", 0), ("Plain.", None, None),
    ]  # fmt: skip


def test_insert_segment_takes_brk_and_pause(store):
    gen, segs = make_gen(store, 1)
    seg = store.insert_segment(gen["id"], "More.", after_id=segs[0]["id"], brk="sentence", pause_after_ms=350)
    assert (seg["brk"], seg["pause_after_ms"]) == ("sentence", 350)
    plain = store.insert_segment(gen["id"], "First.")
    assert (plain["brk"], plain["pause_after_ms"]) == (None, None)


def test_voice_seed_round_trips(store):
    v = store.insert_voice(name="Me", kind="cloned", engine="fake", seed=123)
    assert v["seed"] == 123
    assert store.update_voice(v["id"], seed=7)["seed"] == 7
    assert store.insert_voice(name="Stock", kind="stock", engine="fake")["seed"] is None
