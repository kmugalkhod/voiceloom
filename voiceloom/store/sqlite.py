"""SQLite MetadataStore: WAL, busy_timeout 5 s, foreign keys, one connection per thread.

transaction() is a re-entrant BEGIN IMMEDIATE context manager. The generation status is derived from its
segment counts inside the same transaction as every segment change, and the matching events are appended
there too.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from voiceloom import events
from voiceloom.events import now_iso
from voiceloom.ids import new_id
from voiceloom.store import Row
from voiceloom.store.schema import apply_schema

PAGE_SIZE = 50
ACTIVE_STATUSES = ("queued", "generating")
_VOICE_FIELDS = {
    "name", "kind", "engine", "engine_voice_id", "language", "status", "sample_blob",
    "artifacts_blob", "transcript", "ref_text", "error", "deleted_at", "seed",
}  # fmt: skip
_GENERATION_FIELDS = {"title", "voice_id", "text", "settings_json", "status"}
_SEGMENT_FIELDS = {
    "idx", "text", "status", "error", "audio_blob", "duration_s", "take", "rev", "brk", "pause_after_ms",
}  # fmt: skip

SegmentInput = str | tuple[str, str | None, int | None]
"""A segment to insert: plain text (legacy, NULL brk/pause) or a piece (text, brk, pause_after_ms)."""


def _piece(seg: SegmentInput) -> tuple[str, str | None, int | None]:
    if isinstance(seg, str):
        return seg, None, None
    text, brk, pause = seg
    return text, brk, (None if pause is None else int(pause))


def derive_status(counts: dict[str, int], current: str | None = None) -> str:
    """Generation status from its segment counts. `cancelled` sticks once set."""
    if current == "cancelled":
        return "cancelled"
    total, done, failed = counts.get("total", 0), counts.get("done", 0), counts.get("failed", 0)
    pending = counts.get("queued", 0) + counts.get("generating", 0)
    if total == 0:
        return current or "queued"
    if counts.get("generating", 0) or (pending and done + failed):
        return "generating"
    if pending:
        return "queued"
    if failed == 0:
        return "done"
    return "failed" if done == 0 else "partial"


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class SqliteMetadataStore:
    def __init__(self, path: str | Path, *, busy_timeout_ms: int = 5000) -> None:
        self.path = str(path)
        self.busy_timeout_ms = busy_timeout_ms
        self._local = threading.local()
        self._all: list[sqlite3.Connection] = []
        self._lock = threading.Lock()

    # -- connections and transactions -------------------------------------------------------------
    @property
    def conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False, timeout=30)
            conn.row_factory = sqlite3.Row
            conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)}")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            conn.execute("PRAGMA synchronous = NORMAL")
            self._local.conn = conn
            self._local.depth = 0
            with self._lock:
                self._all.append(conn)
        return conn

    def init_schema(self) -> None:
        apply_schema(self.conn)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        conn = self.conn
        if self._local.depth:
            self._local.depth += 1
            try:
                yield conn
            finally:
                self._local.depth -= 1
            return
        conn.execute("BEGIN IMMEDIATE")
        self._local.depth = 1
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        else:
            conn.execute("COMMIT")
        finally:
            self._local.depth = 0

    def execute(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> int:
        return self.conn.execute(sql, params).rowcount

    def fetch_one(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> Row | None:
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def fetch_all(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> list[Row]:
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def close(self) -> None:
        with self._lock:
            for conn in self._all:
                with suppress(sqlite3.ProgrammingError):
                    conn.close()
            self._all.clear()
        self._local = threading.local()

    # -- voices -----------------------------------------------------------------------------------
    def insert_voice(self, *, name: str, kind: str, engine: str, id: str | None = None, **fields: Any) -> Row:
        bad = set(fields) - _VOICE_FIELDS
        if bad:
            raise ValueError(f"unknown voice fields {sorted(bad)}")
        row = {"id": id or new_id(), "name": name, "kind": kind, "engine": engine, "created_at": now_iso()}
        row.setdefault("status", "preparing")
        row.update(fields)
        cols = ", ".join(row)
        with self.transaction() as tx:
            tx.execute(f"INSERT INTO voices ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        return self.get_voice(row["id"])  # type: ignore[return-value]

    def get_voice(self, voice_id: str) -> Row | None:
        return self.fetch_one("SELECT * FROM voices WHERE id = ?", (voice_id,))

    def list_voices(self, *, include_deleted: bool = False) -> list[Row]:
        where = "" if include_deleted else "WHERE deleted_at IS NULL"
        return self.fetch_all(f"SELECT * FROM voices {where} ORDER BY created_at DESC, id DESC")

    def update_voice(self, voice_id: str, **fields: Any) -> Row | None:
        bad = set(fields) - _VOICE_FIELDS
        if bad:
            raise ValueError(f"unknown voice fields {sorted(bad)}")
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            with self.transaction() as tx:
                tx.execute(f"UPDATE voices SET {sets} WHERE id = ?", (*fields.values(), voice_id))
        return self.get_voice(voice_id)

    def soft_delete_voice(self, voice_id: str) -> bool:
        with self.transaction() as tx:
            cur = tx.execute(
                "UPDATE voices SET deleted_at = ?, sample_blob = NULL, artifacts_blob = NULL "
                "WHERE id = ? AND deleted_at IS NULL",
                (now_iso(), voice_id),
            )
        return cur.rowcount > 0

    # -- generations ------------------------------------------------------------------------------
    def insert_generation(
        self,
        *,
        text: str,
        voice_id: str,
        segments: list[SegmentInput],
        title: str = "",
        settings: dict[str, Any] | None = None,
        id: str | None = None,
    ) -> tuple[Row, list[Row]]:
        """Insert a generation and its segments (idx 1..N, queued, rev 1) plus the opening events.

        Each segment is plain text or a piece (text, brk, pause_after_ms); plain text stores NULL brk/pause.
        """
        gen_id = id or new_id()
        ts = now_iso()
        with self.transaction() as tx:
            tx.execute(
                "INSERT INTO generations (id, title, voice_id, text, settings_json, status, created_at, "
                "updated_at) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?)",
                (gen_id, title, voice_id, text, json.dumps(settings or {}), ts, ts),
            )
            for i, seg in enumerate(segments, start=1):
                seg_text, brk, pause = _piece(seg)
                self._insert_segment(tx, gen_id, float(i), seg_text, ts, brk=brk, pause_after_ms=pause)
            gen, segs = self.refresh_generation(gen_id, force_event=True)
        return gen, segs

    def _insert_segment(
        self,
        tx: sqlite3.Connection,
        gen_id: str,
        idx: float,
        text: str,
        ts: str,
        *,
        brk: str | None = None,
        pause_after_ms: int | None = None,
    ) -> Row:
        seg_id = new_id()
        tx.execute(
            "INSERT INTO segments (id, generation_id, idx, text, status, take, rev, updated_at, brk, pause_after_ms)"
            " VALUES (?, ?, ?, ?, 'queued', 0, 1, ?, ?, ?)",
            (seg_id, gen_id, idx, text, ts, brk, pause_after_ms),
        )
        seg = self.get_segment(seg_id)
        assert seg is not None
        events.append_event(tx, gen_id, "segment", {**events.segment_payload(seg), "text": seg["text"]})
        return seg

    def insert_segment(
        self,
        generation_id: str,
        text: str,
        *,
        after_id: str | None = None,
        brk: str | None = None,
        pause_after_ms: int | None = None,
    ) -> Row:
        """Insert a segment after `after_id` (or first) with a REAL rank between its neighbours."""
        with self.transaction() as tx:
            segs = self.list_segments(generation_id)
            if after_id is None:
                idx = (segs[0]["idx"] / 2) if segs else 1.0
            else:
                pos = next((i for i, s in enumerate(segs) if s["id"] == after_id), None)
                if pos is None:
                    raise KeyError(after_id)
                nxt = segs[pos + 1]["idx"] if pos + 1 < len(segs) else segs[pos]["idx"] + 2
                idx = (segs[pos]["idx"] + nxt) / 2
            seg = self._insert_segment(tx, generation_id, idx, text, now_iso(), brk=brk, pause_after_ms=pause_after_ms)
            self.refresh_generation(generation_id)
        return seg

    def get_generation(self, generation_id: str) -> Row | None:
        return self.fetch_one("SELECT * FROM generations WHERE id = ?", (generation_id,))

    def update_generation(self, generation_id: str, **fields: Any) -> Row | None:
        bad = set(fields) - _GENERATION_FIELDS
        if bad:
            raise ValueError(f"unknown generation fields {sorted(bad)}")
        with self.transaction() as tx:
            if fields:
                sets = ", ".join(f"{k} = ?" for k in fields)
                tx.execute(
                    f"UPDATE generations SET {sets}, updated_at = ? WHERE id = ?",
                    (*fields.values(), now_iso(), generation_id),
                )
            if "status" in fields:
                counts = self.segment_counts(generation_id)
                events.append_event(
                    tx, generation_id, "generation", events.generation_payload(fields["status"], counts)
                )
        return self.get_generation(generation_id)

    def list_generations(self, *, q: str | None = None, page: int = 1, per_page: int = PAGE_SIZE) -> dict[str, Any]:
        """Newest first, `per_page` per page, `q` matches title or text (LIKE)."""
        page = max(1, int(page))
        where, params = "", []
        if q and q.strip():
            where = "WHERE g.title LIKE ? ESCAPE '\\' OR g.text LIKE ? ESCAPE '\\'"
            params = [_like(q.strip())] * 2
        total = self.fetch_one(f"SELECT COUNT(*) AS n FROM generations g {where}", tuple(params))["n"]  # type: ignore[index]
        items = self.fetch_all(
            "SELECT g.*, "
            "(SELECT COUNT(*) FROM segments s WHERE s.generation_id = g.id) AS segment_count, "
            "(SELECT COALESCE(SUM(s.duration_s), 0) FROM segments s "
            "WHERE s.generation_id = g.id) AS duration_s "
            f"FROM generations g {where} ORDER BY g.created_at DESC, g.id DESC LIMIT ? OFFSET ?",
            (*params, per_page, (page - 1) * per_page),
        )
        return {"items": items, "page": page, "page_size": per_page, "total": total}

    def delete_generation(self, generation_id: str) -> list[str]:
        """Delete the generation (segments and exports cascade; events too). Returns blob keys to remove."""
        with self.transaction() as tx:
            blobs = [
                r["audio_blob"]
                for r in self.fetch_all(
                    "SELECT audio_blob FROM segments WHERE generation_id = ? AND audio_blob IS NOT NULL",
                    (generation_id,),
                )
            ]
            blobs += [
                r["blob"] for r in self.fetch_all("SELECT blob FROM exports WHERE generation_id = ?", (generation_id,))
            ]
            tx.execute("DELETE FROM events WHERE generation_id = ?", (generation_id,))
            tx.execute("DELETE FROM jobs WHERE generation_id = ? AND status = 'queued'", (generation_id,))
            tx.execute("DELETE FROM generations WHERE id = ?", (generation_id,))
        return blobs

    # -- segments ---------------------------------------------------------------------------------
    def get_segment(self, segment_id: str) -> Row | None:
        return self.fetch_one("SELECT * FROM segments WHERE id = ?", (segment_id,))

    def list_segments(self, generation_id: str) -> list[Row]:
        return self.fetch_all("SELECT * FROM segments WHERE generation_id = ? ORDER BY idx, id", (generation_id,))

    def segment_counts(self, generation_id: str) -> dict[str, int]:
        rows = self.fetch_all(
            "SELECT status, COUNT(*) AS n FROM segments WHERE generation_id = ? GROUP BY status",
            (generation_id,),
        )
        counts = {r["status"]: r["n"] for r in rows}
        counts["total"] = sum(r["n"] for r in rows)
        return counts

    def update_segment(self, segment_id: str, *, expect_rev: int | None = None, **fields: Any) -> Row | None:
        """Update a segment, append its event and re-derive the generation status, all in one transaction.

        With expect_rev, nothing changes (and None is returned) unless the segment's rev still matches.
        """
        bad = set(fields) - _SEGMENT_FIELDS
        if bad:
            raise ValueError(f"unknown segment fields {sorted(bad)}")
        with self.transaction() as tx:
            seg = self.get_segment(segment_id)
            if seg is None or (expect_rev is not None and seg["rev"] != expect_rev):
                return None
            sets = ", ".join(f"{k} = ?" for k in fields)
            sql = f"UPDATE segments SET {sets + ', ' if sets else ''}updated_at = ? WHERE id = ?"
            tx.execute(sql, (*fields.values(), now_iso(), segment_id))
            seg = self.get_segment(segment_id)
            assert seg is not None
            payload = events.segment_payload(seg)
            if "text" in fields:
                payload["text"] = seg["text"]  # inserted or edited text travels with the event
            events.append_event(tx, seg["generation_id"], "segment", payload)
            self.refresh_generation(seg["generation_id"])
        return seg

    def delete_segment(self, segment_id: str) -> Row | None:
        with self.transaction() as tx:
            seg = self.get_segment(segment_id)
            if seg is None:
                return None
            tx.execute("DELETE FROM segments WHERE id = ?", (segment_id,))
            events.append_event(
                tx, seg["generation_id"], "segment", {**events.segment_payload(seg), "status": "deleted"}
            )
            self.refresh_generation(seg["generation_id"])
        return seg

    def refresh_generation(self, generation_id: str, *, force_event: bool = False) -> tuple[Row, list[Row]]:
        """Re-derive the generation status from its segments; append a generation event if it changed."""
        with self.transaction() as tx:
            gen = self.get_generation(generation_id)
            if gen is None:
                raise KeyError(generation_id)
            counts = self.segment_counts(generation_id)
            status = derive_status(counts, gen["status"])
            tx.execute(
                "UPDATE generations SET status = ?, updated_at = ? WHERE id = ?",
                (status, now_iso(), generation_id),
            )
            last = self.fetch_one(
                "SELECT payload_json FROM events WHERE generation_id = ? AND type = 'generation' "
                "ORDER BY seq DESC LIMIT 1",
                (generation_id,),
            )
            payload = events.generation_payload(status, counts)
            if force_event or last is None or json.loads(last["payload_json"]) != payload:
                events.append_event(tx, generation_id, "generation", payload)
            return self.get_generation(generation_id), self.list_segments(generation_id)  # type: ignore[return-value]

    # -- events -----------------------------------------------------------------------------------
    def events_after(self, generation_id: str, after_seq: int = 0, limit: int = 1000) -> list[dict[str, Any]]:
        rows = self.fetch_all(
            "SELECT * FROM events WHERE generation_id = ? AND seq > ? ORDER BY seq LIMIT ?",
            (generation_id, after_seq, limit),
        )
        return [events.decode(r) for r in rows]

    def all_events_after(self, after_seq: int, limit: int = 1000) -> list[dict[str, Any]]:
        rows = self.fetch_all("SELECT * FROM events WHERE seq > ? ORDER BY seq LIMIT ?", (after_seq, limit))
        return [events.decode(r) for r in rows]

    def last_event_seq(self, generation_id: str | None = None) -> int:
        if generation_id is None:
            row = self.fetch_one("SELECT COALESCE(MAX(seq), 0) AS s FROM events")
        else:
            row = self.fetch_one(
                "SELECT COALESCE(MAX(seq), 0) AS s FROM events WHERE generation_id = ?", (generation_id,)
            )
        return int(row["s"]) if row else 0

    def prune_events(self, older_than_hours: float) -> int:
        cutoff = (datetime.now(UTC) - timedelta(hours=older_than_hours)).isoformat(timespec="milliseconds")
        with self.transaction() as tx:
            cur = tx.execute(
                "DELETE FROM events WHERE created_at < ? AND generation_id NOT IN "
                "(SELECT id FROM generations WHERE status IN ('queued', 'generating'))",
                (cutoff,),
            )
        return cur.rowcount

    # -- exports ----------------------------------------------------------------------------------
    def upsert_export(self, generation_id: str, fmt: str, blob: str, segments_hash: str) -> Row:
        with self.transaction() as tx:
            tx.execute(
                "INSERT INTO exports (generation_id, format, blob, built_at, segments_hash) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (generation_id, format) DO UPDATE SET blob = excluded.blob, "
                "built_at = excluded.built_at, segments_hash = excluded.segments_hash",
                (generation_id, fmt, blob, now_iso(), segments_hash),
            )
        return self.get_export(generation_id, fmt)  # type: ignore[return-value]

    def get_export(self, generation_id: str, fmt: str) -> Row | None:
        return self.fetch_one("SELECT * FROM exports WHERE generation_id = ? AND format = ?", (generation_id, fmt))

    def list_exports(self, generation_id: str) -> list[Row]:
        return self.fetch_all("SELECT * FROM exports WHERE generation_id = ?", (generation_id,))

    def delete_exports(self, generation_id: str) -> list[str]:
        with self.transaction() as tx:
            keys = [r["blob"] for r in self.list_exports(generation_id)]
            tx.execute("DELETE FROM exports WHERE generation_id = ?", (generation_id,))
        return keys

    # -- worker status ----------------------------------------------------------------------------
    def write_heartbeat(
        self,
        *,
        worker_id: str,
        pid: int,
        state: str,
        loaded_engine: str | None,
        current_job_id: str | None,
        rss_mb: float | None = None,
    ) -> None:
        with self.transaction() as tx:
            tx.execute(
                "INSERT INTO worker_status (singleton, worker_id, pid, last_seen, state, loaded_engine, "
                "current_job_id, rss_mb) VALUES (1, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (singleton) DO UPDATE SET "
                "worker_id = excluded.worker_id, pid = excluded.pid, last_seen = excluded.last_seen, "
                "state = excluded.state, loaded_engine = excluded.loaded_engine, "
                "current_job_id = excluded.current_job_id, rss_mb = excluded.rss_mb",
                (worker_id, pid, now_iso(), state, loaded_engine, current_job_id, rss_mb),
            )

    def worker_status(self) -> Row | None:
        return self.fetch_one("SELECT * FROM worker_status WHERE singleton = 1")
