"""QA (story S-2, T-8): adversarial and edge cases for the voices REST API beyond the developer's tests."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from fixtures.make_fixtures import make_tone

from voiceloom.services.voices import sample_key


def _clone(client, path: Path, **extra) -> dict:
    data = {"name": "QA voice", "consent": "true", **extra}
    r = client.post("/api/voices", data=data, files={"file": (path.name, path.read_bytes(), "audio/wav")})
    assert r.status_code == 202, r.text
    return r.json()


@pytest.fixture
def ten_s(tmp_path) -> Path:
    return make_tone(tmp_path / "ten.wav", 12.0)


def _drain(settings, store, blobs, queue) -> int:
    from voiceloom.worker.runner import Worker

    return Worker(settings, store, blobs, queue, worker_id="w-qa").drain()


def _voice_blobs(blobs, voice_id: str) -> list[Path]:
    root = Path(blobs.root) / "voices" / voice_id
    return [p for p in root.rglob("*") if p.is_file()] if root.exists() else []


# -- repeat / deleted ------------------------------------------------------------------------------------


def test_delete_twice_then_rename_and_preview_are_404(client, ten_s):
    v = _clone(client, ten_s)
    assert client.delete(f"/api/voices/{v['id']}").status_code == 204
    assert client.delete(f"/api/voices/{v['id']}").status_code == 404
    assert client.patch(f"/api/voices/{v['id']}", json={"name": "x"}).status_code == 404
    assert client.get(f"/api/voices/{v['id']}/preview").status_code == 404
    assert all(x["id"] != v["id"] for x in client.get("/api/voices").json())


def test_stock_voice_cannot_be_renamed_or_deleted(client):
    assert client.patch("/api/voices/fake_a", json={"name": "x"}).status_code == 422
    assert client.delete("/api/voices/fake_a").status_code == 422
    assert any(v["id"] == "fake_a" for v in client.get("/api/voices").json())


# -- bad input -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("body", [{}, {"name": ""}, {"name": "   "}, {"name": "x" * 81}, {"name": 5}, {"name": None}])
def test_rename_rejects_bad_names_with_422(client, ten_s, body):
    v = _clone(client, ten_s)
    r = client.patch(f"/api/voices/{v['id']}", json=body)
    assert r.status_code == 422, (body, r.text)
    assert client.get("/api/voices").json()[-1]["name"] == "QA voice"


def test_rename_trims_and_keeps_unicode_and_markup_as_text(client, ten_s):
    v = _clone(client, ten_s)
    r = client.patch(f"/api/voices/{v['id']}", json={"name": "  Ünïcode <b>voice</b> 🎙  "})
    assert r.status_code == 200
    assert r.json()["name"] == "Ünïcode <b>voice</b> 🎙"


def test_transcript_over_limit_422_and_nothing_stored(client, store, ten_s):
    r = client.post("/api/voices", data={"name": "n", "consent": "true", "transcript": "a" * 2001},
                    files={"file": ("t.wav", ten_s.read_bytes(), "audio/wav")})
    assert r.status_code == 422 and r.json()["error"]["details"] == {"field": "transcript"}
    assert store.list_voices() == []


def test_two_files_is_a_client_error_not_500(client, ten_s):
    body = ten_s.read_bytes()
    r = client.post("/api/voices", data={"name": "n", "consent": "true"},
                    files=[("file", ("a.wav", body, "audio/wav")), ("file", ("b.wav", body, "audio/wav"))])
    assert 400 <= r.status_code < 500, r.status_code


@pytest.mark.parametrize("vid", ["fake:../../etc/passwd", "..%2F..%2Fx", "fake:", ":fake_a", "nope:fake_a"])
def test_preview_rejects_unknown_and_traversal_ids(client, blobs, vid):
    r = client.get(f"/api/voices/{vid}/preview")
    assert r.status_code in (404, 422), (vid, r.status_code)
    assert not (Path(blobs.root).parent / "etc").exists()


# -- concurrency / persistence ---------------------------------------------------------------------------


def test_concurrent_previews_enqueue_one_job(app, store):
    results: list[int] = []

    def hit() -> None:
        with TestClient(app, base_url="http://127.0.0.1:7860") as c:
            results.append(c.get("/api/voices/fake_a/preview").status_code)

    threads = [threading.Thread(target=hit) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == [202] * 8
    rows = store.fetch_all("SELECT id FROM jobs WHERE kind = 'preview_voice'")
    assert len(rows) == 1


def test_cloned_voice_survives_an_api_restart(settings, client, store, blobs, queue, ten_s):
    from voiceloom.api.app import create_app
    from voiceloom.queue.sqlite import SqliteJobQueue
    from voiceloom.store.sqlite import SqliteMetadataStore

    v = _clone(client, ten_s)
    _drain(settings, store, blobs, queue)
    store2 = SqliteMetadataStore(settings.db_path)
    try:
        app2 = create_app(settings, store2, blobs, SqliteJobQueue(store2))
        with TestClient(app2, base_url="http://127.0.0.1:7860") as c2:
            listed = {x["id"]: x for x in c2.get("/api/voices").json()}
        assert listed[v["id"]]["status"] == "ready" and listed[v["id"]]["name"] == "QA voice"
        assert blobs.exists(sample_key(v["id"]))
    finally:
        store2.close()


# -- delete while the worker is preparing the voice -------------------------------------------------------


def test_delete_during_prepare_leaves_no_blobs(client, settings, store, blobs, queue, ten_s, monkeypatch):
    """A user deletes a voice while prepare_voice is running (no transcript, so the worker transcribes first).

    Delete must still leave no sample or derived blobs behind (T-8: "Delete removes the sample and derived blobs").
    """
    from voiceloom.engines.fake import FakeTranscriber

    v = _clone(client, ten_s)  # no transcript: prepare_voice calls the transcriber
    original = FakeTranscriber.transcribe

    def transcribe_then_user_deletes(self, *args, **kwargs):
        assert client.delete(f"/api/voices/{v['id']}").status_code == 204
        return original(self, *args, **kwargs)

    monkeypatch.setattr(FakeTranscriber, "transcribe", transcribe_then_user_deletes)
    _drain(settings, store, blobs, queue)
    assert all(x["id"] != v["id"] for x in client.get("/api/voices").json())
    assert _voice_blobs(blobs, v["id"]) == [], "blobs written after the voice was deleted"


def test_delete_during_engine_prepare_with_transcript_leaves_no_blobs(
    client, settings, store, blobs, queue, ten_s, monkeypatch
):
    """Same race, later in the job: the user deletes after ref.wav is written, while the reference is checked
    (transcript given). The check replaced the engine's prepare_voice, which no longer runs (no TTS load)."""
    from voiceloom.worker import handlers

    v = _clone(client, ten_s, transcript="Hello there, this is my voice.")
    original = handlers._check_reference

    def check_then_user_deletes(*args, **kwargs):
        assert client.delete(f"/api/voices/{v['id']}").status_code == 204
        return original(*args, **kwargs)

    monkeypatch.setattr(handlers, "_check_reference", check_then_user_deletes)
    _drain(settings, store, blobs, queue)
    assert _voice_blobs(blobs, v["id"]) == []
    row = store.get_voice(v["id"])
    assert row["deleted_at"] and row["status"] != "ready"
    assert all(x["id"] != v["id"] for x in client.get("/api/voices").json())
