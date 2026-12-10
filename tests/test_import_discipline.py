"""AC-11: the API (and the engine registry and adapter modules) never import an ML runtime."""

from __future__ import annotations

import subprocess
import sys

HEAVY = ("torch", "mlx", "mlx.core", "mlx_audio", "misaki", "spacy", "transformers")


def _assert_light(code: str) -> None:
    probe = code + f"\nimport sys\nbad = [m for m in {HEAVY!r} if m in sys.modules]\nassert not bad, bad\n"
    subprocess.run([sys.executable, "-c", probe], check=True)


def test_import_discipline():
    _assert_light("import voiceloom.api, voiceloom.api.app")


def test_registry_and_stock_voices_stay_light():
    _assert_light(
        "from voiceloom.engines import registry\n"
        "assert len(registry.stock_voices('kokoro')) > 20\n"
        "registry.create_engine('fake').synthesize('Hi.', 'fake_a')\n"
    )


def test_adapter_modules_import_without_mlx_until_load():
    _assert_light(
        "import voiceloom.engines.kokoro, voiceloom.engines.qwen3tts, voiceloom.engines.whisper\n"
        "from voiceloom.engines import registry\n"
        "k = registry.create_engine('kokoro')\n"
        "q = registry.create_engine('qwen3tts')\n"
        "w = registry.create_transcriber('whisper')\n"
        "assert not (k.loaded or q.loaded or w.loaded)\n"
        "assert 'af_heart' in {v.id for v in k.voices()}\n"
    )


def test_engine_tests_are_deselected_by_default():
    out = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "tests/engines"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 5, out.stdout  # 5 = no tests selected: verify never runs the real engines
    assert "4 deselected" in out.stdout  # test_real_engines.py (3) + test_qwen3_bf16.py (1)
