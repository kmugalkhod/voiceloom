"""Run and ship: the dev server (T-28, T-30), the `python -m voiceloom.api` entry point and start.sh (T-27)."""

from __future__ import annotations

import os
import re
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from voiceloom import devserver
from voiceloom.api.__main__ import bind_warning
from voiceloom.config import Settings

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_for_live_worker(port: int, procs: list[subprocess.Popen], timeout_s: float = 20) -> dict | None:
    """Poll /api/health until the worker is alive; None if that never happens (or a process exits)."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        assert all(p.poll() is None for p in procs), "a process exited during start-up"
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1)
            if r.status_code == 200 and r.json()["worker"]["alive"]:
                return r.json()
        except httpx.HTTPError:
            pass
        time.sleep(0.25)
    return None


def _worker_children_of(pid: int) -> list[int]:
    out = subprocess.run(["pgrep", "-P", str(pid), "-f", "voiceloom.worker"], capture_output=True, text=True)
    return [int(p) for p in out.stdout.split()]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


# -- devserver (T-28) ------------------------------------------------------------------------------------


def test_dev_env_defaults_to_fake_engines_and_repo_data():
    env = devserver.dev_env({})
    assert env["VOICELOOM_ENGINES"] == "fake"
    assert env["VOICELOOM_STOCK_ENGINE"] == "fake"
    assert env["VOICELOOM_CLONE_ENGINE"] == "fake"
    assert Path(env["VOICELOOM_DATA"]) == devserver.REPO_ROOT / "data"


def test_dev_env_trusts_the_vite_origin_and_uses_the_shared_dev_data_dir():
    from voiceloom.config import dev_data_dir

    env = devserver.dev_env({})
    assert env["VOICELOOM_DEV_ORIGINS"] == "1"
    assert Path(env["VOICELOOM_DATA"]) == dev_data_dir()
    assert Settings(data=Path("/tmp/x")).dev_origins is False  # start.sh / python -m voiceloom.api: off


def test_uvicorn_runs_without_an_access_log(tmp_path):
    """Access-log lines would carry query strings, and History search `q` is the user's script text."""
    from voiceloom.api.__main__ import uvicorn_options

    opts = uvicorn_options(Settings(data=tmp_path, port=7999))
    assert opts["access_log"] is False and opts["port"] == 7999


def test_dev_env_keeps_explicit_settings():
    env = devserver.dev_env({"VOICELOOM_ENGINES": "kokoro", "VOICELOOM_DATA": "/tmp/x"})
    assert env["VOICELOOM_ENGINES"] == "kokoro"
    assert env["VOICELOOM_DATA"] == "/tmp/x"


def test_build_app_serves_health_on_the_real_backends(tmp_path):
    settings = Settings(data=tmp_path / "data", engines="fake", stock_engine="fake", clone_engine="fake")
    app = devserver.build_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:7860") as client:
        res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["api"] == "ok"
    # No worker has written a heartbeat, so health must say offline.
    assert body["worker"]["alive"] is False
    assert body["worker"]["status"] == "offline"
    assert body["queue_depth"] == 0
    assert (tmp_path / "data" / "voiceloom.db").is_file()


