"""Start the API and the worker in one command, for QA (`commands.start` in sdlc.yaml).

    VOICELOOM_PORT=7861 .venv/bin/python -m voiceloom.devserver

- Uses the fake engines unless VOICELOOM_ENGINES is set, so no model is ever downloaded.
- Keeps its data in `./data` (gitignored) unless VOICELOOM_DATA is set, never in the user's real library.
- Builds the UI (`npm --prefix frontend run build`) when `frontend/dist` is missing or older than the sources,
  then serves it. `VOICELOOM_DEV_SKIP_BUILD=1` skips the build.
- Runs the same app as `python -m voiceloom.api` (real SQLite store, queue and blob folder) in-process, and
  starts `python -m voiceloom.worker` as a child process with the same environment, stopping it on exit.
- Warns, like the API, when VOICELOOM_HOST is not loopback.
- Sets VOICELOOM_DEV_ORIGINS=1, so the Vite dev server's origin (port 5173) passes the origin check.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
from pathlib import Path

from voiceloom.api.__main__ import bind_warning, uvicorn_options
from voiceloom.api.__main__ import build_app as build_api_app
from voiceloom.config import Settings, dev_data_dir, is_user_library, mark_dev_data

log = logging.getLogger("voiceloom.devserver")

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA = dev_data_dir()


def dev_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The environment for the API and worker: fake engines and a repo-local data dir unless overridden."""
    env = dict(os.environ if environ is None else environ)
    env.setdefault("VOICELOOM_ENGINES", "fake")
    env.setdefault("VOICELOOM_STOCK_ENGINE", "fake")
    env.setdefault("VOICELOOM_CLONE_ENGINE", "fake")
    env.setdefault("VOICELOOM_DATA", str(dev_data_dir()))
    env.setdefault("VOICELOOM_DEV_ORIGINS", "1")  # the Vite dev server (port 5173) may call this API
    return env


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
    """The API app on the real backends: the very app `python -m voiceloom.api` serves."""
    return build_api_app(settings or Settings())


def start_worker(env: dict[str, str]) -> subprocess.Popen[bytes]:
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
    if not is_user_library(settings.data):
        mark_dev_data(settings.data)  # dev/QA data: scripts/seed.py may write here
    warning = bind_warning(settings)
    if warning:
        log.warning(warning)
    ensure_ui()
    app = build_app(settings)
    worker = start_worker(env)

    def on_sigterm(signum: int, _frame: object) -> None:
        # uvicorn re-raises the SIGTERM it caught once it has shut down; without this handler that would kill
        # the process before `finally` runs and leave the worker orphaned.
        stop_process(worker)
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, on_sigterm)
    log.info("dev server: http://%s:%s (data in %s)", settings.host, settings.port, settings.data)
    try:
        uvicorn.run(app, **uvicorn_options(settings))
    finally:
        stop_process(worker)


if __name__ == "__main__":
    main()
