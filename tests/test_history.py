"""History (FR-15, FR-16, AC-9): list newest first in pages of 50, search, delete."""

from __future__ import annotations

from pathlib import Path


def create(client, text, title=None):
    body = {"text": text, "voice_id": "fake_a"}
    if title:
        body["title"] = title
    r = client.post("/api/generations", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_paginates_50_newest_first(client):
    ids = [create(client, f"Sentence number {i}.", title=f"Gen {i}")["id"] for i in range(60)]
    first = client.get("/api/generations?page=1").json()
    assert first["total"] == 60 and first["page"] == 1 and first["page_size"] == 50
    assert [g["id"] for g in first["items"]] == ids[::-1][:50]
    second = client.get("/api/generations", params={"page": 2}).json()
    assert [g["id"] for g in second["items"]] == ids[::-1][50:]
    row = first["items"][0]
    assert row["title"] == "Gen 59" and row["voice_name"] == "Fake A" and row["segment_count"] == 1
    assert "segments" not in row and row["total_duration_s"] == 0
    assert client.get("/api/generations?page=0").status_code == 422


def test_q_filters_title_and_text(client):
    by_title = create(client, "Nothing to see here.", title="Lighthouse diary")
    by_text = create(client, "The lighthouse keeper wrote every night.", title="Keepers")
    create(client, "Something else entirely.", title="Other")
    found = client.get("/api/generations", params={"q": "lighthouse"}).json()
    assert found["total"] == 2
    assert {g["id"] for g in found["items"]} == {by_title["id"], by_text["id"]}
    assert client.get("/api/generations", params={"q": "100%_"}).json()["total"] == 0  # LIKE wildcards are literal
    assert client.get("/api/generations", params={"q": ""}).json()["total"] == 3


def test_deleted_voice_shows_as_deleted(client, store):
    voice = store.insert_voice(name="Old me", kind="cloned", engine="fake", status="ready")
    gen = client.post("/api/generations", json={"text": "Hi there.", "voice_id": voice["id"]}).json()
    store.soft_delete_voice(voice["id"])
    row = client.get("/api/generations").json()["items"][0]
    assert row["id"] == gen["id"] and row["voice_name"] == "Old me" and row["voice_deleted"] is True


def test_delete_removes_rows_and_blobs(client, settings, store, blobs, queue):
    from voiceloom.worker.runner import Worker

    gen = create(client, "One.\nTwo.\nThree.")  # one per line: script pacing packs a line (FR-14)
    keep = create(client, "Keep me.")
    Worker(settings, store, blobs, queue, worker_id="w-test").drain()
    audio = [s["audio_blob"] for s in store.list_segments(gen["id"])]
    assert len(audio) == 3 and all(blobs.exists(k) for k in audio)
    blobs.put(f"exports/{gen['id']}/narration.wav", b"RIFF")
    store.upsert_export(gen["id"], "wav", f"exports/{gen['id']}/narration.wav", "hash")

    assert client.delete(f"/api/generations/{gen['id']}").status_code == 204
    assert client.get(f"/api/generations/{gen['id']}").status_code == 404
    assert store.list_segments(gen["id"]) == [] and store.list_exports(gen["id"]) == []
    assert store.events_after(gen["id"]) == []
    assert not any(blobs.exists(k) for k in audio)
    assert not (Path(blobs.root) / "segments" / gen["id"]).exists()
    assert not (Path(blobs.root) / "exports" / gen["id"]).exists()
    assert [g["id"] for g in client.get("/api/generations").json()["items"]] == [keep["id"]]
    assert all(blobs.exists(s["audio_blob"]) for s in store.list_segments(keep["id"]))
    assert client.delete(f"/api/generations/{gen['id']}").status_code == 404


def test_delete_while_queued_drops_its_jobs(client, store):
    gen = create(client, "One. Two.")
    client.delete(f"/api/generations/{gen['id']}")
    assert store.fetch_all("SELECT * FROM jobs WHERE status = 'queued'") == []
