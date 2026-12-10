"""Settings defaults for clone quality and script pacing (FR-3, FR-9, FR-10, FR-15) and Qwen3 revision resolution."""

from __future__ import annotations

import logging

import pytest

from voiceloom.config import KNOWN_QWEN3_REVISIONS, QWEN3_8BIT, QWEN3_BF16, Settings

BF16_REV = "a6eb4f68e4b056f1215157bb696209bc82a6db48"
EIGHT_BIT_REV = "e7dd0585652209fa0d7783659aad4e8a324de11c"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    import os

    for var in list(os.environ):
        if var.startswith("VOICELOOM_"):
            monkeypatch.delenv(var)


def test_defaults_match_spec():
    s = Settings()
    assert (s.clone_ref_s, s.clone_ref_min_s, s.clone_ref_max_s) == (15, 12, 20)
    assert s.qwen3_model == "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16"
    assert s.qwen3_revision == ""
    assert s.resolved_qwen3_revision == BF16_REV
    assert (s.qwen3_temperature, s.qwen3_top_p, s.qwen3_top_k, s.qwen3_repetition_penalty) == (0.6, 0.9, 50, 1.05)
    assert (
        s.pause_sentence_ms,
        s.pause_question_ms,
        s.pause_ellipsis_ms,
        s.pause_paragraph_ms,
        s.pause_clause_ms,
    ) == (350, 450, 800, 900, 150)


def test_known_revisions():
    assert KNOWN_QWEN3_REVISIONS == {QWEN3_BF16: BF16_REV, QWEN3_8BIT: EIGHT_BIT_REV}


def test_8bit_model_alone_resolves_its_pin(monkeypatch):
    monkeypatch.setenv("VOICELOOM_QWEN3_MODEL", "mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit")
    assert Settings().resolved_qwen3_revision == EIGHT_BIT_REV


def test_explicit_revision_wins(monkeypatch):
    monkeypatch.setenv("VOICELOOM_QWEN3_REVISION", "deadbeef")
    assert Settings().resolved_qwen3_revision == "deadbeef"


def test_unknown_model_resolves_main_with_warning(monkeypatch, caplog):
    monkeypatch.setenv("VOICELOOM_QWEN3_MODEL", "someone/Other-TTS")
    with caplog.at_level(logging.WARNING, logger="voiceloom.config"):
        assert Settings().resolved_qwen3_revision == "main"
    assert any("someone/Other-TTS" in r.getMessage() and r.levelno == logging.WARNING for r in caplog.records)


def test_env_overrides_numbers(monkeypatch):
    monkeypatch.setenv("VOICELOOM_PAUSE_PARAGRAPH_MS", "1200")
    monkeypatch.setenv("VOICELOOM_QWEN3_TOP_K", "40")
    s = Settings()
    assert (s.pause_paragraph_ms, s.qwen3_top_k) == (1200, 40)
