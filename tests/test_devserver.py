"""Run and ship (T-27): the `python -m voiceloom.api` entry point and the launchers."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from voiceloom.api.__main__ import bind_warning
from voiceloom.config import Settings

ROOT = Path(__file__).resolve().parents[1]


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


def _free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.timeout(60)
def test_api_and_worker_modules_serve_health_with_the_worker_alive(tmp_path):
    """What start.sh launches: both modules on a temp data folder with the fake engine (AC-14)."""
    import signal
    import sys
    import time

    import httpx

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
        subprocess.Popen([sys.executable, "-m", mod], env=env, cwd=ROOT,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for mod in ("voiceloom.api", "voiceloom.worker")
    ]
    try:
        body = None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            assert all(p.poll() is None for p in procs), "a process exited during start-up"
            try:
                r = httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1)
                if r.status_code == 200 and r.json()["worker"]["alive"]:
                    body = r.json()
                    break
            except httpx.HTTPError:
                pass
            time.sleep(0.25)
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
