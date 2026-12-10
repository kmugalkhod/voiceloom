"""QA for S-3 (T-7/T-8): seed edges beyond the developer's tests."""

from __future__ import annotations

from test_worker_seed import _generate, _ready_clone, _worker

from voiceloom.engines.fake import FakeEngine
from voiceloom.engines.qwen3tts import lang_code


def test_edit_then_regenerate_keeps_counting_takes(client, settings, store, blobs, queue):
    """Every new take of a row, by edit or by Regenerate, uses seed + take - 1; other rows keep take 1's seed."""
    vid = _ready_clone(store, blobs, queue, settings, seed=2**31 - 1)  # the largest seed a clone can get
    engine = FakeEngine()
    gen = _generate(client, vid, "First one. Second one.\n\nThird one.")
    _worker(settings, store, blobs, queue, engine).drain()
    segs = store.list_segments(gen["id"])
    assert engine.seeds == [2**31 - 1] * len(segs)
    first = segs[0]
    r = client.patch(f"/api/generations/{gen['id']}/segments/{first['id']}", json={"text": "First one, edited."})
    assert r.status_code == 200, r.text
    _worker(settings, store, blobs, queue, engine).drain()
    take = store.get_segment(first["id"])["take"]
    assert engine.seeds[-1] == 2**31 - 1 + take - 1
    r = client.post(f"/api/generations/{gen['id']}/segments/{first['id']}/regenerate")
    assert r.status_code in (200, 202)
    _worker(settings, store, blobs, queue, engine).drain()
    assert store.get_segment(first["id"])["take"] == take + 1
    assert engine.seeds[-1] == 2**31 - 1 + take
    assert store.get_generation(gen["id"])["status"] == "done"


def test_lang_code_odd_inputs():
    assert lang_code("  fr-CA ") == "french"
    assert lang_code("JA") == "japanese"
    assert lang_code("english") == "auto"  # a name, not an ISO code
    assert lang_code("-") == "auto"
