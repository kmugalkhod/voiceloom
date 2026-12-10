"""Job queue Protocol (ADR-0004). The SQLite queue is the v1 implementation."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

Job = dict[str, Any]

# Claim order is priority ASC: lower runs first.
PRIORITY_VOICE = 10  # prepare_voice, preview_voice
PRIORITY_INTERACTIVE = 20  # segment edit, regenerate, insert
PRIORITY_BULK = 30  # generation segments


@runtime_checkable
class JobQueue(Protocol):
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
        """Add a `queued` job and return its id (joins the caller's open transaction, if any)."""
        ...

    def claim(self, worker_id: str, loaded_engine: str | None = None) -> Job | None:
        """Atomically move the next queued job to `running`, preferring the loaded engine at equal priority."""
        ...

    def complete(self, job_id: str) -> None: ...

    def fail(self, job_id: str, error: str) -> None: ...

    def cancel_for_generation(self, generation_id: str) -> int:
        """Cancel the queued jobs of a generation and return how many were cancelled."""
        ...

    def drop_queued_for_segment(self, segment_id: str) -> int:
        """Cancel queued jobs for one segment (before re-enqueueing it after an edit)."""
        ...

    def has_active_for_segment(self, segment_id: str) -> bool:
        """True when a queued or running job exists for the segment."""
        ...

    def requeue_orphans(self, live_worker_ids: set[str], max_attempts: int) -> tuple[int, list[Job]]:
        """Re-queue running jobs of dead workers; fail those out of attempts. Returns (requeued, failed jobs)."""
        ...

    def depth(self) -> int:
        """Number of `queued` jobs."""
        ...

    def prune(self, older_than_days: float = 7) -> int:
        """Delete finished jobs older than this."""
        ...
