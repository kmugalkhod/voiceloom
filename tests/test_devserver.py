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
