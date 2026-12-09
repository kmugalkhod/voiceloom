"""Start the API and the worker in one command, for QA (`commands.start` in sdlc.yaml).

    VOICELOOM_PORT=7861 .venv/bin/python -m voiceloom.devserver

- Uses the fake engines unless VOICELOOM_ENGINES is set, so no model is ever downloaded.
- Keeps its data in `./data` (gitignored) unless VOICELOOM_DATA is set, never in the user's real library.
- Builds the UI (`npm --prefix frontend run build`) when `frontend/dist` is missing or older than the sources,
  then serves it. `VOICELOOM_DEV_SKIP_BUILD=1` skips the build.
- Starts `python -m voiceloom.worker` as a child process once that module exists, and stops it on exit.

While the build is young, some backends may not exist yet. The dev server then falls back to placeholder
backends that report an empty queue and no worker heartbeat, so `/api/health` truthfully says the worker
is offline and the shell can still be checked in a browser.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any

from voiceloom.config import Settings, data_dir

log = logging.getLogger("voiceloom.devserver")

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = REPO_ROOT / "data"


class _NoWorkerStore:
    """Placeholder MetadataStore used only until the SQLite store exists: there is never a heartbeat."""

    def worker_status(self) -> dict[str, Any] | None:
        return None

    def close(self) -> None:
        return None


class _EmptyQueue:
    """Placeholder JobQueue used only until the SQLite queue exists."""

    def depth(self) -> int:
        return 0


class _NoBlobs:
    """Placeholder BlobStore used only until the local blob store exists."""


def dev_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for the API and worker: fake engines and a repo-local data dir unless overridden."""
    env = dict(os.environ if environ is None else environ)
    env.setdefault("VOICELOOM_ENGINES", "fake")
    env.setdefault("VOICELOOM_STOCK_ENGINE", "fake")
    env.setdefault("VOICELOOM_CLONE_ENGINE", "fake")
    env.setdefault("VOICELOOM_DATA", str(DEFAULT_DATA))
    return env


def _module_exists(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except ModuleNotFoundError:
        return False


def build_backends(settings: Settings) -> tuple[Any, Any, Any, list[str]]:
    """Concrete backends when they exist, placeholders otherwise. Returns (store, blobs, queue, missing)."""
    missing: list[str] = []
    store: Any
    blobs: Any
    queue: Any
    if _module_exists("voiceloom.store.sqlite"):
        from voiceloom.store.sqlite import SqliteMetadataStore

        store = SqliteMetadataStore(settings.db_path)
        store.init_schema()
    else:
        store = _NoWorkerStore()
        missing.append("voiceloom.store.sqlite")
    if _module_exists("voiceloom.store.blobs"):
        from voiceloom.store.blobs import LocalBlobStore

        blobs = LocalBlobStore(settings.blobs_dir)
    else:
        blobs = _NoBlobs()
        missing.append("voiceloom.store.blobs")
    if _module_exists("voiceloom.queue.sqlite") and not isinstance(store, _NoWorkerStore):
        from voiceloom.queue.sqlite import SqliteJobQueue

        queue = SqliteJobQueue(store)
    else:
        queue = _EmptyQueue()
        missing.append("voiceloom.queue.sqlite")
    return store, blobs, queue, missing


def ui_stale(root: Path = REPO_ROOT) -> bool:
    """True when frontend/dist is missing or any UI source is newer than the built index.html."""
    index = root / "frontend" / "dist" / "index.html"
    if not index.is_file():
        return True
    built = index.stat().st_mtime
    sources = [root / "frontend" / "index.html", *(root / "frontend" / "src").rglob("*")]
    return any(p.is_file() and p.stat().st_mtime > built for p in sources)


def ensure_ui(root: Path = REPO_ROOT) -> None:
    """Build the UI before the app starts, so / and /studio serve the shell. A failed build raises."""
    if os.environ.get("VOICELOOM_DEV_SKIP_BUILD") == "1" or not ui_stale(root):
        return
    if not (root / "frontend" / "node_modules").is_dir():
        log.warning("dev server: frontend/node_modules is missing; run setup to build the UI")
        return
    log.info("dev server: building the UI (npm --prefix frontend run build)")
    subprocess.run(["npm", "--prefix", str(root / "frontend"), "run", "build"], check=True, cwd=root)


def build_app(settings: Settings | None = None):
    from voiceloom.api.app import create_app

    settings = settings or Settings()
    data_dir(settings)
    store, blobs, queue, missing = build_backends(settings)
    if missing:
        log.warning("dev server: not built yet, using placeholders: %s", ", ".join(missing))
    return create_app(settings, store, blobs, queue)


def start_worker(env: dict[str, str]) -> subprocess.Popen[bytes] | None:
    if not _module_exists("voiceloom.worker.__main__"):
        log.warning("dev server: voiceloom.worker is not built yet; health will show the worker offline")
        return None
    return subprocess.Popen([sys.executable, "-m", "voiceloom.worker"], env=env, cwd=REPO_ROOT)


def stop_process(proc: subprocess.Popen[bytes] | None, timeout: float = 10) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    env = dev_env()
    os.environ.update({k: v for k, v in env.items() if k.startswith("VOICELOOM_")})
    settings = Settings()
    ensure_ui()
    app = build_app(settings)
    worker = start_worker(env)
    log.info("dev server: http://%s:%s (data in %s)", settings.host, settings.port, settings.data)
    try:
        uvicorn.run(app, host=settings.host, port=settings.port, log_level=settings.log_level.lower())
    finally:
        stop_process(worker)


if __name__ == "__main__":
    main()
