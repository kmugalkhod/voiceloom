"""Additive migration: a v1 database gains the new columns and keeps every row (NFR-3)."""

from __future__ import annotations

import sqlite3

import pytest

from voiceloom.store.schema import apply_schema, migrate
from voiceloom.store.sqlite import SqliteMetadataStore

# The exact v1 DDL, as shipped before clone-quality-pacing. Do not edit.
V1_DDL = """
CREATE TABLE IF NOT EXISTS voices (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    kind            TEXT NOT NULL CHECK (kind IN ('stock', 'cloned')),
    engine          TEXT NOT NULL,
    engine_voice_id TEXT,
    language        TEXT,
    status          TEXT NOT NULL DEFAULT 'preparing'
                    CHECK (status IN ('preparing', 'ready', 'failed')),
    sample_blob     TEXT,
    artifacts_blob  TEXT,
    transcript      TEXT,
    ref_text        TEXT,
    error           TEXT,
    created_at      TEXT NOT NULL,
    deleted_at      TEXT
);

CREATE TABLE IF NOT EXISTS generations (
    id            TEXT PRIMARY KEY,
    title         TEXT NOT NULL DEFAULT '',
    voice_id      TEXT NOT NULL,
    text          TEXT NOT NULL,
    settings_json TEXT NOT NULL DEFAULT '{}',
    status        TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    id            TEXT PRIMARY KEY,
    generation_id TEXT NOT NULL REFERENCES generations(id) ON DELETE CASCADE,
    idx           REAL NOT NULL,
    text          TEXT NOT NULL,
    status        TEXT NOT NULL,
    error         TEXT,
    audio_blob    TEXT,
    duration_s    REAL,
    take          INTEGER NOT NULL DEFAULT 0,
    rev           INTEGER NOT NULL DEFAULT 0,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id            TEXT PRIMARY KEY,
    kind          TEXT NOT NULL,
    payload_json  TEXT NOT NULL DEFAULT '{}',
    status        TEXT NOT NULL DEFAULT 'queued'
                  CHECK (status IN ('queued', 'running', 'done', 'failed', 'cancelled')),
    attempts      INTEGER NOT NULL DEFAULT 0,
    priority      INTEGER NOT NULL DEFAULT 0,
    engine        TEXT,
    generation_id TEXT,
    segment_id    TEXT,
    created_at    TEXT NOT NULL,
    started_at    TEXT,
    finished_at   TEXT,
    error         TEXT,
    worker_id     TEXT
);

CREATE TABLE IF NOT EXISTS events (
    seq           INTEGER PRIMARY KEY AUTOINCREMENT,
    generation_id TEXT NOT NULL,
    type          TEXT NOT NULL CHECK (type IN ('segment', 'generation')),
    payload_json  TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS worker_status (
    singleton      INTEGER PRIMARY KEY CHECK (singleton = 1),
    worker_id      TEXT NOT NULL,
    pid            INTEGER,
    last_seen      TEXT NOT NULL,
    state          TEXT NOT NULL DEFAULT 'idle'
                   CHECK (state IN ('idle', 'downloading', 'loading', 'generating')),
    loaded_engine  TEXT,
    current_job_id TEXT,
    rss_mb         REAL
);

CREATE TABLE IF NOT EXISTS exports (
    generation_id  TEXT NOT NULL REFERENCES generations(id) ON DELETE CASCADE,
    format         TEXT NOT NULL CHECK (format IN ('wav', 'mp3', 'json', 'srt')),
    blob           TEXT NOT NULL,
    built_at       TEXT NOT NULL,
    segments_hash  TEXT NOT NULL,
    PRIMARY KEY (generation_id, format)
);

CREATE INDEX IF NOT EXISTS ix_jobs_status_priority ON jobs (status, priority, created_at);
CREATE INDEX IF NOT EXISTS ix_jobs_generation_status ON jobs (generation_id, status);
CREATE INDEX IF NOT EXISTS ix_segments_generation_idx ON segments (generation_id, idx);
CREATE INDEX IF NOT EXISTS ix_events_generation_seq ON events (generation_id, seq);
CREATE INDEX IF NOT EXISTS ix_generations_created ON generations (created_at DESC);
CREATE INDEX IF NOT EXISTS ix_voices_kind_deleted ON voices (kind, deleted_at);
"""

NEW_COLUMNS = {"voices": ["seed"], "segments": ["brk", "pause_after_ms"]}


def _columns(conn, table):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _snapshot(conn):
    out = {}
    for table in ("voices", "generations", "segments", "jobs", "events", "exports"):
        cols = [c for c in _columns(conn, table) if c not in NEW_COLUMNS.get(table, [])]
        out[table] = conn.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY rowid").fetchall()
    return out


