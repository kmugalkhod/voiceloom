"""Worker seeds (FR-11, AC-8): a cloned voice synthesises take n with seed + n - 1; preview uses the seed as is;
stock voices get no seed."""

from __future__ import annotations

from fixtures.make_fixtures import voice_like

from voiceloom.audio.io import wav_bytes
from voiceloom.engines.fake import FakeEngine
from voiceloom.queue import PRIORITY_VOICE
from voiceloom.worker.handlers import take_seed
from voiceloom.worker.manager import EngineManager
from voiceloom.worker.runner import Worker


def _worker(settings, store, blobs, queue, engine):
    manager = EngineManager(settings, engine_factory=lambda name: engine)
    return Worker(settings, store, blobs, queue, manager=manager, worker_id="w-seed")


def _ready_clone(store, blobs, queue, settings, seed):
    """A cloned voice prepared by the real prepare_voice handler (fake engine and transcriber)."""
    voice = store.insert_voice(name="Me", kind="cloned", engine="fake", language="en", seed=seed)
    key = f"voices/{voice['id']}/sample.wav"
    blobs.put(key, wav_bytes(voice_like(30.0, sr=24000), 24000))
    store.update_voice(voice["id"], sample_blob=key)
    queue.enqueue("prepare_voice", {"voice_id": voice["id"]}, priority=PRIORITY_VOICE)
    _worker(settings, store, blobs, queue, FakeEngine()).drain()
    assert store.get_voice(voice["id"])["status"] == "ready"
    return voice["id"]


def _generate(client, voice_id, text="One sentence here."):
    r = client.post("/api/generations", json={"text": text, "voice_id": voice_id})
    assert r.status_code in (200, 201, 202), r.text
    return r.json()


def test_take_seed():
    assert take_seed(100, 1) == 100 and take_seed(100, 2) == 101 and take_seed(100, 5) == 104
    assert take_seed(None, 3) is None


def test_seed_plus_take(client, settings, store, blobs, queue):
    vid = _ready_clone(store, blobs, queue, settings, seed=4242)
    engine = FakeEngine()
    gen = _generate(client, vid)
    _worker(settings, store, blobs, queue, engine).drain()
    seg = store.list_segments(gen["id"])[0]
    assert seg["take"] == 1 and engine.seeds == [4242]

    r = client.post(f"/api/generations/{gen['id']}/segments/{seg['id']}/regenerate")
    assert r.status_code in (200, 202), r.text
    _worker(settings, store, blobs, queue, engine).drain()
    seg = store.get_segment(seg["id"])
    assert seg["take"] == 2 and seg["status"] == "done"
    assert engine.seeds == [4242, 4243] and engine.last_seed == 4243
    assert store.get_generation(gen["id"])["status"] == "done"


def test_clone_without_seed_synthesises_with_none(client, settings, store, blobs, queue):
    vid = _ready_clone(store, blobs, queue, settings, seed=None)
    store.execute("UPDATE voices SET seed = NULL WHERE id = ?", (vid,))  # a clone from before seeds
    engine = FakeEngine()
    _generate(client, vid)
    _worker(settings, store, blobs, queue, engine).drain()
    assert engine.seeds == [None]


def test_preview_uses_the_voice_seed_as_is(settings, store, blobs, queue):
    vid = _ready_clone(store, blobs, queue, settings, seed=77)
    engine = FakeEngine()
    queue.enqueue("preview_voice", {"voice_id": vid, "engine": "fake"}, priority=PRIORITY_VOICE)
    _worker(settings, store, blobs, queue, engine).drain()
    assert engine.seeds == [77]


def test_stock_voices_get_no_seed(client, settings, store, blobs, queue):
    engine = FakeEngine()
    gen = _generate(client, "fake_a", "First one. Second one.")
    queue.enqueue("preview_voice", {"voice_id": "fake_a", "engine": "fake"}, priority=PRIORITY_VOICE)
    _worker(settings, store, blobs, queue, engine).drain()
    assert engine.seeds and all(s is None for s in engine.seeds)
    assert store.get_generation(gen["id"])["status"] == "done"
