"""QA for S-1 (T-1/T-2/T-3): a real v1 data folder opens through the API across restarts, plus edge cases."""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path

import pytest

from tests.test_migration import V1_DDL
from voiceloom.config import Settings, data_dir
from voiceloom.store.schema import migrate

NEW = {"voices": {"seed"}, "segments": {"brk", "pause_after_ms"}}
TABLES = ("voices", "generations", "segments", "jobs", "events", "worker_status", "exports")


def _cols(conn, table):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _downgrade_to_v1(db: Path) -> None:
    """Rebuild every table with the exact v1 DDL, keeping all rows (minus the post-v1 columns)."""
    src = sqlite3.connect(db)
    rows = {}
    for t in TABLES:
        cols = [c for c in _cols(src, t) if c not in NEW.get(t, set())]
        rows[t] = (cols, src.execute(f"SELECT {', '.join(cols)} FROM {t}").fetchall())
    src.close()
    db.unlink()
    for extra in (db.with_name(db.name + "-wal"), db.with_name(db.name + "-shm")):
        extra.unlink(missing_ok=True)
    conn = sqlite3.connect(db)
    conn.executescript(V1_DDL)
    for t, (cols, data) in rows.items():
        if data:
            conn.executemany(f"INSERT INTO {t} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", data)
    conn.commit()
    for t, new in NEW.items():
        assert not new & set(_cols(conn, t))
    conn.close()


@pytest.fixture
def v1_folder(tmp_path, monkeypatch):
    from scripts.seed import main as seed_main

    for var in ("VOICELOOM_HOST", "VOICELOOM_PORT", "VOICELOOM_ALLOWED_HOSTS", "VOICELOOM_DATA"):
        monkeypatch.delenv(var, raising=False)
    data = tmp_path / "data"
    seed_main(["--data", str(data), "--no-jobs"])
    settings = Settings(data=data, engines="fake", stock_engine="fake", clone_engine="fake")
    _downgrade_to_v1(settings.db_path)
    return settings


def _open_app(settings):
    from fastapi.testclient import TestClient

    from voiceloom.api.app import create_app
    from voiceloom.queue.sqlite import SqliteJobQueue
    from voiceloom.store.blobs import LocalBlobStore
    from voiceloom.store.sqlite import SqliteMetadataStore

    data_dir(settings)
    store = SqliteMetadataStore(settings.db_path)
    store.init_schema()
    app = create_app(settings, store, LocalBlobStore(settings.blobs_dir), SqliteJobQueue(store))
    return store, TestClient(app, base_url="http://127.0.0.1:7860")


def _snapshot(client):
    voices = client.get("/api/voices")
    assert voices.status_code == 200
    cloned = sorted((v["id"], v["name"], v["status"]) for v in voices.json() if v["kind"] == "cloned")
    gens, page = [], 1
    while True:
        r = client.get("/api/generations", params={"page": page})
        assert r.status_code == 200
        body = r.json()
        gens += body["items"]
        if not body.get("next_page") and not body.get("has_more"):
            break
        page += 1
    opened = {}
    for g in gens:
        d = client.get(f"/api/generations/{g['id']}")
        assert d.status_code == 200, d.text
        segs = d.json()["segments"]
        opened[g["id"]] = [(s["id"], s["text"], s["status"]) for s in segs]
        for s in segs:
            if s["status"] == "done":
                a = client.get(f"/api/segments/{s['id']}/audio")
                assert a.status_code == 200 and a.content[:4] == b"RIFF"
    return cloned, opened


def test_v1_data_folder_opens_through_api_and_survives_restart(v1_folder):
    raw = sqlite3.connect(v1_folder.db_path)
    n_voices = raw.execute("SELECT count(*) FROM voices WHERE deleted_at IS NULL").fetchone()[0]
    n_gens = raw.execute("SELECT count(*) FROM generations").fetchone()[0]
    raw.close()
    assert n_voices >= 3 and n_gens >= 6

    results = []
    for _ in range(2):  # start, then restart on the same folder
        store, client = _open_app(v1_folder)
        with client:
            results.append(_snapshot(client))
        store.close()
    (cloned1, gens1), (cloned2, gens2) = results
    assert len(cloned1) == n_voices
    assert len(gens1) == n_gens
    assert all(segs for segs in gens1.values())
    assert results[0] == results[1]

    conn = sqlite3.connect(v1_folder.db_path)
    for t, new in NEW.items():
        assert new <= set(_cols(conn, t))
    assert conn.execute("SELECT count(*) FROM voices WHERE seed IS NOT NULL").fetchone()[0] == 0
    assert (
        conn.execute("SELECT count(*) FROM segments WHERE brk IS NOT NULL OR pause_after_ms IS NOT NULL").fetchone()[0]
        == 0
    )
    conn.close()


