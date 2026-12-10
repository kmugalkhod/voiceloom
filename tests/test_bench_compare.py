"""scripts/bench.py --compare (AC-17): the pure word-diff function and the CLI flag. No models are loaded."""

from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _bench():
    spec = importlib.util.spec_from_file_location("voiceloom_bench", ROOT / "scripts" / "bench.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


compare_words = _bench().compare_words


def test_identical_ignores_case_and_punctuation():
    r = compare_words("The Ganga flows east.", "the ganga, flows EAST")
    assert r == {"stray": 0, "diffs": [], "match": True}


def test_counts_leading_stray_a_and_uh():
    r = compare_words("It waits.", "A, uh... it waits.")
    assert r["stray"] == 2 and r["diffs"] == [] and r["match"] is False


def test_a_that_the_script_starts_with_is_not_stray():
    r = compare_words("A young sailor stood.", "A young sailor stood.")
    assert r["stray"] == 0 and r["match"] is True


def test_stray_a_before_a_script_a():
    r = compare_words("A young sailor.", "Uh a young sailor.")
    assert r["stray"] == 1 and r["diffs"] == []


def test_lists_word_differences():
    r = compare_words("He walked quickly through the narrow streets.", "He walked through the narrow street today.")
    assert r["stray"] == 0
    assert r["diffs"] == ["-quickly", "~streets->street today"]


def test_extra_and_missing_words():
    assert compare_words("one two three", "one two three four")["diffs"] == ["+four"]
    assert compare_words("one two three", "two three")["diffs"] == ["-one"]
    assert compare_words("Don’t stop.", "don't stop")["match"] is True


def test_empty_take():
    r = compare_words("Hello there.", "")
    assert r["stray"] == 0 and r["diffs"] == ["-hello there"]


def test_help_shows_compare():
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "bench.py"), "--help"], capture_output=True, text=True, check=True
    ).stdout
    assert "--compare" in out and "--voice" in out


def test_claude_md_has_the_re_prepare_line():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    assert "re-prepare cloned voices (Voices → Reference → Prepare again)" in text
