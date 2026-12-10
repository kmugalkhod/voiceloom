"""SQLite job queue (ADR-0004): BEGIN IMMEDIATE + UPDATE ... RETURNING makes claims atomic."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from voiceloom.events import now_iso
from voiceloom.ids import new_id
from voiceloom.queue import PRIORITY_BULK, Job
from voiceloom.store.sqlite import SqliteMetadataStore


def _decode(row: dict[str, Any] | None) -> Job | None:
    if row is None:
        return None
    job = dict(row)
    job["payload"] = json.loads(job.get("payload_json") or "{}")
    return job


class SqliteJobQueue:
    def __init__(self, store: SqliteMetadataStore) -> None:
        self.store = store

    def enqueue(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        priority: int = PRIORITY_BULK,
        engine: str | None = None,
        generation_id: str | None = None,
        segment_id: str | None = None,
    ) -> str:
        job_id = new_id()
        with self.store.transaction() as tx:
            tx.execute(
                "INSERT INTO jobs (id, kind, payload_json, status, attempts, priority, engine, generation_id, "
                "segment_id, created_at) VALUES (?, ?, ?, 'queued', 0, ?, ?, ?, ?, ?)",
                (job_id, kind, json.dumps(payload), priority, engine, generation_id, segment_id, now_iso()),
            )
        return job_id

    def get(self, job_id: str) -> Job | None:
        return _decode(self.store.fetch_one("SELECT * FROM jobs WHERE id = ?", (job_id,)))

    def claim(self, worker_id: str, loaded_engine: str | None = None) -> Job | None:
        with self.store.transaction() as tx:
            row = tx.execute(
                "UPDATE jobs SET status = 'running', attempts = attempts + 1, worker_id = ?, started_at = ? "
                "WHERE id = (SELECT id FROM jobs WHERE status = 'queued' "
                "ORDER BY priority ASC, (engine IS ?) DESC, created_at ASC, id ASC LIMIT 1) RETURNING *",
                (worker_id, now_iso(), loaded_engine),
            ).fetchone()
        return _decode(dict(row) if row is not None else None)

    def _finish(self, job_id: str, status: str, error: str | None) -> None:
        with self.store.transaction() as tx:
            tx.execute(
                "UPDATE jobs SET status = ?, error = ?, finished_at = ? WHERE id = ? AND status = 'running'",
                (status, error, now_iso(), job_id),
            )

    def complete(self, job_id: str) -> None:
        self._finish(job_id, "done", None)

    def fail(self, job_id: str, error: str) -> None:
        self._finish(job_id, "failed", error[:2000])

    def cancel_for_generation(self, generation_id: str) -> int:
        with self.store.transaction() as tx:
            cur = tx.execute(
                "UPDATE jobs SET status = 'cancelled', finished_at = ? WHERE generation_id = ? AND status = 'queued'",
                (now_iso(), generation_id),
            )
        return cur.rowcount

    def drop_queued_for_segment(self, segment_id: str) -> int:
        with self.store.transaction() as tx:
            cur = tx.execute(
                "UPDATE jobs SET status = 'cancelled', finished_at = ? WHERE segment_id = ? AND status = 'queued'",
                (now_iso(), segment_id),
            )
        return cur.rowcount

    def requeue_orphans(self, live_worker_ids: set[str], max_attempts: int) -> tuple[int, list[Job]]:
        """Running jobs whose worker is gone go back to `queued` (attempts were counted at claim time),
        unless they have used up max_attempts, in which case they fail."""
        live = sorted(live_worker_ids)
        # NOT IN (NULL) would match nothing, so with no live workers every running job is an orphan.
        alive = f"AND (worker_id IS NULL OR worker_id NOT IN ({', '.join('?' * len(live))}))" if live else ""
        with self.store.transaction() as tx:
            orphans = [
                dict(r)
                for r in tx.execute(
                    f"SELECT * FROM jobs WHERE status = 'running' {alive}",
                    tuple(live),
                ).fetchall()
            ]
            failed: list[Job] = []
            requeued = 0
            for job in orphans:
                if job["attempts"] >= max_attempts:
                    tx.execute(
                        "UPDATE jobs SET status = 'failed', error = ?, finished_at = ? WHERE id = ?",
                        ("The worker stopped while running this job too many times.", now_iso(), job["id"]),
                    )
                    failed.append(_decode(job))  # type: ignore[arg-type]
                else:
                    tx.execute(
                        "UPDATE jobs SET status = 'queued', worker_id = NULL, started_at = NULL WHERE id = ?",
                        (job["id"],),
                    )
                    requeued += 1
        return requeued, failed

    def depth(self) -> int:
        row = self.store.fetch_one("SELECT COUNT(*) AS n FROM jobs WHERE status = 'queued'")
        return int(row["n"]) if row else 0

    def has_active_for_segment(self, segment_id: str) -> bool:
        """True when a queued or running job exists for the segment."""
        row = self.store.fetch_one(
            "SELECT 1 AS x FROM jobs WHERE segment_id = ? AND status IN ('queued', 'running') LIMIT 1",
            (segment_id,),
        )
        return row is not None

    def queued_for_generation(self, generation_id: str) -> list[Job]:
        rows = self.store.fetch_all(
            "SELECT * FROM jobs WHERE generation_id = ? AND status = 'queued' ORDER BY created_at",
            (generation_id,),
        )
        return [_decode(r) for r in rows]  # type: ignore[misc]

    def prune(self, older_than_days: float = 7) -> int:
        cutoff = (datetime.now(UTC) - timedelta(days=older_than_days)).isoformat(timespec="milliseconds")
        with self.store.transaction() as tx:
            cur = tx.execute(
                "DELETE FROM jobs WHERE status IN ('done', 'failed', 'cancelled') AND finished_at < ?",
                (cutoff,),
            )
        return cur.rowcount
