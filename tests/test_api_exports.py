"""Exports REST API (FR-14, AC-8 through the API)."""

from __future__ import annotations

import io
import json

import pytest
import soundfile as sf

# one sentence per line: script pacing packs sentences that share a line into one segment (FR-14)
THREE = "First sentence here.\nSecond one is a bit longer.\nThird."
MISSING = "01ARZ3NDEKTSV4RRFFQ69G5FAV"


def drain(settings, store, blobs, queue) -> int:
    from voiceloom.worker.runner import Worker

    return Worker(settings, store, blobs, queue, worker_id="w-test").drain()


def create(client, text=THREE, **extra):
    r = client.post("/api/generations", json={"text": text, "voice_id": "fake_a", **extra})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.fixture
def done_gen(client, settings, store, blobs, queue):
    gen = create(client, title="Skerryvore: the lighthouse!", settings={"pause_ms": 300})
    drain(settings, store, blobs, queue)
    return client.get(f"/api/generations/{gen['id']}").json()


def url(gen, fmt: str) -> str:
    return f"/api/generations/{gen['id']}/export/{fmt}"


def test_409_lists_not_ready(client, settings, store, blobs, queue):
    gen = create(client)
    from voiceloom.worker.runner import Worker

    Worker(settings, store, blobs, queue, worker_id="w-test").run_once()  # sentence 1 done, 2 and 3 queued
    r = client.get(url(gen, "wav"))
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "export_not_ready"
    assert [(s["index"], s["status"]) for s in err["details"]["not_ready"]] == [(2, "queued"), (3, "queued")]
    assert [s["segment_id"] for s in err["details"]["not_ready"]] == [s["id"] for s in gen["segments"][1:]]
    assert store.list_exports(gen["id"]) == []


@pytest.mark.parametrize(
    ("fmt", "ctype"),
    [("wav", "audio/wav"), ("mp3", "audio/mpeg"), ("json", "application/json"), ("srt", "application/x-subrip")],
)
def test_all_four_formats_download(client, done_gen, fmt, ctype):
    r = client.get(url(done_gen, fmt))
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(ctype)
    disposition = r.headers["content-disposition"]
    assert disposition.startswith("attachment;") and f'filename="skerryvore-the-lighthouse.{fmt}"' in disposition
    body = r.content
    if fmt == "wav":
        audio, sr = sf.read(io.BytesIO(body))
        expected = sum(s["duration_s"] for s in done_gen["segments"]) + 2 * 0.3
        assert abs(len(audio) / sr - expected) < 0.01
    elif fmt == "mp3":
        assert body[:3] == b"ID3" or body[0] == 0xFF
    elif fmt == "json":
        doc = json.loads(body)
        assert len(json.dumps(doc)) > 0 and "Fake A" in json.dumps(doc)
    else:
        text = body.decode()
        assert text.startswith("1\n00:00:00,000 --> ") and "Third." in text


def test_post_works_like_get(client, done_gen):
    r = client.post(url(done_gen, "srt"))
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-subrip")


def test_cached_until_segment_changes(client, settings, store, blobs, queue, done_gen, monkeypatch):
    from voiceloom.audio import export as builder

    concat_calls = []
    original = builder.concatenate

    def counting(*args, **kwargs):
        concat_calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(builder, "concatenate", counting)
    first = client.get(url(done_gen, "wav"))
    rows = {r["format"]: r for r in store.list_exports(done_gen["id"])}
    second = client.get(url(done_gen, "wav"))
    assert client.get(url(done_gen, "json")).status_code == 200
    assert len(concat_calls) == 1, "the second request should reuse the cached blob"
    assert first.content == second.content
    assert {r["format"]: r for r in store.list_exports(done_gen["id"])} == rows

    sid = done_gen["segments"][1]["id"]
    assert (
        client.patch(f"/api/generations/{done_gen['id']}/segments/{sid}", json={"text": "Changed."}).status_code == 200
    )
    assert store.list_exports(done_gen["id"]) == []
    assert client.get(url(done_gen, "wav")).status_code == 409  # segment 2 is queued again
    drain(settings, store, blobs, queue)
    third = client.get(url(done_gen, "wav"))
    assert third.status_code == 200 and len(concat_calls) == 2
    assert third.content != first.content
    assert "Changed." in client.get(url(done_gen, "srt")).text


def test_unknown_format_422(client, done_gen):
    r = client.get(url(done_gen, "ogg"))
    assert r.status_code == 422 and r.json()["error"]["code"] == "validation_error"


def test_unknown_generation_404_and_bad_id_422(client):
    assert client.get(f"/api/generations/{MISSING}/export/wav").status_code == 404
    assert client.get("/api/generations/nope/export/wav").status_code == 422


def test_filename_falls_back_to_the_id():
    from voiceloom.services.exports import filename_for

    assert filename_for("¡¿", MISSING, "wav") == f"voiceloom-{MISSING.lower()}.wav"
    assert filename_for("Café “Noir” / part 2", MISSING, "mp3") == "cafe-noir-part-2.mp3"