def test_concurrent_migrate_on_v1_db(tmp_path):
    """API and worker start together on a v1 DB: both migrate, neither errors, each column added once."""
    db = tmp_path / "v1.db"
    c = sqlite3.connect(db)
    c.executescript(V1_DDL)
    c.close()
    errors, added = [], []
    barrier = threading.Barrier(4)

    def run():
        conn = sqlite3.connect(db, isolation_level=None, timeout=10)
        try:
            barrier.wait()
            added.extend(migrate(conn))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)
        finally:
            conn.close()

    threads = [threading.Thread(target=run) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert sorted(added) == ["segments.brk", "segments.pause_after_ms", "voices.seed"]


def test_insert_generation_mixes_plain_and_pieces(store):
    gen, segs = store.insert_generation(
        text="A. B?", voice_id="fake_a", segments=["A.", ("B?", "question", 450), ("C", None, None)]
    )
    assert [(s["text"], s["brk"], s["pause_after_ms"]) for s in segs] == [
        ("A.", None, None),
        ("B?", "question", 450),
        ("C", None, None),
    ]


def test_insert_generation_rejects_bad_brk_atomically(store):
    with pytest.raises(sqlite3.IntegrityError):
        store.insert_generation(text="A. B.", voice_id="fake_a", segments=[("A.", "sentence", 350), ("B.", "nope", 1)])
    assert store.list_generations()["items"] == []


def test_seed_roundtrip_edge_values(store):
    v = store.insert_voice(name="x", kind="cloned", engine="fake", seed=0)
    assert v["seed"] == 0
    assert store.update_voice(v["id"], seed=2**31 - 1)["seed"] == 2**31 - 1
    assert store.update_voice(v["id"], seed=None)["seed"] is None
    with pytest.raises(ValueError):
        store.update_voice(v["id"], seeds=1)


def test_qwen3_explicit_revision_wins_and_whitespace_is_empty(monkeypatch, caplog):
    for k in ("VOICELOOM_QWEN3_MODEL", "VOICELOOM_QWEN3_REVISION"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("VOICELOOM_QWEN3_REVISION", "abc123")
    assert Settings().resolved_qwen3_revision == "abc123"
    monkeypatch.setenv("VOICELOOM_QWEN3_REVISION", "   ")
    monkeypatch.setenv("VOICELOOM_QWEN3_MODEL", "someone/other-model")
    with caplog.at_level(logging.WARNING):
        assert Settings().resolved_qwen3_revision == "main"
    assert any("other-model" in r.getMessage() for r in caplog.records)


def test_fake_transcriber_words_are_inside_their_segment(tmp_path):
    import numpy as np
    import soundfile as sf

    from voiceloom.engines.fake import FakeTranscriber

    wav = tmp_path / "a.wav"
    sf.write(wav, np.zeros(24000 * 6, dtype=np.float32), 24000)
    res = FakeTranscriber().transcribe(wav, words=True)
    prev = 0.0
    for seg in res.segments:
        assert seg.words
        for w in seg.words:
            assert seg.start_s - 1e-6 <= w.start_s < w.end_s <= seg.end_s + 1e-6
            assert w.start_s >= prev - 1e-6
            prev = w.end_s
        assert " ".join(w.text for w in seg.words) == seg.text
    assert all(s.words == () for s in FakeTranscriber().transcribe(wav).segments)


def test_kokoro_synthesize_accepts_seed_signature():
    import inspect

    from voiceloom.engines.kokoro import KokoroEngine

    p = inspect.signature(KokoroEngine.synthesize).parameters["seed"]
    assert p.kind is inspect.Parameter.KEYWORD_ONLY and p.default is None
