"""Worker loop: claim -> handle -> commit, a heartbeat thread, orphan re-queue at start, SIGTERM, pruning."""

from __future__ import annotations

import logging
import os
import signal
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from voiceloom.config import Settings
from voiceloom.ids import new_id
from voiceloom.worker.handlers import Context, JobError, handle
from voiceloom.worker.manager import EngineManager

log = logging.getLogger("voiceloom.worker")

PRUNE_EVERY_S = 3600.0
JOB_RETENTION_DAYS = 7


def _rss_mb() -> float | None:
    try:
        import psutil

        return round(psutil.Process().memory_info().rss / 1e6, 1)
    except Exception:  # pragma: no cover - psutil is a core dependency
        return None


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Worker:
    def __init__(
        self,
        settings: Settings,
        store: Any,
        blobs: Any,
        queue: Any,
        *,
        manager: EngineManager | None = None,
        worker_id: str | None = None,
        cache_dir: Path | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.queue = queue
        self.worker_id = worker_id or f"w-{new_id()}"
        self.manager = manager or EngineManager(settings)
        self.manager.on_state = self.heartbeat
        self.ctx = Context(
            settings, store, blobs, queue, self.manager, **({"cache_dir": cache_dir} if cache_dir else {})
        )
        self.current_job_id: str | None = None
        self.stop_event = threading.Event()
        self._hb_thread: threading.Thread | None = None
        self._last_prune = 0.0

    # -- heartbeat --------------------------------------------------------------------------------
    def heartbeat(self) -> None:
        try:
            self.store.write_heartbeat(
                worker_id=self.worker_id,
                pid=os.getpid(),
                state=self.manager.state,
                loaded_engine=self.manager.loaded_engine,
                current_job_id=self.current_job_id,
                rss_mb=_rss_mb(),
            )
        except Exception:  # never let a busy database kill the worker
            log.exception("heartbeat failed")

    def _heartbeat_loop(self) -> None:
        while not self.stop_event.wait(self.settings.heartbeat_s):
            self.heartbeat()

    def start_heartbeat(self) -> None:
        self.heartbeat()
        self._hb_thread = threading.Thread(target=self._heartbeat_loop, name="heartbeat", daemon=True)
        self._hb_thread.start()

    # -- lifecycle --------------------------------------------------------------------------------
    def request_stop(self, *_: Any) -> None:
        log.info("stop requested; finishing the current job first")
        self.stop_event.set()

    def install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, self.request_stop)
        signal.signal(signal.SIGINT, self.request_stop)

    def recover(self) -> tuple[int, int]:
        """Re-queue jobs left `running` by a dead worker; fail those out of attempts (with their segment)."""
        live = {self.worker_id}
        row = self.store.worker_status()
        if row and row["worker_id"] != self.worker_id and row["pid"] != os.getpid() and _pid_alive(row["pid"]):
            last_seen = datetime.fromisoformat(row["last_seen"])
            if (datetime.now(UTC) - last_seen).total_seconds() <= self.settings.worker_alive_s:
                live.add(row["worker_id"])  # another worker really is running
        requeued, failed = self.queue.requeue_orphans(live, self.settings.job_max_attempts)
        for job in failed:
            msg = "The worker stopped while generating this, too many times."
            if job.get("segment_id"):
                self.store.update_segment(job["segment_id"], status="failed", error=msg)
            elif job["kind"] == "prepare_voice" and self.store.get_voice(job["payload"].get("voice_id", "")):
                self.store.update_voice(job["payload"]["voice_id"], status="failed", error=msg)
        if requeued or failed:
            log.info("recovered orphans: %d re-queued, %d failed", requeued, len(failed))
        return requeued, len(failed)

    def prune(self) -> None:
        self._last_prune = time.monotonic()
        try:
            self.store.prune_events(self.settings.events_retention_h)
            self.queue.prune(JOB_RETENTION_DAYS)
        except Exception:
            log.exception("pruning failed")

    # -- jobs -------------------------------------------------------------------------------------
    def run_once(self) -> bool:
        """Claim and run one job. Returns False when the queue is empty."""
        job = self.queue.claim(self.worker_id, self.manager.loaded_engine)
        if job is None:
            return False
        self.current_job_id = job["id"]
        self.heartbeat()
        try:
            handle(self.ctx, job)
        except JobError as exc:
            self.queue.fail(job["id"], str(exc))
        except Exception as exc:
            log.exception("job %s (%s) crashed", job["id"], job["kind"])
            self.queue.fail(job["id"], str(exc) or type(exc).__name__)
        else:
            self.queue.complete(job["id"])
        finally:
            self.current_job_id = None
            self.manager.touch()
            self.heartbeat()
        return True

    def drain(self, max_jobs: int = 10_000) -> int:
        n = 0
        while n < max_jobs and self.run_once():
            n += 1
        return n

    def run(self) -> None:
        if self.settings.worker_nice:
            try:
                os.nice(self.settings.worker_nice)
            except OSError:
                log.warning("could not lower the worker priority")
        self.recover()
        self.start_heartbeat()
        self.prune()
        poll = self.settings.worker_poll_ms / 1000
        log.info("worker %s ready (engines: %s)", self.worker_id, self.settings.engines)
        try:
            while not self.stop_event.is_set():
                if self.run_once():
                    continue
                if self.manager.maybe_unload_idle():
                    self.heartbeat()
                if time.monotonic() - self._last_prune > PRUNE_EVERY_S:
                    self.prune()
                self.stop_event.wait(poll)
        finally:
            self.stop_event.set()
            self.manager.unload()
            self.manager.state = "idle"
            self.heartbeat()
            log.info("worker %s stopped", self.worker_id)
