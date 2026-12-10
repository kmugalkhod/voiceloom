"""QA for S-2 (T-5/T-6): edge cases of re-prepare / re-pick / reference beyond the developer's tests."""

from __future__ import annotations

import json
import threading

from test_api_voices import _fixture_voice, jobs, run_worker


def test_repick_keeps_the_seed_and_the_sample(client, settings, store, blobs, queue):
    vid = _fixture_voice(store, blobs, seed=4242)["id"]
    sample_before = blobs.get(f"voices/{vid}/sample.wav")
    assert client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 2}).status_code == 202
    run_worker(settings, store, blobs, queue)
    v = store.get_voice(vid)
    assert v["status"] == "ready" and v["seed"] == 4242
    assert json.loads(blobs.get(f"voices/{vid}/ref.json"))["seed"] == 4242
    assert blobs.get(f"voices/{vid}/sample.wav") == sample_before
    ref = client.get(f"/api/voices/{vid}/reference").json()
    assert ref["start_sentence"] == 2 and ref["ref_text"].startswith("Fixture sentence 2.")


def test_repeat_repick_and_prepare_are_idempotent_after_ready(client, settings, store, blobs, queue):
    vid = _fixture_voice(store, blobs)["id"]
    for _ in range(2):
        assert client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 1}).status_code == 202
        run_worker(settings, store, blobs, queue)
        assert client.get(f"/api/voices/{vid}/reference").json()["start_sentence"] == 1
    for _ in range(2):
        assert client.post(f"/api/voices/{vid}/prepare").status_code == 202
        run_worker(settings, store, blobs, queue)
        assert store.get_voice(vid)["status"] == "ready"


def test_concurrent_prepare_enqueues_one_job(client, store, blobs):
    vid = _fixture_voice(store, blobs)["id"]
    codes: list[int] = []
    barrier = threading.Barrier(6)

    def hit():
        barrier.wait()
        codes.append(client.post(f"/api/voices/{vid}/prepare").status_code)

    ts = [threading.Thread(target=hit) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert sorted(codes) == [202] + [409] * 5
    assert len(jobs(store, "prepare_voice")) == 1


def test_deleted_voice_reference_endpoints_404(client, store, blobs):
    vid = _fixture_voice(store, blobs)["id"]
    assert client.delete(f"/api/voices/{vid}").status_code == 204
    assert client.get(f"/api/voices/{vid}/reference").status_code == 404
    assert client.get(f"/api/voices/{vid}/reference/audio").status_code == 404
    assert client.post(f"/api/voices/{vid}/prepare").status_code == 404
    assert client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 0}).status_code == 404


def test_corrupt_transcript_json_is_not_a_500(client, settings, store, blobs, queue):
    vid = _fixture_voice(store, blobs)["id"]
    blobs.put(f"voices/{vid}/transcript.json", b"{not json")
    r = client.get(f"/api/voices/{vid}/reference")
    assert r.status_code == 200 and r.json()["sentences"] is None
    # with no readable sentence list the API cannot range-check; the job transcribes again and re-picks
    assert client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 0}).status_code == 202
    run_worker(settings, store, blobs, queue)
    assert store.get_voice(vid)["status"] == "ready"
    assert json.loads(blobs.get(f"voices/{vid}/transcript.json"))["sentences"]


def test_failed_voice_can_be_prepared_again(client, settings, store, blobs, queue):
    """FR-5: prepare works for a failed voice, and brings it back to ready with the same id and name."""
    vid = _fixture_voice(store, blobs, status="failed")["id"]
    assert client.get(f"/api/voices/{vid}/reference").status_code == 409
    assert client.post(f"/api/voices/{vid}/prepare").status_code == 202
    run_worker(settings, store, blobs, queue)
    v = store.get_voice(vid)
    assert v["status"] == "ready" and v["name"] == "Fixture" and v["error"] is None


def test_out_of_range_repick_on_legacy_voice_keeps_a_ready_voice(client, settings, store, blobs, queue):
    """Fixed by T-17: with no transcript.json the API cannot check the index and answers 202; the job finds it out
    of range and leaves the previously ready voice `ready` with its old reference. Prepare again still works."""
    vid = _fixture_voice(store, blobs, method=None, n=None)["id"]
    r = client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 999})
    assert r.status_code == 202
    run_worker(settings, store, blobs, queue)
    assert store.get_voice(vid)["status"] == "ready"
    assert client.post(f"/api/voices/{vid}/prepare").status_code == 202
    run_worker(settings, store, blobs, queue)
    assert store.get_voice(vid)["status"] == "ready"


def test_out_of_range_repick_on_a_failed_legacy_voice_stays_failed(client, settings, store, blobs, queue):
    """T-17 only protects a voice that was ready: a failed voice with a bad index stays failed, with an error."""
    vid = _fixture_voice(store, blobs, method=None, n=None, status="failed")["id"]
    assert client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 999}).status_code == 202
    run_worker(settings, store, blobs, queue)
    v = store.get_voice(vid)
    assert v["status"] == "failed" and "999" in (v["error"] or "")


def test_bad_repick_keeps_the_old_reference_bytes_and_then_checks_up_front(client, settings, store, blobs, queue):
    vid = _fixture_voice(store, blobs, method=None, n=None)["id"]
    before = (blobs.get(f"voices/{vid}/ref.wav"), blobs.get(f"voices/{vid}/ref.json"))
    assert client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 999}).status_code == 202
    run_worker(settings, store, blobs, queue)
    assert (blobs.get(f"voices/{vid}/ref.wav"), blobs.get(f"voices/{vid}/ref.json")) == before
    assert store.get_voice(vid)["error"] is None
    # transcript.json now exists, so the same bad index is refused before any job is queued
    r = client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 999})
    assert r.status_code == 422
    assert store.get_voice(vid)["status"] == "ready"
