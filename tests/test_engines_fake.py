import subprocess
import sys

import numpy as np
import pytest
import soundfile as sf

from voiceloom.engines import Transcriber, TTSEngine, registry
from voiceloom.engines.fake import FakeEngine, FakeEngineError, FakeTranscriber


def test_stock_voices_kokoro_without_importing_mlx():
    code = (
        "import sys\n"
        "from voiceloom.engines.registry import stock_voices\n"
        "v = stock_voices('kokoro')\n"
        "assert len(v) > 20, len(v)\n"
        "heavy = ('mlx', 'mlx_audio', 'misaki', 'torch', 'voiceloom.engines.kokoro')\n"
        "bad = [m for m in heavy if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)


def test_stock_voices_manifest_entries():
    voices = registry.stock_voices("kokoro")
    ids = {v.id for v in voices}
    assert {"af_heart", "bm_george"} <= ids
    heart = next(v for v in voices if v.id == "af_heart")
    assert heart.engine == "kokoro" and heart.kind == "stock"
    assert heart.language == "en-us" and heart.licence == "Apache-2.0"
    assert all(v.id[0] in "ab" for v in voices)
    british = registry.stock_voices("kokoro", langs=["b"])
    assert british and all(v.language == "en-gb" for v in british)


def test_stock_voices_other_engines():
    assert registry.stock_voices("qwen3tts") == []
    assert [v.id for v in registry.stock_voices("fake")] == ["fake_a", "fake_b"]
    with pytest.raises(registry.UnknownEngineError):
        registry.stock_voices("nope")


def test_registry_creates_fake_lazily():
    engine = registry.create_engine("fake", fail_on_index=1)
    assert isinstance(engine, FakeEngine) and isinstance(engine, TTSEngine)
    assert isinstance(registry.create_transcriber("fake"), Transcriber)
    with pytest.raises(registry.UnknownEngineError):
        registry.create_engine("nope")


def test_fake_engine_deterministic():
    a = FakeEngine().synthesize("Hello there.", "fake_a")
    b = FakeEngine().synthesize("Hello there.", "fake_a")
    assert a.sample_rate == 24000
    assert a.audio.dtype == np.float32
    assert np.array_equal(a.audio, b.audio)
    assert not np.array_equal(a.audio, FakeEngine().synthesize("Hello there.", "fake_b").audio)
    assert np.abs(a.audio).max() <= 1.0 and np.abs(a.audio).max() > 0.1


def test_fake_engine_duration_grows_with_text():
    e = FakeEngine()
    short = e.synthesize("Hi.", "fake_a").duration_s
    medium = e.synthesize("A medium length sentence here.", "fake_a").duration_s
    long = e.synthesize("A much longer sentence " * 5, "fake_a").duration_s
    assert short < medium < long


def test_fake_engine_fails_on_index_3_only():
    e = FakeEngine(fail_on_index=3)
    for i in range(6):
        if i == 3:
            with pytest.raises(FakeEngineError):
                e.synthesize(f"Sentence {i}.", "fake_a")
        else:
            assert e.synthesize(f"Sentence {i}.", "fake_a").duration_s > 0


def test_fake_engine_fails_on_text():
    e = FakeEngine(fail_on_text="BOOM")
    assert e.synthesize("fine", "fake_a")
    with pytest.raises(FakeEngineError):
        e.synthesize("this goes BOOM", "fake_a")


def test_fake_engine_load_unload_and_prepare(tmp_path):
    e = FakeEngine()
    assert not e.loaded
    e.load()
    assert e.loaded
    e.unload()
    assert not e.loaded and e.unload_count == 1
    meta = e.prepare_voice(tmp_path / "sample.wav", "Spoken words.", tmp_path / "out")
    assert meta["ref_text"] == "Spoken words."
    assert (tmp_path / "out" / "ref.json").is_file()


def test_fake_transcriber_returns_text_and_segments(tmp_path):
    wav = tmp_path / "s.wav"
    sf.write(wav, np.zeros(24000 * 4, dtype=np.float32), 24000)
    r = FakeTranscriber().transcribe(wav)
    assert r.text.startswith("This is a fake transcript")
    assert len(r.segments) == 2
    assert r.segments[0].start_s == 0 and r.segments[-1].end_s == pytest.approx(4.0)
    assert all(s.text for s in r.segments)


def test_fake_synthesize_records_seed():
    eng = FakeEngine()
    assert eng.last_seed is None and eng.seeds == []
    eng.synthesize("Hello.", "fake_a", seed=7)
    assert eng.last_seed == 7 and eng.seeds == [7]
    eng.synthesize("Again.", "fake_a")
    assert eng.last_seed is None and eng.seeds == [7, None]


def test_fake_transcriber_words(tmp_path):
    wav = tmp_path / "s.wav"
    sf.write(wav, np.zeros(24000 * 4, dtype=np.float32), 24000)
    plain = FakeTranscriber().transcribe(wav)
    assert all(s.words == () for s in plain.segments)
    r = FakeTranscriber().transcribe(wav, words=True)
    flat = [w for s in r.segments for w in s.words]
    assert all(s.words for s in r.segments)
    for seg in r.segments:
        assert [w.text for w in seg.words] == seg.text.split()
        assert all(seg.start_s <= w.start_s < w.end_s <= seg.end_s for w in seg.words)
    assert all(a.end_s <= b.start_s for a, b in zip(flat, flat[1:], strict=False))


def test_kokoro_accepts_seed():
    import inspect

    from voiceloom.engines.kokoro import KokoroEngine

    params = inspect.signature(KokoroEngine.synthesize).parameters
    assert params["seed"].kind is inspect.Parameter.KEYWORD_ONLY and params["seed"].default is None
