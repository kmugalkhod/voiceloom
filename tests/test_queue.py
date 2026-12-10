"""SQLite job queue (ADR-0004, AC-13)."""

from __future__ import annotations

import threading
import time

from voiceloom.queue import PRIORITY_BULK, PRIORITY_INTERACTIVE, PRIORITY_VOICE, JobQueue
from voiceloom.queue.sqlite import SqliteJobQueue
from voiceloom.store.sqlite import SqliteMetadataStore


def test_is_a_jobqueue(queue):
    assert isinstance(queue, JobQueue)


def test_claim_order_priority_then_loaded_engine_then_age(queue):
    bulk_k = queue.enqueue("generate_segment", {"n": 1}, priority=PRIORITY_BULK, engine="kokoro")
    bulk_q = queue.enqueue("generate_segment", {"n": 2}, priority=PRIORITY_BULK, engine="qwen3tts")
    edit = queue.enqueue("generate_segment", {"n": 3}, priority=PRIORITY_INTERACTIVE, engine="kokoro")
    voice = queue.enqueue("prepare_voice", {"n": 4}, priority=PRIORITY_VOICE, engine="qwen3tts")
    order = [queue.claim("w", loaded_engine="qwen3tts")["id"] for _ in range(4)]
    assert order == [voice, edit, bulk_q, bulk_k]
    assert queue.claim("w") is None


def test_claim_sets_running_and_counts_attempts(queue):
    jid = queue.enqueue("generate_segment", {"segment_id": "s"}, engine="fake")
    job = queue.claim("w1", "fake")
    assert job["id"] == jid and job["status"] == "running" and job["attempts"] == 1
    assert job["worker_id"] == "w1" and job["payload"] == {"segment_id": "s"}
    assert queue.depth() == 0
    queue.complete(jid)
    assert queue.get(jid)["status"] == "done" and queue.get(jid)["finished_at"]
    jid2 = queue.enqueue("generate_segment", {})
    queue.claim("w1")
    queue.fail(jid2, "boom")
    assert queue.get(jid2)["status"] == "failed" and queue.get(jid2)["error"] == "boom"


def test_concurrent_claims_never_duplicate(settings, store):
    q = SqliteJobQueue(store)
    for i in range(200):
        q.enqueue("generate_segment", {"i": i}, engine="fake")
    claimed: dict[str, list[str]] = {"a": [], "b": []}
    stores = []
    start = threading.Barrier(2)

    def worker(name):
        own = SqliteMetadataStore(settings.db_path)  # a separate connection (and store) per thread
        stores.append(own)
        wq = SqliteJobQueue(own)
        wq.depth()  # open the connection before the race starts
        start.wait()
        while (job := wq.claim(name, "fake")) is not None:
            claimed[name].append(job["id"])
            time.sleep(0.0005)  # a little "work" so the threads interleave
            wq.complete(job["id"])

    threads = [threading.Thread(target=worker, args=(n,)) for n in claimed]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    every = claimed["a"] + claimed["b"]
    assert len(every) == 200 and len(set(every)) == 200
    assert claimed["a"] and claimed["b"]  # both really competed
    assert q.depth() == 0
    for s in stores:
        s.close()


def test_orphan_requeued_attempts_incremented(queue):
    jid = queue.enqueue("generate_segment", {}, engine="fake")
    assert queue.claim("dead-worker")["attempts"] == 1
    requeued, failed = queue.requeue_orphans({"new-worker"}, max_attempts=2)
    assert (requeued, failed) == (1, [])
    job = queue.get(jid)
    assert job["status"] == "queued" and job["worker_id"] is None and job["attempts"] == 1
    assert queue.claim("new-worker")["attempts"] == 2


def test_live_worker_jobs_are_not_orphans(queue):
    jid = queue.enqueue("generate_segment", {})
    queue.claim("alive")
    assert queue.requeue_orphans({"alive"}, max_attempts=2) == (0, [])
    assert queue.get(jid)["status"] == "running"


def test_failed_after_max_attempts(queue):
    jid = queue.enqueue("generate_segment", {"segment_id": "s1"}, segment_id="s1")
    queue.claim("w1")
    queue.requeue_orphans(set(), max_attempts=2)
    queue.claim("w2")
    requeued, failed = queue.requeue_orphans(set(), max_attempts=2)
    assert requeued == 0 and [j["id"] for j in failed] == [jid]
    assert failed[0]["segment_id"] == "s1"
    job = queue.get(jid)
    assert job["status"] == "failed" and job["attempts"] == 2 and job["error"]


def test_cancel_and_drop(queue):
    a = queue.enqueue("generate_segment", {}, generation_id="g1", segment_id="s1")
    b = queue.enqueue("generate_segment", {}, generation_id="g1", segment_id="s2")
    other = queue.enqueue("generate_segment", {}, generation_id="g2", segment_id="s3")
    assert queue.drop_queued_for_segment("s1") == 1
    assert queue.get(a)["status"] == "cancelled"
    running = queue.claim("w")  # b is now running and is not touched by cancel
    assert running["id"] == b
    assert queue.cancel_for_generation("g1") == 0
    assert queue.get(b)["status"] == "running"
    assert queue.cancel_for_generation("g2") == 1 and queue.get(other)["status"] == "cancelled"
    assert queue.depth() == 0


def test_enqueue_joins_open_transaction(store, queue):
    try:
        with store.transaction():
            queue.enqueue("generate_segment", {})
            raise RuntimeError
    except RuntimeError:
        pass
    assert queue.depth() == 0


def test_prune_old_finished_jobs(store, queue):
    old = queue.enqueue("generate_segment", {})
    queue.claim("w")
    queue.complete(old)
    store.execute("UPDATE jobs SET finished_at = '2000-01-01T00:00:00+00:00' WHERE id = ?", (old,))
    fresh = queue.enqueue("generate_segment", {})
    assert queue.prune(7) == 1
    assert queue.get(old) is None and queue.get(fresh) is not None
