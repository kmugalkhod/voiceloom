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
    env = {
        **os.environ,
        "VOICELOOM_PORT": str(port),
        "VOICELOOM_DATA": str(tmp_path / "data"),
        "VOICELOOM_DEV_SKIP_BUILD": "1",
    }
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
