"""SQLite DDL for every table and index in the ARCHITECTURE Data section."""

from __future__ import annotations

import sqlite3

SCHEMA = """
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
    deleted_at      TEXT,
    seed            INTEGER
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
    updated_at    TEXT NOT NULL,
    brk           TEXT CHECK (brk IS NULL OR brk IN
                  ('sentence', 'question', 'ellipsis', 'clause', 'line', 'paragraph', 'end')),
    pause_after_ms INTEGER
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


# Columns added after v1: (table, column, type). Existing DBs get them via ALTER TABLE, without the CHECK.
ADDED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("voices", "seed", "INTEGER"),
    ("segments", "brk", "TEXT"),
    ("segments", "pause_after_ms", "INTEGER"),
)


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Add any missing post-v1 columns (idempotent, additive). Returns the columns added as `table.column`."""
    added: list[str] = []
    in_tx = conn.in_transaction
    if not in_tx:
        conn.execute("BEGIN IMMEDIATE")
    try:
        for table, column, ctype in ADDED_COLUMNS:
            existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            if column not in existing:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ctype}")
                added.append(f"{table}.{column}")
    except BaseException:
        if not in_tx:
            conn.execute("ROLLBACK")
        raise
    else:
        if not in_tx:
            conn.execute("COMMIT")
    return added


def apply_schema(conn: sqlite3.Connection) -> None:
    """Create every table and index, then migrate older DBs (idempotent)."""
    conn.executescript(SCHEMA)
    migrate(conn)
