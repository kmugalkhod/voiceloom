#!/usr/bin/env python3
"""NFR-2/NFR-3 bench on the real engines: stock and clone RTF, first-segment latency, idle RSS after unload.

Usage: .venv/bin/python scripts/bench.py [--sentences 8] [--ref clip.wav --ref-text "..."]
Without --ref it downloads a public-domain LibriVox clip and transcribes it with Whisper for the clone run.
Paste the output into review.md.
"""

from __future__ import annotations

import argparse
import gc
import json
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


from voiceloom.config import Settings  # noqa: E402
from voiceloom.text import split_text  # noqa: E402

CLIP_URL = "https://archive.org/download/count_monte_cristo_0711_librivox/count_of_monte_cristo_001_dumas.mp3"
SCRIPT = (
    "On the first of September, the harbour was calm and the ships waited for the tide. "
    "A young sailor stood on the deck, watching the coast come slowly into view. "
    "He had been away for many months, and every detail of the town seemed new again. "
    "The bells of the church rang out as the anchor dropped into the clear water. "
    "Merchants gathered on the quay, eager to hear what news the ship had carried. "
    "Nobody noticed the quiet man in the grey coat who stepped ashore first. "
    "He walked quickly through the narrow streets without looking back. "
    "By evening, the whole town would be talking about his return. "
)


def clear_mlx_cache() -> None:
    mx = sys.modules.get("mlx.core")
    fn = getattr(mx, "clear_cache", None) or getattr(getattr(mx, "metal", None), "clear_cache", None)
    if callable(fn):
        fn()


def rss_mb() -> float:
    return psutil.Process().memory_info().rss / 1e6


def run(engine, sentences: list[str], voice) -> dict[str, float]:
    t0 = time.perf_counter()
    first = None
    audio_s = 0.0
    for text in sentences:
        out = engine.synthesize(text, voice)
        audio_s += out.duration_s
        if first is None:
            first = time.perf_counter() - t0
    wall = time.perf_counter() - t0
    return {"rtf": wall / audio_s, "first_segment_s": first or 0.0, "audio_s": audio_s, "wall_s": wall}


def reference(args, tmp: Path, settings: Settings) -> Path:
    import soundfile as sf

    voice = tmp / "voice"
    voice.mkdir()
    src = args.ref
    if src is None:
        src = tmp / "clip.mp3"
        urllib.request.urlretrieve(CLIP_URL, src)
    wav = tmp / "clip.wav"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-loglevel",
            "error",
            "-ss",
            str(args.ref_start),
            "-t",
            str(settings.clone_ref_s),
            "-i",
            str(src),
            "-ac",
            "1",
            "-ar",
            "24000",
            str(wav),
        ],
        check=True,
    )
    text = args.ref_text
    if not text:
        from voiceloom.engines.whisper import WhisperTranscriber

        asr = WhisperTranscriber(settings)
        text = asr.transcribe(wav, "en").text
        asr.unload()
    audio, sr = sf.read(str(wav), dtype="float32")
    sf.write(voice / "ref.wav", audio, sr, subtype="PCM_16")
    (voice / "ref.json").write_text(json.dumps({"ref_text": text, "language": "en"}))
    return voice


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--sentences", type=int, default=8)
    p.add_argument("--ref", type=Path, help="reference clip for the clone run")
    p.add_argument("--ref-text", help="words spoken in --ref (otherwise Whisper transcribes it)")
    p.add_argument("--ref-start", type=float, default=40.0, help="seconds to skip in the clip")
    p.add_argument("--skip-clone", action="store_true")
    args = p.parse_args()
    settings = Settings()
    sentences = split_text(SCRIPT)[: args.sentences]
    report: dict[str, object] = {"baseline_rss_mb": round(rss_mb(), 1), "sentences": len(sentences)}

    from voiceloom.engines.kokoro import KokoroEngine

    kokoro = KokoroEngine(settings)
    t = time.perf_counter()
    kokoro.load()
    report["stock_load_s"] = round(time.perf_counter() - t, 2)
    kokoro.synthesize("Warm up.", "af_heart")
    report["stock"] = {k: round(v, 3) for k, v in run(kokoro, sentences, "af_heart").items()}
    report["stock_loaded_rss_mb"] = round(rss_mb(), 1)
    kokoro.unload()

    if not args.skip_clone:
        from voiceloom.engines.qwen3tts import Qwen3TTSEngine

        with tempfile.TemporaryDirectory() as tmp:
            voice = reference(args, Path(tmp), settings)
            qwen = Qwen3TTSEngine(settings)
            t = time.perf_counter()
            qwen.load()
            report["clone_load_s"] = round(time.perf_counter() - t, 2)
            report["clone"] = {k: round(v, 3) for k, v in run(qwen, sentences, voice).items()}
            report["clone_loaded_rss_mb"] = round(rss_mb(), 1)
            qwen.unload()

    gc.collect()
    clear_mlx_cache()
    time.sleep(1)
    report["idle_rss_after_unload_mb"] = round(rss_mb(), 1)
    print(json.dumps(report, indent=2))
    stock = report["stock"]["rtf"]  # type: ignore[index]
    print(f"stock RTF {stock:.3f} (target <= 0.5)")
    if "clone" in report:
        print(f"clone RTF {report['clone']['rtf']:.3f} (target <= 1.5)")  # type: ignore[index]
    print(f"idle RSS after unload {report['idle_rss_after_unload_mb']} MB")


if __name__ == "__main__":
    main()
