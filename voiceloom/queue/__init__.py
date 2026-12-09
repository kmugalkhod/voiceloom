"""Job queue Protocol (ADR-0004). The SQLite queue is the v1 implementation."""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

Job = dict[str, Any]


@runtime_checkable
class JobQueue(Protocol):
    def enqueue(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        priority: int = 0,
        engine: str | None = None,
        generation_id: str | None = None,
        segment_id: str | None = None,
    ) -> str:
        """Add a `queued` job and return its id."""
        ...

    def claim(self, worker_id: str) -> Job | None:
        """Atomically move the next queued job to `running` for this worker, or return None."""
        ...

    def finish(self, job_id: str, *, error: str | None = None) -> None:
        """Mark a running job `done` (or `failed` when error is given)."""
        ...

    def cancel_generation(self, generation_id: str) -> int:
        """Cancel the queued jobs of a generation and return how many were cancelled."""
        ...

    def requeue_orphans(self, alive_worker_ids: set[str], max_attempts: int) -> int:
        """Re-queue running jobs whose worker is gone; fail those out of attempts."""
        ...

    def depth(self) -> int:
        """Number of `queued` jobs."""
        ...
