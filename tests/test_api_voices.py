"""Voices REST API (FR-1 to FR-5, AC-1, AC-2, AC-15 upload cap)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fixtures.make_fixtures import make_not_audio, make_tone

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