@pytest.fixture
def v1_db(tmp_path):
    path = tmp_path / "v1.db"
    conn = sqlite3.connect(path)
    conn.executescript(V1_DDL)
    ts = "2026-01-01T00:00:00.000+00:00"
    conn.executescript(f"""
        INSERT INTO voices (id, name, kind, engine, engine_voice_id, status, sample_blob, ref_text, created_at)
            VALUES ('v1', 'Stock', 'stock', 'kokoro', 'af_heart', 'ready', NULL, NULL, '{ts}'),
                   ('v2', 'Mine', 'cloned', 'qwen3', NULL, 'ready', 'voices/v2/sample.wav', 'hello', '{ts}');
        INSERT INTO generations (id, title, voice_id, text, settings_json, status, created_at, updated_at)
            VALUES ('g1', 'T', 'v1', 'One. Two.', '{{"pause_ms": 300}}', 'done', '{ts}', '{ts}');
        INSERT INTO segments (id, generation_id, idx, text, status, audio_blob, duration_s, take, rev, updated_at)
            VALUES ('s1', 'g1', 1.0, 'One.', 'done', 'gen/g1/s1.wav', 1.2, 1, 2, '{ts}'),
                   ('s2', 'g1', 2.0, 'Two.', 'done', 'gen/g1/s2.wav', 0.8, 1, 2, '{ts}');
        INSERT INTO jobs (id, kind, status, generation_id, segment_id, created_at)
            VALUES ('j1', 'segment', 'done', 'g1', 's1', '{ts}');
        INSERT INTO events (generation_id, type, payload_json, created_at)
            VALUES ('g1', 'generation', '{{"status": "done"}}', '{ts}');
        INSERT INTO exports (generation_id, format, blob, built_at, segments_hash)
            VALUES ('g1', 'wav', 'exports/g1.wav', '{ts}', 'abc');
    """)
    conn.commit()
    conn.close()
    return path


def test_v1_db_migrates_twice_with_rows_intact(v1_db):
    conn = sqlite3.connect(v1_db, isolation_level=None)
    before = _snapshot(conn)
    assert "seed" not in _columns(conn, "voices")

    assert sorted(migrate(conn)) == ["segments.brk", "segments.pause_after_ms", "voices.seed"]
    assert migrate(conn) == []  # second run is a no-op
    apply_schema(conn)  # and the full apply path on top is too

    for table, cols in NEW_COLUMNS.items():
        assert set(cols) <= set(_columns(conn, table))
    assert _snapshot(conn) == before
    assert conn.execute("SELECT seed FROM voices").fetchall() == [(None,), (None,)]
    assert conn.execute("SELECT brk, pause_after_ms FROM segments").fetchall() == [(None, None), (None, None)]
    conn.close()


def test_store_opens_v1_db_and_lists_rows(v1_db):
    for _ in range(2):  # "restart": a fresh store each time
        store = SqliteMetadataStore(v1_db)
        store.init_schema()
        assert {v["id"] for v in store.list_voices()} == {"v1", "v2"}
        assert [g["id"] for g in store.list_generations()["items"]] == ["g1"]
        segs = store.list_segments("g1")
        rows = [(s["text"], s["brk"], s["pause_after_ms"]) for s in segs]
        assert rows == [("One.", None, None), ("Two.", None, None)]
        assert store.get_voice("v2")["seed"] is None
        store.close()


def test_migrated_db_accepts_new_values(v1_db):
    store = SqliteMetadataStore(v1_db)
    store.init_schema()
    store.update_voice("v2", seed=42)
    seg = store.insert_segment("g1", "Three.", after_id="s2", brk="paragraph", pause_after_ms=900)
    assert store.get_voice("v2")["seed"] == 42
    assert (seg["brk"], seg["pause_after_ms"]) == ("paragraph", 900)
    store.close()


def test_migrate_rolls_back_on_error(v1_db):
    conn = sqlite3.connect(v1_db, isolation_level=None)
    conn.execute("DROP TABLE segments")
    with pytest.raises(sqlite3.OperationalError):
        migrate(conn)
    assert not conn.in_transaction
    assert "seed" not in _columns(conn, "voices")  # the voices ALTER was rolled back too
    conn.close()


def test_fresh_schema_checks_brk(store):
    gen, _ = store.insert_generation(text="A.", voice_id="af_heart", segments=["A."])
    with pytest.raises(sqlite3.IntegrityError):
        store.insert_segment(gen["id"], "B.", brk="bogus")
