"""Voices REST API (FR-1 to FR-7, AC-1, AC-2, AC-4 to AC-6, AC-15 upload cap)."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
import soundfile as sf
from fixtures.make_fixtures import make_not_audio, make_tone, voice_like

from voiceloom.audio.io import wav_bytes
from voiceloom.services.voices import preview_key, sample_key


def jobs(store, kind: str | None = None) -> list[dict]:
    rows = store.fetch_all("SELECT * FROM jobs ORDER BY created_at, id")
    return [r for r in rows if kind is None or r["kind"] == kind]


def post_clone(client, path: Path | None, *, name="My voice", consent="true", transcript=None):
    data = {"name": name}
    if consent is not None:
        data["consent"] = consent
    if transcript is not None:
        data["transcript"] = transcript
    files = {"file": (path.name, path.read_bytes(), "audio/wav")} if path else None
    return client.post("/api/voices", data=data, files=files)


@pytest.fixture
def ten_s(tmp_path) -> Path:
    return make_tone(tmp_path / "ten.wav", 12.0)


def run_worker(settings, store, blobs, queue) -> int:
    from voiceloom.worker.runner import Worker

    return Worker(settings, store, blobs, queue, worker_id="w-test").drain()


# -- list ------------------------------------------------------------------------------------------------


def test_lists_stock_and_cloned(client, store):
    store.insert_voice(name="Kunal", kind="cloned", engine="fake", status="ready", language="en")
    r = client.get("/api/voices")
    assert r.status_code == 200
    voices = r.json()
    stock = [v for v in voices if v["kind"] == "stock"]
    cloned = [v for v in voices if v["kind"] == "cloned"]
    assert {v["id"] for v in stock} == {"fake_a", "fake_b"}
    assert all(v["status"] == "ready" and v["engine"] == "fake" for v in stock)
    assert [v["name"] for v in cloned] == ["Kunal"]
    assert "sample_blob" not in cloned[0]


def test_deleted_voices_are_not_listed(client, store):
    v = store.insert_voice(name="Gone", kind="cloned", engine="fake", status="ready")
    store.soft_delete_voice(v["id"])
    assert all(x["id"] != v["id"] for x in client.get("/api/voices").json())


# -- clone -----------------------------------------------------------------------------------------------


def test_clone_202_preparing_with_one_prepare_job(client, store, blobs, ten_s):
    r = post_clone(client, ten_s, transcript="Hello there.")
    assert r.status_code == 202, r.text
    voice = r.json()
    assert voice["status"] == "preparing" and voice["kind"] == "cloned" and voice["name"] == "My voice"
    queued = jobs(store, "prepare_voice")
    assert len(queued) == 1 and queued[0]["status"] == "queued"
    assert jobs(store) == queued
    assert f'"voice_id": "{voice["id"]}"' in queued[0]["payload_json"]
    row = store.get_voice(voice["id"])
    assert row["sample_blob"] == sample_key(voice["id"]) and blobs.exists(row["sample_blob"])
    assert row["transcript"] == "Hello there."


def test_clone_202_then_ready(client, settings, store, blobs, queue, ten_s):
    voice = post_clone(client, ten_s).json()
    assert run_worker(settings, store, blobs, queue) == 1
    listed = {v["id"]: v for v in client.get("/api/voices").json()}
    assert listed[voice["id"]]["status"] == "ready"


def test_requires_consent_422(client, store, ten_s):
    for consent in (None, "false", ""):
        r = post_clone(client, ten_s, consent=consent)
        assert r.status_code == 422, consent
        assert r.json()["error"]["code"] == "consent_required"
    assert jobs(store) == [] and store.list_voices() == []


def test_rejects_too_short(client, store, tmp_path):
    r = post_clone(client, make_tone(tmp_path / "short.wav", 1.0))
    assert r.status_code == 422 and r.json()["error"]["code"] == "too_short"
    assert jobs(store) == []


def test_rejects_too_long(client, store, tmp_path):
    r = post_clone(client, make_tone(tmp_path / "long.wav", 120.0, stereo=False))
    assert r.status_code == 422 and r.json()["error"]["code"] == "too_long"


def test_rejects_not_audio(client, store, blobs, tmp_path):
    r = post_clone(client, make_not_audio(tmp_path / "notes.wav"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "not_audio"
    assert store.list_voices() == [] and not any(Path(blobs.root).rglob("*.wav"))


def test_name_is_required(client, ten_s):
    r = post_clone(client, ten_s, name="   ")
    assert r.status_code == 422 and r.json()["error"]["details"] == {"field": "name"}


def test_missing_file_422(client):
    r = client.post("/api/voices", data={"name": "x", "consent": "true"}, files={"other": ("a", b"x", "text/plain")})
    assert r.status_code == 422


def test_upload_over_cap_413(client, settings, store):
    cap = settings.max_upload_mb * 1024 * 1024
    big = b"\0" * (cap + 128 * 1024)
    files = {"file": ("big.wav", big, "audio/wav")}
    r = client.post("/api/voices", data={"name": "Big", "consent": "true"}, files=files)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "payload_too_large"
    assert store.list_voices() == [] and jobs(store) == []


def test_upload_over_cap_413_without_content_length(client, settings):
    """The cap holds while streaming, even when the client declares no length (chunked)."""
    boundary = "vlboundary"
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="consent"\r\n\r\ntrue\r\n'
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="big.wav"\r\n'
        "Content-Type: audio/wav\r\n\r\n"
    ).encode()
    chunk = b"\0" * (1024 * 1024)

    def body():
        yield head
        for _ in range(settings.max_upload_mb + 2):
            yield chunk
        yield f"\r\n--{boundary}--\r\n".encode()

    r = client.post(
        "/api/voices", content=body(), headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
    )
    assert r.status_code == 413


# -- rename / delete -------------------------------------------------------------------------------------


def test_rename(client, store):
    v = store.insert_voice(name="Old", kind="cloned", engine="fake", status="ready")
    r = client.patch(f"/api/voices/{v['id']}", json={"name": "  New name "})
    assert r.status_code == 200 and r.json()["name"] == "New name"
    assert store.get_voice(v["id"])["name"] == "New name"
    assert client.patch(f"/api/voices/{v['id']}", json={"name": ""}).status_code == 422


def test_delete_removes_sample_and_derived_blobs(client, settings, store, blobs, queue, ten_s):
    voice = post_clone(client, ten_s).json()
    run_worker(settings, store, blobs, queue)
    vid = voice["id"]
    blobs.put(preview_key("fake", vid), b"RIFF")
    assert blobs.exists(f"voices/{vid}/ref.wav")

    assert client.delete(f"/api/voices/{vid}").status_code == 204
    assert not any(blobs.exists(k) for k in (sample_key(vid), f"voices/{vid}/ref.wav", f"voices/{vid}/ref.json"))
    assert not blobs.exists(preview_key("fake", vid))
    assert not (Path(blobs.root) / "voices" / vid).exists()
    row = store.get_voice(vid)
    assert row["deleted_at"] and row["sample_blob"] is None
    assert all(v["id"] != vid for v in client.get("/api/voices").json())
    assert client.delete(f"/api/voices/{vid}").status_code == 404


def test_delete_cancels_a_queued_prepare_job(client, store, ten_s):
    vid = post_clone(client, ten_s).json()["id"]
    client.delete(f"/api/voices/{vid}")
    assert [j["status"] for j in jobs(store, "prepare_voice")] == ["cancelled"]


@pytest.mark.parametrize("bad", ["fake_a", "not-a-ulid", "01ARZ3NDEKTSV4RRFFQ69G5FAVX"])
def test_non_ulid_voice_id_422(client, bad):
    assert client.patch(f"/api/voices/{bad}", json={"name": "x"}).status_code == 422
    assert client.delete(f"/api/voices/{bad}").status_code == 422


def test_unknown_voice_404(client):
    vid = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    assert client.patch(f"/api/voices/{vid}", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/voices/{vid}").status_code == 404


# -- preview ---------------------------------------------------------------------------------------------


def test_preview_enqueues_once_then_serves_the_cached_wav(client, settings, store, blobs, queue):
    first = client.get("/api/voices/fake_a/preview")
    second = client.get("/api/voices/fake_a/preview")
    assert first.status_code == 202 and second.status_code == 202
    previews = jobs(store, "preview_voice")
    assert len(previews) == 1

    assert run_worker(settings, store, blobs, queue) == 1
    r = client.get("/api/voices/fake_a/preview")
    assert r.status_code == 200 and r.headers["content-type"] == "audio/wav"
    assert r.content[:4] == b"RIFF"
    assert blobs.exists(preview_key("fake", "fake_a"))
    assert len(jobs(store, "preview_voice")) == 1


def test_failed_preview_is_reported_not_re_enqueued_on_every_poll(client, settings, store, blobs, queue, caplog):
    assert client.get("/api/voices/fake_a/preview").status_code == 202
    failing = settings.model_copy(update={"fake_fail_on_text": "preview"})
    assert run_worker(failing, store, blobs, queue) == 1
    assert [j["status"] for j in jobs(store, "preview_voice")] == ["failed"]

    for _ in range(5):  # the UI keeps polling: each poll gets the failure, none enqueues a new job
        r = client.get("/api/voices/fake_a/preview")
        assert r.status_code == 409
        err = r.json()["error"]
        assert err["code"] == "preview_failed"
        assert err["message"] == "The preview could not be made. Try again in a few minutes."
        assert err["details"] == {"retry_after_s": 300}
        assert "fake failure" not in r.text  # the job error is logged, not sent
    assert "fake failure" in caplog.text
    assert len(jobs(store, "preview_voice")) == 1


def test_failed_preview_is_retried_after_the_cooldown(client, settings, store, blobs, queue):
    client.get("/api/voices/fake_a/preview")
    run_worker(settings.model_copy(update={"fake_fail_on_text": "preview"}), store, blobs, queue)
    store.execute("UPDATE jobs SET finished_at = '2000-01-01T00:00:00+00:00'")
    assert client.get("/api/voices/fake_a/preview").status_code == 202
    assert [j["status"] for j in jobs(store, "preview_voice")] == ["failed", "queued"]


def test_preview_unknown_stock_voice_404(client):
    assert client.get("/api/voices/nobody/preview").status_code == 404


def test_preview_of_a_preparing_clone_409(client, store):
    v = store.insert_voice(name="Soon", kind="cloned", engine="fake", status="preparing")
    r = client.get(f"/api/voices/{v['id']}/preview")
    assert r.status_code == 409 and r.json()["error"]["code"] == "voice_not_ready"


def test_delete_during_preview_leaves_no_preview_blob(client, settings, store, blobs, queue, ten_s, monkeypatch):
    from voiceloom.engines.fake import FakeEngine

    vid = post_clone(client, ten_s, transcript="Hello there.").json()["id"]
    run_worker(settings, store, blobs, queue)
    assert client.get(f"/api/voices/{vid}/preview").status_code == 202
    original = FakeEngine.synthesize

    def synthesize_then_user_deletes(self, *args, **kwargs):
        assert client.delete(f"/api/voices/{vid}").status_code == 204
        return original(self, *args, **kwargs)

    monkeypatch.setattr(FakeEngine, "synthesize", synthesize_then_user_deletes)
    run_worker(settings, store, blobs, queue)
    assert not blobs.exists(preview_key("fake", vid))
    assert not (Path(blobs.root) / "voices" / vid).exists()


# -- clone reference: re-prepare, re-pick, reference and its audio (FR-5 to FR-7, AC-4 to AC-6) -------------
SR = 24000
UNKNOWN = "01ARZ3NDEKTSV4RRFFQ69G5FAV"


def _fixture_voice(store, blobs, *, status="ready", method="sentences", n=6, seconds=60.0, seed=None):
    """A cloned voice with a stored sample, ref.wav, ref.json (v2, or v1 when method is None) and transcript.json
    of `n` sentences ("Fixture sentence i."), laid out every 10 s."""
    v = store.insert_voice(name="Fixture", kind="cloned", engine="fake", language="en", status=status, seed=seed)
    vid = v["id"]
    audio = voice_like(seconds, sr=SR)
    blobs.put(sample_key(vid), wav_bytes(audio, SR))
    blobs.put(f"voices/{vid}/ref.wav", wav_bytes(audio[: 15 * SR], SR))
    meta = {"ref_text": "Fixture sentence 0.", "language": "en", "start_s": 0.0, "end_s": 15.0}
    if method:
        meta |= {"method": method, "start_sentence": 0, "end_sentence": 1, "seed": seed, "version": 2}
    blobs.put(f"voices/{vid}/ref.json", json.dumps(meta).encode())
    if n is not None:
        sentences = [
            {"index": i, "start_s": i * 10.0 + 0.5, "end_s": i * 10.0 + 8.0, "text": f"Fixture sentence {i}."}
            for i in range(n)
        ]
        blobs.put(f"voices/{vid}/transcript.json", json.dumps({"language": "en", "sentences": sentences}).encode())
    return store.update_voice(vid, sample_blob=sample_key(vid), ref_text="Fixture sentence 0.")


def _no_paths(body: str, settings) -> None:
    assert str(settings.data) not in body and "/blobs" not in body and "voices/" not in body


def test_new_clone_has_a_seed(client, store, ten_s):
    vid = post_clone(client, ten_s).json()["id"]
    seed = store.get_voice(vid)["seed"]
    assert isinstance(seed, int) and 0 <= seed < 2**31


def test_voice_shape_has_ref_text_and_reference_outdated(client, store, blobs):
    current = _fixture_voice(store, blobs)
    legacy = _fixture_voice(store, blobs, method=None)
    by_id = {v["id"]: v for v in client.get("/api/voices").json()}
    assert by_id[current["id"]]["ref_text"] == "Fixture sentence 0."
    assert by_id[current["id"]]["reference_outdated"] is False
    assert by_id[legacy["id"]]["reference_outdated"] is True
    assert by_id["fake_a"]["reference_outdated"] is False


def test_prepare_again_legacy_voice(client, settings, store, blobs, queue):
    """AC-4: a voice prepared before this change (ref.json without method, no seed) is re-prepared in place."""
    legacy = _fixture_voice(store, blobs, method=None, n=None)
    vid = legacy["id"]
    gen, _ = store.insert_generation(text="Hello.", voice_id=vid, segments=["Hello."])
    r = client.post(f"/api/voices/{vid}/prepare")
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "preparing" and r.json()["id"] == vid
    assert [j["payload_json"] for j in jobs(store, "prepare_voice")] == [json.dumps({"voice_id": vid})]
    run_worker(settings, store, blobs, queue)
    v = store.get_voice(vid)
    assert v["status"] == "ready" and v["name"] == "Fixture"
    assert v["seed"] is not None and 0 <= v["seed"] < 2**31
    meta = json.loads(blobs.get(f"voices/{vid}/ref.json"))
    assert meta["method"] in ("sentences", "segments") and meta["seed"] == v["seed"]
    assert blobs.exists(f"voices/{vid}/transcript.json")
    out = next(x for x in client.get("/api/voices").json() if x["id"] == vid)
    assert out["reference_outdated"] is False
    assert client.get(f"/api/generations/{gen['id']}").status_code == 200


def test_prepare_again_deletes_the_stale_transcript(client, store, blobs):
    vid = _fixture_voice(store, blobs)["id"]
    assert client.post(f"/api/voices/{vid}/prepare").status_code == 202
    assert not blobs.exists(f"voices/{vid}/transcript.json")


def test_prepare_again_while_preparing_409(client, store, blobs):
    vid = _fixture_voice(store, blobs, status="preparing")["id"]
    r = client.post(f"/api/voices/{vid}/prepare")
    assert r.status_code == 409 and r.json()["error"]["code"] == "voice_busy"
    assert jobs(store, "prepare_voice") == []


def test_prepare_again_without_sample_409(client, store, blobs):
    v = store.insert_voice(name="NoSample", kind="cloned", engine="fake", status="failed")
    r = client.post(f"/api/voices/{v['id']}/prepare")
    assert r.status_code == 409 and r.json()["error"]["code"] == "no_sample"


def test_get_reference_shape(client, settings, store, blobs):
    vid = _fixture_voice(store, blobs)["id"]
    r = client.get(f"/api/voices/{vid}/reference")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"ref_text", "start_s", "end_s", "method", "start_sentence", "end_sentence", "sentences"}
    assert body["method"] == "sentences" and body["start_sentence"] == 0
    assert [s["index"] for s in body["sentences"]] == list(range(6))
    assert set(body["sentences"][0]) == {"index", "start_s", "end_s", "text"}
    _no_paths(r.text, settings)


def test_get_reference_without_transcript_has_null_sentences(client, store, blobs):
    vid = _fixture_voice(store, blobs, method=None, n=None)["id"]
    body = client.get(f"/api/voices/{vid}/reference").json()
    assert body["sentences"] is None and body["method"] is None and body["ref_text"] == "Fixture sentence 0."


def test_set_reference_start_reuses_transcript(client, settings, store, blobs, queue):
    """AC-5: picking start sentence 3 re-cuts the window there without transcribing again."""
    vid = _fixture_voice(store, blobs)["id"]
    r = client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 3})
    assert r.status_code == 202, r.text
    assert r.json()["status"] == "preparing"
    payload = json.loads(jobs(store, "prepare_voice")[0]["payload_json"])
    assert payload == {"voice_id": vid, "start_sentence": 3, "previous_status": "ready"}
    run_worker(settings, store, blobs, queue)
    assert store.get_voice(vid)["status"] == "ready"
    body = client.get(f"/api/voices/{vid}/reference").json()
    assert body["start_sentence"] == 3 and body["method"] == "sentences"
    assert body["ref_text"].startswith("Fixture sentence 3.")  # the fixture transcript was reused, not re-heard
    assert [s["text"] for s in body["sentences"]][3] == "Fixture sentence 3."
    assert 30.0 <= body["start_s"] <= 30.5 and body["end_s"] - body["start_s"] <= settings.clone_ref_max_s


@pytest.mark.parametrize("index", [6, 999, -1])
def test_set_reference_start_out_of_range_422(client, store, blobs, index):
    vid = _fixture_voice(store, blobs)["id"]
    r = client.post(f"/api/voices/{vid}/reference", json={"start_sentence": index})
    assert r.status_code == 422
    assert jobs(store, "prepare_voice") == []


@pytest.mark.parametrize("body", [{}, {"start_sentence": "2"}, {"start_sentence": 1.5}])
def test_set_reference_start_bad_body_422(client, store, blobs, body):
    vid = _fixture_voice(store, blobs)["id"]
    assert client.post(f"/api/voices/{vid}/reference", json=body).status_code == 422


def test_set_reference_start_while_preparing_409(client, store, blobs):
    vid = _fixture_voice(store, blobs, status="preparing")["id"]
    assert client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 1}).status_code == 409


def test_reference_audio_length(client, settings, store, blobs, queue):
    """AC-6: the reference WAV lasts end_s - start_s (within one frame)."""
    vid = _fixture_voice(store, blobs)["id"]
    client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 1})
    run_worker(settings, store, blobs, queue)
    ref = client.get(f"/api/voices/{vid}/reference").json()
    r = client.get(f"/api/voices/{vid}/reference/audio")
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/wav" and r.headers["cache-control"] == "no-store"
    info = sf.info(io.BytesIO(r.content))
    assert abs(info.frames - (ref["end_s"] - ref["start_s"]) * info.samplerate) <= 1


@pytest.mark.parametrize("path", ["reference", "reference/audio"])
def test_reference_stock_404(client, store, blobs, path):
    assert client.get(f"/api/voices/fake_a/{path}").status_code == 404
    assert client.get(f"/api/voices/{UNKNOWN}/{path}").status_code == 404
    gone = _fixture_voice(store, blobs)["id"]
    client.delete(f"/api/voices/{gone}")
    assert client.get(f"/api/voices/{gone}/{path}").status_code == 404


@pytest.mark.parametrize("bad", ["fake_a", "not-a-ulid", "../../etc"])
def test_reference_writes_reject_non_ulid(client, bad):
    assert client.post(f"/api/voices/{bad}/prepare").status_code in (404, 422)
    assert client.post(f"/api/voices/{bad}/reference", json={"start_sentence": 0}).status_code in (404, 422)


@pytest.mark.parametrize("path", ["reference", "reference/audio"])
def test_reference_not_ready_409(client, store, blobs, path):
    vid = _fixture_voice(store, blobs, status="preparing")["id"]
    r = client.get(f"/api/voices/{vid}/{path}")
    assert r.status_code == 409 and r.json()["error"]["code"] == "voice_not_ready"


def test_reference_responses_never_contain_paths(client, settings, store, blobs):
    vid = _fixture_voice(store, blobs)["id"]
    for r in (
        client.get(f"/api/voices/{vid}/reference"),
        client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 2}),
        client.post(f"/api/voices/{vid}/prepare"),
        client.get("/api/voices"),
    ):
        _no_paths(r.text, settings)


def test_reference_write_from_another_origin_is_rejected(client, store, blobs):
    vid = _fixture_voice(store, blobs)["id"]
    r = client.post(f"/api/voices/{vid}/prepare", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert store.get_voice(vid)["status"] == "ready"


@pytest.mark.parametrize("index", [999, 6])
def test_out_of_range_repick_without_transcript_keeps_the_voice_ready(client, settings, store, blobs, queue, index):
    """T-17: with no transcript.json the API cannot range-check (202). The job transcribes, finds the index out of
    range and leaves the ready voice ready with its old reference; the next bad pick is then refused up front."""
    vid = _fixture_voice(store, blobs, method=None, n=None)["id"]
    old_ref = blobs.get(f"voices/{vid}/ref.json")
    old_wav = blobs.get(f"voices/{vid}/ref.wav")
    r = client.post(f"/api/voices/{vid}/reference", json={"start_sentence": index})
    assert r.status_code == 202
    run_worker(settings, store, blobs, queue)
    v = store.get_voice(vid)
    assert v["status"] == "ready" and v["error"] is None and v["ref_text"] == "Fixture sentence 0."
    assert blobs.get(f"voices/{vid}/ref.json") == old_ref and blobs.get(f"voices/{vid}/ref.wav") == old_wav
    assert jobs(store, "prepare_voice")[-1]["status"] == "failed"
    count = len(client.get(f"/api/voices/{vid}/reference").json()["sentences"])
    assert count > 0  # the job's transcription is kept, so the index can be checked now
    again = client.post(f"/api/voices/{vid}/reference", json={"start_sentence": count})
    assert again.status_code == 422
    ok = client.post(f"/api/voices/{vid}/reference", json={"start_sentence": count - 1})
    assert ok.status_code == 202
    run_worker(settings, store, blobs, queue)
    assert client.get(f"/api/voices/{vid}/reference").json()["start_sentence"] == count - 1


def test_bad_repick_on_a_failed_voice_stays_failed(client, settings, store, blobs, queue):
    vid = _fixture_voice(store, blobs, status="failed", method=None, n=None)["id"]
    assert client.post(f"/api/voices/{vid}/reference", json={"start_sentence": 999}).status_code == 202
    run_worker(settings, store, blobs, queue)
    v = store.get_voice(vid)
    assert v["status"] == "failed" and "999" in v["error"]
