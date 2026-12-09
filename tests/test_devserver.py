"""voiceloom.devserver: the QA start command (sdlc.yaml commands.start)."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from fastapi.testclient import TestClient

from voiceloom import devserver
from voiceloom.config import Settings


def test_dev_env_defaults_to_fake_engines_and_repo_data():
    env = devserver.dev_env({})
    assert env["VOICELOOM_ENGINES"] == "fake"
    assert env["VOICELOOM_STOCK_ENGINE"] == "fake"
    assert env["VOICELOOM_CLONE_ENGINE"] == "fake"
    assert Path(env["VOICELOOM_DATA"]) == devserver.REPO_ROOT / "data"


def test_dev_env_keeps_explicit_settings():
    env = devserver.dev_env({"VOICELOOM_ENGINES": "kokoro", "VOICELOOM_DATA": "/tmp/x"})
    assert env["VOICELOOM_ENGINES"] == "kokoro"
    assert env["VOICELOOM_DATA"] == "/tmp/x"


def test_build_app_serves_health(tmp_path):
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
    assert (tmp_path / "data").is_dir()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_module_starts_and_answers_health(tmp_path):
    port = _free_port()
    env = {**os.environ, "VOICELOOM_PORT": str(port), "VOICELOOM_DATA": str(tmp_path / "data")}
    proc = subprocess.Popen(
        [sys.executable, "-m", "voiceloom.devserver"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 20
        body = None
        while time.monotonic() < deadline and body is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as res:
                    body = json.loads(res.read())
            except OSError:
                if proc.poll() is not None:
                    break
                time.sleep(0.2)
        assert body is not None, f"devserver did not answer (exit code {proc.poll()})"
        assert body["api"] == "ok"
    finally:
        devserver.stop_process(proc)
    assert proc.returncode is not None