def test_module_starts_the_worker_and_health_shows_it_alive(tmp_path):
    port = _free_port()
    env = {
        **os.environ,
        "VOICELOOM_PORT": str(port),
        "VOICELOOM_HOST": "127.0.0.1",
        "VOICELOOM_DATA": str(tmp_path / "data"),
        "VOICELOOM_DEV_SKIP_BUILD": "1",
    }
    for var in ("VOICELOOM_ENGINES", "VOICELOOM_STOCK_ENGINE", "VOICELOOM_CLONE_ENGINE"):
        env.pop(var, None)  # the dev server must choose the fake engines itself
    proc = subprocess.Popen(
        [sys.executable, "-m", "voiceloom.devserver"],
        env=env,
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        body = _wait_for_live_worker(port, [proc])
        assert body is not None, "the dev server never reported a live worker within 20 s"
        assert body["api"] == "ok" and body["worker"]["status"] == "online"
        workers = _worker_children_of(proc.pid)
        assert len(workers) == 1, "the dev server should run exactly one worker child"
    finally:
        devserver.stop_process(proc)
    assert proc.returncode is not None
    deadline = time.monotonic() + 5
    while _alive(workers[0]) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not _alive(workers[0]), "stopping the dev server left its worker running"


# -- UI build before start (T-30) ------------------------------------------------------------------------


def _make_frontend(root: Path) -> Path:
    src = root / "frontend" / "src"
    src.mkdir(parents=True)
    (root / "frontend" / "index.html").write_text("<!doctype html>")
    (src / "main.tsx").write_text("export {}")
    return src


def _write_dist(root: Path, mtime: float) -> None:
    index = root / "frontend" / "dist" / "index.html"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text("<!doctype html>")
    os.utime(index, (mtime, mtime))


def test_ui_stale_tracks_dist_against_sources(tmp_path):
    src = _make_frontend(tmp_path)
    assert devserver.ui_stale(tmp_path) is True  # no dist yet
    now = time.time()
    for p in (tmp_path / "frontend" / "index.html", src / "main.tsx"):
        os.utime(p, (now - 100, now - 100))
    _write_dist(tmp_path, now - 10)
    assert devserver.ui_stale(tmp_path) is False
    os.utime(src / "main.tsx", (now, now))  # a source edited after the build
    assert devserver.ui_stale(tmp_path) is True


def _record_runs(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(devserver.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    return calls


def test_ensure_ui_builds_once_when_stale(tmp_path, monkeypatch):
    monkeypatch.delenv("VOICELOOM_DEV_SKIP_BUILD", raising=False)
    _make_frontend(tmp_path)
    (tmp_path / "frontend" / "node_modules").mkdir()
    calls = _record_runs(monkeypatch)
    devserver.ensure_ui(tmp_path)
    assert calls == [["npm", "--prefix", str(tmp_path / "frontend"), "run", "build"]]


def test_ensure_ui_skips_when_fresh_or_disabled(tmp_path, monkeypatch):
    monkeypatch.delenv("VOICELOOM_DEV_SKIP_BUILD", raising=False)
    src = _make_frontend(tmp_path)
    (tmp_path / "frontend" / "node_modules").mkdir()
    now = time.time()
    for p in (tmp_path / "frontend" / "index.html", src / "main.tsx"):
        os.utime(p, (now - 100, now - 100))
    _write_dist(tmp_path, now)
    calls = _record_runs(monkeypatch)
    devserver.ensure_ui(tmp_path)
    assert calls == []

    os.utime(src / "main.tsx", (now + 5, now + 5))  # stale again, but the build is switched off
    monkeypatch.setenv("VOICELOOM_DEV_SKIP_BUILD", "1")
    devserver.ensure_ui(tmp_path)
    assert calls == []


# -- python -m voiceloom.api and start.sh (T-27) ---------------------------------------------------------


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_host_has_no_warning(tmp_path, host):
    assert bind_warning(Settings(data=tmp_path, host=host)) is None


def test_non_loopback_host_warns_there_is_no_auth(tmp_path):
    warning = bind_warning(Settings(data=tmp_path, host="0.0.0.0"))
    assert warning is not None
    assert "0.0.0.0" in warning
    assert "no authentication" in warning


def test_start_sh_is_executable_and_valid_bash():
    script = ROOT / "start.sh"
    assert os.access(script, os.X_OK)
    subprocess.run(["bash", "-n", str(script)], check=True)


def test_start_sh_runs_the_api_and_worker_modules():
    text = (ROOT / "start.sh").read_text()
    assert "-m voiceloom.api" in text
    assert "-m voiceloom.worker" in text


def test_start_sh_does_not_wrap_the_worker_in_nice():
    """The runner applies VOICELOOM_WORKER_NICE itself; a `nice -n` in start.sh would apply it twice."""
    text = (ROOT / "start.sh").read_text()
    code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert not any(re.search(r"\bnice\s+-n\b", line) for line in code)


@pytest.mark.timeout(30)
def test_worker_effective_niceness_is_the_configured_value(tmp_path):
    """Started the way start.sh starts it, the worker ends up at (inherited niceness + VOICELOOM_WORKER_NICE)."""
    code = (
        "import os\n"
        "from voiceloom.config import Settings, data_dir\n"
        "from voiceloom.store.sqlite import SqliteMetadataStore\n"
        "from voiceloom.store.blobs import LocalBlobStore\n"
        "from voiceloom.queue.sqlite import SqliteJobQueue\n"
        "from voiceloom.worker.runner import Worker\n"
        "s = Settings()\n"
        "data_dir(s)\n"
        "store = SqliteMetadataStore(s.db_path); store.init_schema()\n"
        "w = Worker(s, store, LocalBlobStore(s.blobs_dir), SqliteJobQueue(store))\n"
        "w.stop_event.set()\n"
        "w.run()\n"
        "print(os.getpriority(os.PRIO_PROCESS, 0))\n"
    )
    env = {**os.environ, "VOICELOOM_DATA": str(tmp_path), "VOICELOOM_ENGINES": "fake", "VOICELOOM_WORKER_NICE": "7"}
    out = subprocess.run([sys.executable, "-c", code], env=env, cwd=ROOT, capture_output=True, text=True, check=True)
    start = os.getpriority(os.PRIO_PROCESS, 0)
    assert int(out.stdout.strip().splitlines()[-1]) == min(19, start + 7)


@pytest.mark.timeout(60)
def test_api_and_worker_modules_serve_health_with_the_worker_alive(tmp_path):
    """What start.sh launches: both modules on a temp data folder with the fake engine (AC-14)."""
    port = _free_port()
    env = {
        **os.environ,
        "VOICELOOM_DATA": str(tmp_path),
        "VOICELOOM_PORT": str(port),
        "VOICELOOM_HOST": "127.0.0.1",
        "VOICELOOM_ENGINES": "fake",
        "VOICELOOM_STOCK_ENGINE": "fake",
        "VOICELOOM_CLONE_ENGINE": "fake",
    }
    procs = [
        subprocess.Popen(
            [sys.executable, "-m", mod], env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        for mod in ("voiceloom.api", "voiceloom.worker")
    ]
    try:
        body = _wait_for_live_worker(port, procs)
        assert body is not None, "no healthy /api/health with the worker alive within 20 s"
        assert body["api"] == "ok"
    finally:
        for p in procs:
            if p.poll() is None:
                p.send_signal(signal.SIGTERM)
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
                pytest.fail(f"{p.args} ignored SIGTERM")
