"""Worker: engine manager, handlers and runner (AC-5, AC-12, AC-13, FR-4 prepare_voice)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
import soundfile as sf
from fixtures.make_fixtures import voice_like

from voiceloom.audio.io import wav_bytes
from voiceloom.engines.fake import FakeEngine, FakeTranscriber
from voiceloom.queue import PRIORITY_VOICE
from voiceloom.store.sqlite import SqliteMetadataStore
from voiceloom.worker.handlers import pick_reference_window
from voiceloom.worker.manager import EngineManager, EngineUnavailable
from voiceloom.worker.runner import Worker

TEXTS = ["One.", "Two two.", "Three three three.", "Four four.", "Five."]


class Recorder:
    """Engine factory that records load/unload order and hands out FakeEngines."""

    def __init__(self, **engine_kwargs):
        self.engine_kwargs = engine_kwargs
        self.log: list[str] = []
        self.engines: dict[str, FakeEngine] = {}

    def __call__(self, name):
        rec = self

        class Tracked(FakeEngine):
            def load(self):
                rec.log.append(f"load {name}")
                super().load()

            def unload(self):
                rec.log.append(f"unload {name}")
                super().unload()

        engine = Tracked(**self.engine_kwargs)
        self.engines[name] = engine
        return engine


def make_worker(settings, store, blobs, queue, *, factory=None, transcriber=None, **kw):
    manager = EngineManager(
        settings,
        engine_factory=factory or Recorder(),
        transcriber_factory=(lambda name: transcriber) if transcriber else None,
    )
    return Worker(settings, store, blobs, queue, manager=manager, worker_id="w-test", **kw)


def enqueue_generation(store, queue, texts=TEXTS, voice_id="fake_a"):
    gen, segs = store.insert_generation(text=" ".join(texts), voice_id=voice_id, segments=list(texts))
    for s in segs:
        queue.enqueue(
            "generate_segment",
            {"generation_id": gen["id"], "segment_id": s["id"], "rev": s["rev"]},
            engine="fake",
            generation_id=gen["id"],
            segment_id=s["id"],
        )
    return gen, segs


def test_generation_runs_every_segment_to_done(settings, store, blobs, queue):
    gen, segs = enqueue_generation(store, queue)
    w = make_worker(settings, store, blobs, queue)
    assert w.drain() == 5
    done = store.list_segments(gen["id"])
    assert [s["status"] for s in done] == ["done"] * 5
    assert all(s["take"] == 1 and s["duration_s"] > 0 and blobs.exists(s["audio_blob"]) for s in done)
    assert done[0]["duration_s"] < done[2]["duration_s"]
    info = sf.info(str(blobs.local_path(done[0]["audio_blob"])))
    assert (info.samplerate, info.channels, info.subtype) == (24000, 1, "PCM_16")
    assert store.get_generation(gen["id"])["status"] == "done"
    evs = store.events_after(gen["id"])
    statuses = [(e["payload"]["segment_id"], e["payload"]["status"]) for e in evs if e["type"] == "segment"]
    assert [st for sid, st in statuses if sid == segs[0]["id"]] == ["queued", "generating", "done"]
    assert evs[-1]["payload"]["status"] == "done"
    assert queue.depth() == 0


def test_failure_isolated_partial(settings, store, blobs, queue):
    gen, segs = enqueue_generation(store, queue)
    w = make_worker(settings, store, blobs, queue, factory=Recorder(fail_on_index=2))  # 0-based: the 3rd segment
    w.drain()
    result = store.list_segments(gen["id"])
    assert [s["status"] for s in result] == ["done", "done", "failed", "done", "done"]
    assert result[2]["error"] and result[2]["audio_blob"] is None
    assert store.get_generation(gen["id"])["status"] == "partial"
    failed_jobs = store.fetch_all("SELECT * FROM jobs WHERE status = 'failed'")
    assert [j["segment_id"] for j in failed_jobs] == [segs[2]["id"]]


def test_stale_rev_result_discarded(settings, store, blobs, queue):
    gen, segs = enqueue_generation(store, queue, texts=["Original text."])
    sid = segs[0]["id"]

    class EditDuringSynth(FakeEngine):
        def synthesize(self, text, voice, *, speed=1.0, seed=None):
            out = super().synthesize(text, voice, speed=speed, seed=seed)
            store.update_segment(sid, text="Edited text.", rev=2, status="queued")  # the API edits meanwhile
            return out

    w = make_worker(settings, store, blobs, queue, factory=lambda name: EditDuringSynth())
    w.drain()
    seg = store.get_segment(sid)
    assert (seg["status"], seg["rev"], seg["take"], seg["audio_blob"]) == ("queued", 2, 0, None)
    assert not list(blobs.root.rglob("*.wav"))  # the stale take was deleted
    # a job carrying an old rev is dropped without touching the segment
    queue.enqueue("generate_segment", {"segment_id": sid, "rev": 1}, engine="fake", segment_id=sid)
    w.drain()
    assert store.get_segment(sid)["status"] == "queued"


def test_regenerate_replaces_old_take(settings, store, blobs, queue):
    gen, segs = enqueue_generation(store, queue, texts=["Once."])
    w = make_worker(settings, store, blobs, queue)
    w.drain()
    first = store.get_segment(segs[0]["id"])["audio_blob"]
    seg = store.update_segment(segs[0]["id"], rev=2, status="queued")
    queue.enqueue("generate_segment", {"segment_id": seg["id"], "rev": 2}, engine="fake", segment_id=seg["id"])
    w.drain()
    seg = store.get_segment(seg["id"])
    assert seg["take"] == 2 and seg["audio_blob"] != first
    assert blobs.exists(seg["audio_blob"]) and not blobs.exists(first)


def test_cancelled_generation_skips_and_abandons(settings, store, blobs, queue):
    gen, segs = enqueue_generation(store, queue, texts=["A.", "B."])

    class CancelDuringSynth(FakeEngine):
        def synthesize(self, text, voice, *, speed=1.0, seed=None):
            out = super().synthesize(text, voice, speed=speed, seed=seed)
            store.update_generation(gen["id"], status="cancelled")
            queue.cancel_for_generation(gen["id"])
            return out

    w = make_worker(settings, store, blobs, queue, factory=lambda name: CancelDuringSynth())
    w.drain()
    assert store.get_generation(gen["id"])["status"] == "cancelled"
    assert [s["status"] for s in store.list_segments(gen["id"])] == ["queued", "queued"]
    assert not list(blobs.root.rglob("*.wav"))


def test_idle_unload_after_timeout(settings, store, blobs, queue, client):
    clock = [1000.0]
    s = settings.model_copy(update={"idle_unload_s": 300})
    rec = Recorder()
    manager = EngineManager(s, engine_factory=rec, clock=lambda: clock[0])
    w = Worker(s, store, blobs, queue, manager=manager, worker_id="w-idle")
    enqueue_generation(store, queue, texts=["Hi."])
    w.drain()
    assert manager.loaded_engine == "fake"
    w.heartbeat()
    assert client.get("/api/health").json()["loaded_engine"] == "fake"
    clock[0] += 299
    assert not manager.maybe_unload_idle()
    clock[0] += 2
    assert manager.maybe_unload_idle()
    assert manager.loaded_engine is None and rec.engines["fake"].unload_count == 1
    assert store.worker_status()["loaded_engine"] is None  # the unload wrote a heartbeat
    assert client.get("/api/health").json()["loaded_engine"] is None


def test_engine_switch_unloads_first(settings):
    s = settings.model_copy(update={"engines": "fake,kokoro,qwen3tts"})
    rec = Recorder()
    asr_log = []

    class TrackedASR(FakeTranscriber):
        def load(self):
            asr_log.append("load asr")
            rec.log.append("load asr")

        def unload(self):
            rec.log.append("unload asr")

    m = EngineManager(s, engine_factory=rec, transcriber_factory=lambda n: TrackedASR())
    m.tts("kokoro")
    m.tts("kokoro")  # already loaded: no reload
    m.tts("qwen3tts")
    m.transcriber()
    m.tts("kokoro")
    assert rec.log == [
        "load kokoro",
        "unload kokoro",
        "load qwen3tts",
        "unload qwen3tts",
        "load asr",
        "unload asr",
        "load kokoro",
    ]
    assert m.loaded_engine == "kokoro"


def test_disabled_engine_is_refused_unless_fake(settings):
    m = EngineManager(settings.model_copy(update={"engines": "kokoro"}), engine_factory=Recorder())
    with pytest.raises(EngineUnavailable):
        m.tts("qwen3tts")
    fake_only = EngineManager(settings, engine_factory=Recorder())
    assert fake_only.resolve_tts("kokoro") == "fake"  # VOICELOOM_ENGINES=fake runs everything on fake


def _sample_voice(store, blobs, transcript=None, seconds=30.0):
    voice = store.insert_voice(name="Me", kind="cloned", engine="fake", language="en", transcript=transcript)
    key = f"voices/{voice['id']}/sample.wav"
    blobs.put(key, wav_bytes(voice_like(seconds, sr=24000), 24000))
    return store.update_voice(voice["id"], sample_blob=key)


def test_prepare_voice_transcribes_when_no_transcript(settings, store, blobs, queue):
    calls = []

    class CountingASR(FakeTranscriber):
        def transcribe(self, audio, language=None, *, words=False):
            calls.append(audio)
            return super().transcribe(audio, language, words=words)

    voice = _sample_voice(store, blobs)
    queue.enqueue("prepare_voice", {"voice_id": voice["id"]}, priority=PRIORITY_VOICE, engine="fake")
    w = make_worker(settings, store, blobs, queue, transcriber=CountingASR())
    w.drain()
    v = store.get_voice(voice["id"])
    assert len(calls) == 1
    assert v["status"] == "ready" and v["error"] is None
    assert v["transcript"].startswith("This is a fake transcript") and v["ref_text"]
    assert v["artifacts_blob"] == f"voices/{voice['id']}/"
    ref = sf.info(str(blobs.local_path(f"voices/{voice['id']}/ref.wav")))
    assert ref.samplerate == 24000 and 5 <= ref.duration <= 30
    meta = json.loads(blobs.get(f"voices/{voice['id']}/ref.json"))
    assert meta["ref_text"] == v["ref_text"]
    # prepare_voice no longer loads a TTS engine (ARCHITECTURE: length check only) and frees Whisper afterwards
    assert not blobs.exists(f"voices/{voice['id']}/engine/ref.json")
    assert w.manager.loaded_engine is None


def test_prepare_voice_typed_transcript_still_cuts_a_short_whisper_window(settings, store, blobs, queue):
    """T-29: a 60 s sample with a typed transcript gives a ~15 s ref.wav whose ref_text is the Whisper words
    in that window; the typed transcript is kept as metadata only."""
    calls = []
    asr_text = " ".join(f"Heard sentence number {i} of the sample." for i in range(12))

    class CountingASR(FakeTranscriber):
        def transcribe(self, audio, language=None, *, words=False):
            calls.append(audio)
            return super().transcribe(audio, language, words=words)

    voice = _sample_voice(store, blobs, transcript="The exact words I typed.", seconds=60)
    queue.enqueue("prepare_voice", {"voice_id": voice["id"]}, priority=PRIORITY_VOICE)
    make_worker(settings, store, blobs, queue, transcriber=CountingASR(text=asr_text)).drain()
    v = store.get_voice(voice["id"])
    assert len(calls) == 1 and v["status"] == "ready"
    assert v["transcript"] == "The exact words I typed."
    ref = sf.info(str(blobs.local_path(f"voices/{voice['id']}/ref.wav")))
    assert settings.clone_ref_min_s <= ref.duration <= settings.clone_ref_max_s  # FR-3's preferred range
    meta = json.loads(blobs.get(f"voices/{voice['id']}/ref.json"))
    assert meta["end_s"] - meta["start_s"] == pytest.approx(ref.duration, abs=0.01)
    # ref_text is exactly the recognised words inside the window (FR-2), not the typed transcript.
    heard = FakeTranscriber(text=asr_text).transcribe(blobs.local_path(voice["sample_blob"]), words=True)
    window = [
        w.text
        for seg in heard.segments
        for w in seg.words
        if w.start_s >= meta["start_s"] - 1e-6 and w.end_s <= meta["end_s"] + 1e-6
    ]
    assert v["ref_text"] == meta["ref_text"] == " ".join(window)
    assert meta["method"] == "sentences" and v["ref_text"].endswith(".")
    assert "typed" not in v["ref_text"]


def test_pick_reference_window_never_exceeds_target_plus_slack():
    from voiceloom.engines.base import TranscriptSegment as Seg

    sr = 1000
    audio = np.full(90 * sr, 0.1, dtype=np.float32)
    segs = [Seg(start_s=i * 9.0, end_s=i * 9.0 + 8.8, text=f"s{i}") for i in range(10)]
    start, end, _ = pick_reference_window(segs, audio, sr, target_s=15)
    assert end - start <= 16.0


def test_reference_text_matches_a_trimmed_long_segment():
    """T-34: one Whisper segment longer than the limit is cut on a word boundary, and ref_text keeps only the
    words inside the cut (before, the audio was cut but the whole segment's text was kept)."""
    from voiceloom.engines.base import TranscriptSegment as Seg

    sr = 1000
    audio = np.full(60 * sr, 0.1, dtype=np.float32)
    words = [f"w{i}" for i in range(40)]  # 40 words over 40 s: one per second
    start, end, text = pick_reference_window([Seg(start_s=0.0, end_s=40.0, text=" ".join(words))], audio, sr, 15)
    assert start == 0.0 and end <= 16.0
    assert text == " ".join(words[:16])  # 16 of 40 words for 16 of 40 seconds
    assert end == 16.0


def test_reference_window_uses_word_timestamps_when_given():
    from dataclasses import dataclass, field

    @dataclass
    class WordSeg:
        start_s: float
        end_s: float
        text: str
        words: list = field(default_factory=list)

    sr = 1000
    audio = np.full(60 * sr, 0.1, dtype=np.float32)
    # Uneven words: the first 10 words take 1.5 s each, the rest 0.25 s each.
    words, t = [], 0.0
    for i in range(30):
        d = 1.5 if i < 10 else 0.25
        words.append({"start_s": t, "end_s": t + d, "text": f"w{i}"})
        t += d
    seg = WordSeg(start_s=0.0, end_s=t, text=" ".join(w["text"] for w in words), words=words)
    start, end, text = pick_reference_window([seg], audio, sr, 10)  # limit 11 s
    kept = [w for w in words if w["end_s"] <= 11]
    assert end == kept[-1]["end_s"] and text == " ".join(w["text"] for w in kept)


def test_reference_window_prefers_whole_segments_over_a_trim():
    from voiceloom.engines.base import TranscriptSegment as Seg

    sr = 1000
    audio = np.full(90 * sr, 0.1, dtype=np.float32)
    segs = [
        Seg(start_s=0.0, end_s=30.0, text=" ".join(f"long{i}" for i in range(30))),
        Seg(start_s=30.0, end_s=37.0, text="Short one."),
        Seg(start_s=37.0, end_s=44.0, text="Short two."),
    ]
    assert pick_reference_window(segs, audio, sr, 15) == (30.0, 44.0, "Short one. Short two.")


def test_prepare_voice_failure_marks_voice_failed(settings, store, blobs, queue):
    voice = store.insert_voice(name="Bad", kind="cloned", engine="fake", sample_blob="voices/missing/sample.wav")
    jid = queue.enqueue("prepare_voice", {"voice_id": voice["id"]}, priority=PRIORITY_VOICE)
    make_worker(settings, store, blobs, queue).drain()
    assert store.get_voice(voice["id"])["status"] == "failed"
    assert queue.get(jid)["status"] == "failed"


def test_cloned_voice_generation_uses_reference(settings, store, blobs, queue):
    seen = []

    class SeeVoice(FakeEngine):
        def synthesize(self, text, voice, *, speed=1.0, seed=None):
            seen.append(voice)
            return super().synthesize(text, voice, speed=speed, seed=seed)

    voice = _sample_voice(store, blobs, transcript="Words.", seconds=12)
    queue.enqueue("prepare_voice", {"voice_id": voice["id"]}, priority=PRIORITY_VOICE)
    gen, _ = enqueue_generation(store, queue, texts=["Cloned speech."], voice_id=voice["id"])
    make_worker(settings, store, blobs, queue, factory=lambda n: SeeVoice()).drain()
    assert store.get_generation(gen["id"])["status"] == "done"
    assert (seen[0] / "ref.wav").is_file()


def test_preview_voice_writes_blob(settings, store, blobs, queue):
    queue.enqueue("preview_voice", {"voice_id": "fake_a", "engine": "fake"}, priority=PRIORITY_VOICE)
    make_worker(settings, store, blobs, queue).drain()
    assert sf.info(str(blobs.local_path("previews/fake/fake_a.wav"))).duration > 1


def test_pick_reference_window_prefers_target_length():
    from voiceloom.engines.base import TranscriptSegment as Seg

    sr = 1000
    audio = np.full(60 * sr, 0.1, dtype=np.float32)
    segs = [Seg(start_s=i * 5.0, end_s=i * 5.0 + 4.5, text=f"s{i}") for i in range(12)]
    start, end, text = pick_reference_window(segs, audio, sr, target_s=15)
    assert 12 <= end - start <= 18
    assert text.startswith("s") and len(text.split()) >= 3
    assert pick_reference_window([], audio, sr, 15) == (0.0, 15, "")


def test_heartbeat_updates_worker_status(settings, store, blobs, queue):
    s = settings.model_copy(update={"heartbeat_s": 0.05})
    w = make_worker(s, store, blobs, queue)
    w.start_heartbeat()
    first = store.worker_status()
    assert first["worker_id"] == "w-test" and first["pid"] == os.getpid() and first["state"] == "idle"
    assert first["rss_mb"] and first["rss_mb"] > 10
    time.sleep(0.2)
    w.stop_event.set()
    assert store.worker_status()["last_seen"] > first["last_seen"]


def test_orphan_requeued_at_start_then_finishes(settings, store, blobs, queue):
    gen, segs = enqueue_generation(store, queue, texts=["Crash me."])
    store.write_heartbeat(
        worker_id="w-dead", pid=999_999, state="generating", loaded_engine="fake", current_job_id=None
    )
    queue.claim("w-dead", "fake")
    store.update_segment(segs[0]["id"], status="generating")
    w = make_worker(settings, store, blobs, queue)
    assert w.recover() == (1, 0)
    w.drain()
    assert store.get_segment(segs[0]["id"])["status"] == "done"
    assert store.get_generation(gen["id"])["status"] == "done"


def test_orphan_out_of_attempts_fails_segment(settings, store, blobs, queue):
    gen, segs = enqueue_generation(store, queue, texts=["Crash me twice."])
    for dead in ("w-dead-1", "w-dead-2"):
        queue.claim(dead, "fake")
        if dead == "w-dead-1":
            queue.requeue_orphans(set(), settings.job_max_attempts)
    w = make_worker(settings, store, blobs, queue)
    assert w.recover() == (0, 1)
    seg = store.get_segment(segs[0]["id"])
    assert seg["status"] == "failed" and seg["error"]
    assert store.get_generation(gen["id"])["status"] == "failed"


def test_live_other_worker_jobs_not_requeued(settings, store, blobs, queue):
    enqueue_generation(store, queue, texts=["Busy."])
    store.write_heartbeat(worker_id="w-other", pid=os.getppid(), state="generating", loaded_engine="fake",
                          current_job_id=None)  # fmt: skip
    queue.claim("w-other", "fake")
    assert make_worker(settings, store, blobs, queue).recover() == (0, 0)


def test_prune_events_and_jobs(settings, store, blobs, queue):
    gen, _ = enqueue_generation(store, queue, texts=["Old."])
    make_worker(settings, store, blobs, queue).drain()
    old = (datetime.now(UTC) - timedelta(days=10)).isoformat()
    store.execute("UPDATE events SET created_at = ?", (old,))
    store.execute("UPDATE jobs SET finished_at = ?", (old,))
    make_worker(settings, store, blobs, queue).prune()
    assert store.events_after(gen["id"]) == []
    assert store.fetch_one("SELECT COUNT(*) AS n FROM jobs")["n"] == 0


def test_sigterm_finishes_current_job_then_exits(settings, tmp_path):
    store = SqliteMetadataStore(settings.db_path)
    store.init_schema()
    from voiceloom.queue.sqlite import SqliteJobQueue

    queue = SqliteJobQueue(store)
    gen, segs = enqueue_generation(store, queue, texts=["First.", "Second."])
    env = {
        **os.environ,
        "VOICELOOM_DATA": str(settings.data),
        "VOICELOOM_ENGINES": "fake",
        "VOICELOOM_STOCK_ENGINE": "fake",
        "VOICELOOM_FAKE_DELAY_S": "1.0",
        "VOICELOOM_WORKER_POLL_MS": "50",
        "VOICELOOM_WORKER_NICE": "0",
    }
    proc = subprocess.Popen([sys.executable, "-m", "voiceloom.worker"], env=env, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 15
        while store.get_segment(segs[0]["id"])["status"] != "generating":
            assert time.monotonic() < deadline, "worker never started the job"
            assert proc.poll() is None, proc.stderr.read().decode()
            time.sleep(0.02)
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=15) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
    assert store.get_segment(segs[0]["id"])["status"] == "done"  # the current job finished
    assert store.get_segment(segs[1]["id"])["status"] == "queued"  # and nothing new was started
    hb = store.worker_status()
    assert hb["pid"] == proc.pid and hb["loaded_engine"] is None
    store.close()


# -- review fixes: never leave a segment `generating` / a voice `preparing` ----------------------------
def test_blob_write_failure_marks_segment_failed(settings, store, blobs, queue, monkeypatch):
    gen, segs = enqueue_generation(store, queue, texts=["Disk full."])
    real_put = blobs.put

    def broken_put(key, data):
        if key.startswith("segments/"):
            raise OSError("No space left on device")
        return real_put(key, data)

    monkeypatch.setattr(blobs, "put", broken_put)
    make_worker(settings, store, blobs, queue).drain()
    seg = store.get_segment(segs[0]["id"])
    assert seg["status"] == "failed" and "No space" in seg["error"]
    assert store.fetch_one("SELECT status FROM jobs")["status"] == "failed"
    assert store.get_generation(gen["id"])["status"] == "failed"


def test_commit_failure_marks_segment_failed(settings, store, blobs, queue, monkeypatch):
    gen, segs = enqueue_generation(store, queue, texts=["Commit me."])
    real_update = store.update_segment

    def broken_update(segment_id, **fields):
        if fields.get("status") == "done":
            raise RuntimeError("database is locked")
        return real_update(segment_id, **fields)

    monkeypatch.setattr(store, "update_segment", broken_update)
    make_worker(settings, store, blobs, queue).drain()
    seg = store.get_segment(segs[0]["id"])
    assert seg["status"] == "failed" and "locked" in seg["error"]
    assert not list(blobs.root.rglob("segments/**/*.wav"))  # the orphan take was removed


def test_prepare_voice_commit_failure_marks_voice_failed(settings, store, blobs, queue, monkeypatch):
    voice = _sample_voice(store, blobs, transcript="Words.", seconds=12)
    jid = queue.enqueue("prepare_voice", {"voice_id": voice["id"]}, priority=PRIORITY_VOICE)
    real_update = store.update_voice

    def broken_update(voice_id, **fields):
        if fields.get("status") == "ready":
            raise RuntimeError("database is locked")
        return real_update(voice_id, **fields)

    monkeypatch.setattr(store, "update_voice", broken_update)
    make_worker(settings, store, blobs, queue).drain()
    assert store.get_voice(voice["id"])["status"] == "failed"
    assert queue.get(jid)["status"] == "failed"


def _crash_mid_segment(store, queue, texts):
    """A worker claims the first job, marks its segment generating, then dies."""
    gen, segs = enqueue_generation(store, queue, texts=texts)
    store.write_heartbeat(worker_id="w-dead", pid=999_999, state="generating", loaded_engine="fake",
                          current_job_id=None)  # fmt: skip
    job = queue.claim("w-dead", "fake")
    store.update_segment(job["segment_id"], status="generating")
    return gen, job["segment_id"]


def test_crash_then_cancel_then_restart_requeues_segment(settings, store, blobs, queue, client):
    gen, sid = _crash_mid_segment(store, queue, ["A.", "B."])
    assert client.post(f"/api/generations/{gen['id']}/cancel").status_code == 200
    assert store.get_segment(sid)["status"] == "generating"  # its (dead) job still looks running
    w = make_worker(settings, store, blobs, queue)
    w.recover()
    w.drain()  # the re-queued job is discarded (cancelled) and hands the segment back
    assert store.get_segment(sid)["status"] == "queued"
    other = [s for s in store.list_segments(gen["id"]) if s["id"] != sid][0]
    client.post(f"/api/generations/{gen['id']}/segments/{other['id']}/regenerate")
    w.drain()
    assert [s["status"] for s in store.list_segments(gen["id"])] == ["done", "done"]
    assert store.get_generation(gen["id"])["status"] == "done"


def test_cancel_after_orphan_requeue_releases_generating_segment(settings, store, blobs, queue, client):
    gen, sid = _crash_mid_segment(store, queue, ["A.", "B."])
    make_worker(settings, store, blobs, queue).recover()  # job re-queued, segment still `generating`
    client.post(f"/api/generations/{gen['id']}/cancel")  # drops the re-queued job
    assert store.get_segment(sid)["status"] == "queued"
    assert store.get_generation(gen["id"])["status"] == "cancelled"


def test_resume_requeues_segment_stranded_generating(settings, store, blobs, queue, client):
    gen, segs = enqueue_generation(store, queue, texts=["A.", "B."])
    queue.cancel_for_generation(gen["id"])
    store.update_generation(gen["id"], status="cancelled")
    store.update_segment(segs[0]["id"], status="generating")  # stranded: no job behind it
    client.post(f"/api/generations/{gen['id']}/segments/{segs[1]['id']}/regenerate")
    assert store.get_segment(segs[0]["id"])["status"] == "queued"
    make_worker(settings, store, blobs, queue).drain()
    assert [s["status"] for s in store.list_segments(gen["id"])] == ["done", "done"]


# -- review fix: `downloading` while an uncached model loads ----------------------------------------------
def _state_recorder(m):
    seen = []
    m.on_state = lambda: seen.append(m.state)
    return seen


def test_manager_reports_downloading_when_the_model_is_not_cached(settings):
    class NotCached(FakeEngine):
        def is_cached(self):
            return False

        def load(self):
            states.append(m.state)
            super().load()

    states: list[str] = []
    m = EngineManager(settings, engine_factory=lambda n: NotCached())
    seen = _state_recorder(m)
    m.tts("fake")
    assert states == ["downloading"]
    assert seen[0] == "downloading" and m.state == "idle"


def test_manager_reports_loading_when_the_model_is_cached(settings):
    class Cached(FakeEngine):
        def is_cached(self):
            return True

        def load(self):
            states.append(m.state)

    states: list[str] = []
    m = EngineManager(settings, engine_factory=lambda n: Cached())
    m.tts("fake")
    assert states == ["loading"]
    plain = EngineManager(settings, engine_factory=Recorder())  # no is_cached(): assume cached
    plain_seen = _state_recorder(plain)
    plain.tts("fake")
    assert plain_seen[0] == "loading"


def test_manager_factory_error_resets_state_to_idle(settings):
    def broken(name):
        raise RuntimeError("bad engine config")

    m = EngineManager(settings, engine_factory=broken)
    with pytest.raises(RuntimeError, match="bad engine config"):
        m.tts("fake")
    assert m.state == "idle" and m.loaded_engine is None


def test_hf_cached_is_false_for_an_uncached_snapshot(tmp_path, monkeypatch):
    from voiceloom.engines.base import hf_cached

    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    import huggingface_hub.constants as c

    monkeypatch.setattr(c, "HF_HUB_CACHE", str(tmp_path / "hub"))
    assert hf_cached("voiceloom/not-a-real-repo", "0" * 40) is False
    rev = "a" * 40
    snap = tmp_path / "hub" / "models--voiceloom--cached-repo" / "snapshots" / rev
    snap.mkdir(parents=True)
    (snap / "config.json").write_text("{}")
    assert hf_cached("voiceloom/cached-repo", rev) is True


# -- prepare_voice v2: whole-sentence windows, transcript.json, re-pick, seed (FR-2..FR-6, FR-11) ---------------
TWELVE = " ".join(f"Heard sentence number {i} of the sample." for i in range(12))


class CountingTranscriber(FakeTranscriber):
    def __init__(self, *, drop_words=False, **kw):
        super().__init__(**kw)
        self.calls = []
        self.drop_words = drop_words

    def transcribe(self, audio, language=None, *, words=False):
        self.calls.append(words)
        return super().transcribe(audio, language, words=words and not self.drop_words)


def _prepare(settings, store, blobs, queue, voice_id, asr, recorder=None, **payload):
    queue.enqueue("prepare_voice", {"voice_id": voice_id, **payload}, priority=PRIORITY_VOICE)
    make_worker(settings, store, blobs, queue, factory=recorder or Recorder(), transcriber=asr).drain()
    v = store.get_voice(voice_id)
    ref = json.loads(blobs.get(f"voices/{voice_id}/ref.json"))
    return v, ref


def test_prepare_voice_writes_transcript_and_ref_v2(settings, store, blobs, queue):
    voice = _sample_voice(store, blobs, seconds=60)
    asr = CountingTranscriber(text=TWELVE)
    v, ref = _prepare(settings, store, blobs, queue, voice["id"], asr)
    assert v["status"] == "ready" and asr.calls == [True]
    tr = json.loads(blobs.get(f"voices/{voice['id']}/transcript.json"))
    assert [s["index"] for s in tr["sentences"]] == list(range(12))
    assert set(tr["sentences"][0]) == {"index", "start_s", "end_s", "text"}
    assert tr["sentences"][3]["text"] == "Heard sentence number 3 of the sample."
    assert ref["method"] == "sentences" and ref["version"] == 2
    assert 0 <= ref["start_sentence"] <= ref["end_sentence"] < 12
    expected = " ".join(s["text"] for s in tr["sentences"][ref["start_sentence"] : ref["end_sentence"] + 1])
    assert ref["ref_text"] == v["ref_text"] == expected
    assert ref["seed"] == v["seed"] and 0 <= v["seed"] < 2**31
    assert settings.clone_ref_min_s <= ref["end_s"] - ref["start_s"] <= settings.clone_ref_max_s


def test_prepare_voice_falls_back_without_words(settings, store, blobs, queue):
    """AC-3: Whisper returned no words, so the segment picker runs and ref.json says so."""
    voice = _sample_voice(store, blobs, seconds=60)
    v, ref = _prepare(settings, store, blobs, queue, voice["id"], CountingTranscriber(text=TWELVE, drop_words=True))
    assert v["status"] == "ready" and v["ref_text"]
    assert ref["method"] == "segments"
    assert ref["start_sentence"] is None and ref["end_sentence"] is None
    assert ref["ref_text"] == v["ref_text"] and ref["seed"] == v["seed"]
    assert ref["end_s"] - ref["start_s"] <= settings.clone_ref_s + 1.0 + 1e-6


def test_prepare_voice_start_sentence_reuses_transcript(settings, store, blobs, queue):
    voice = _sample_voice(store, blobs, seconds=60)
    asr = CountingTranscriber(text=TWELVE)
    _prepare(settings, store, blobs, queue, voice["id"], asr)
    tr = json.loads(blobs.get(f"voices/{voice['id']}/transcript.json"))
    store.update_voice(voice["id"], status="preparing")
    v, ref = _prepare(settings, store, blobs, queue, voice["id"], asr, start_sentence=3)
    assert asr.calls == [True]  # no second transcription
    assert v["status"] == "ready"
    assert ref["start_sentence"] == 3 and ref["end_sentence"] >= 3 and ref["method"] == "sentences"
    assert tr["sentences"][3]["start_s"] - 0.15 - 1e-6 <= ref["start_s"] <= tr["sentences"][3]["start_s"]
    assert ref["ref_text"].startswith("Heard sentence number 3 ")
    assert ref["end_s"] - ref["start_s"] <= settings.clone_ref_max_s
    ref_wav = sf.info(str(blobs.local_path(f"voices/{voice['id']}/ref.wav")))
    assert ref_wav.duration == pytest.approx(ref["end_s"] - ref["start_s"], abs=1 / 24000 + 1e-6)


def test_prepare_voice_start_sentence_transcribes_when_transcript_missing(settings, store, blobs, queue):
    voice = _sample_voice(store, blobs, seconds=60)
    asr = CountingTranscriber(text=TWELVE)
    v, ref = _prepare(settings, store, blobs, queue, voice["id"], asr, start_sentence=5)
    assert asr.calls == [True] and v["status"] == "ready" and ref["start_sentence"] == 5
    assert blobs.exists(f"voices/{voice['id']}/transcript.json")


def test_prepare_voice_start_sentence_out_of_range_fails(settings, store, blobs, queue):
    voice = _sample_voice(store, blobs, seconds=60)
    queue.enqueue("prepare_voice", {"voice_id": voice["id"], "start_sentence": 99}, priority=PRIORITY_VOICE)
    make_worker(settings, store, blobs, queue, transcriber=CountingTranscriber(text=TWELVE)).drain()
    v = store.get_voice(voice["id"])
    assert v["status"] == "failed" and "99" in v["error"]


def test_repick_of_a_short_last_sentence_keeps_a_ready_voice(settings, store, blobs, queue):
    """A last sentence of about 2 s can't be extended past the sample's end: the re-pick is refused before
    ref.wav is written, so the ready voice keeps its old reference and stays ready."""
    voice = _sample_voice(store, blobs, seconds=60)
    asr = CountingTranscriber(text=TWELVE)
    _prepare(settings, store, blobs, queue, voice["id"], asr)
    prefix = f"voices/{voice['id']}"
    sentences = [
        {"index": 0, "start_s": 0.5, "end_s": 14.0, "text": "A long first sentence."},
        {"index": 1, "start_s": 58.0, "end_s": 59.9, "text": "Short."},
    ]
    blobs.put(f"{prefix}/transcript.json", json.dumps({"language": "en", "sentences": sentences}).encode())
    before = (blobs.get(f"{prefix}/ref.wav"), blobs.get(f"{prefix}/ref.json"), store.get_voice(voice["id"])["ref_text"])
    store.update_voice(voice["id"], status="preparing")
    queue.enqueue(
        "prepare_voice",
        {"voice_id": voice["id"], "start_sentence": 1, "previous_status": "ready"},
        priority=PRIORITY_VOICE,
    )
    make_worker(settings, store, blobs, queue, transcriber=asr).drain()
    v = store.get_voice(voice["id"])
    assert v["status"] == "ready" and v["error"] is None
    assert (blobs.get(f"{prefix}/ref.wav"), blobs.get(f"{prefix}/ref.json"), v["ref_text"]) == before
    assert asr.calls == [True]  # the stored transcript was reused


def test_prepare_voice_fills_a_missing_seed_and_keeps_an_existing_one(settings, store, blobs, queue):
    fresh = _sample_voice(store, blobs, seconds=30)
    assert fresh["seed"] is None
    v, ref = _prepare(settings, store, blobs, queue, fresh["id"], CountingTranscriber())
    assert v["seed"] is not None and 0 <= v["seed"] < 2**31 and ref["seed"] == v["seed"]
    kept = store.update_voice(_sample_voice(store, blobs, seconds=30)["id"], seed=1234)
    v2, ref2 = _prepare(settings, store, blobs, queue, kept["id"], CountingTranscriber())
    assert v2["seed"] == 1234 and ref2["seed"] == 1234


def test_prepare_voice_never_loads_a_tts_engine(settings, store, blobs, queue):
    rec = Recorder()
    voice = _sample_voice(store, blobs, seconds=60)
    v, _ = _prepare(settings, store, blobs, queue, voice["id"], CountingTranscriber(text=TWELVE), recorder=rec)
    store.update_voice(voice["id"], status="preparing")
    _prepare(settings, store, blobs, queue, voice["id"], CountingTranscriber(text=TWELVE), recorder=rec,
             start_sentence=2)  # fmt: skip
    assert v["status"] == "ready" and rec.log == [] and rec.engines == {}


def test_whisper_maps_words_defensively():
    from types import SimpleNamespace

    from voiceloom.engines.whisper import WhisperTranscriber

    seg_words = [
        {"word": " Hello", "start": 0.0, "end": 0.4},
        {"text": "there.", "start": "0.5", "end": 0.9},
        {"word": "", "start": 1.0, "end": 1.1},  # empty
        {"word": "bad", "start": None, "end": 1.2},  # untimed
        SimpleNamespace(word="obj", start=1.3, end=1.5),
    ]
    out = SimpleNamespace(
        text="Hello there.",
        language="en",
        segments=[{"start": 0.0, "end": 1.6, "text": " Hello there.", "words": seg_words}],
    )
    seen = {}

    class Model:
        def generate(self, path, **kw):
            seen.update(kw)
            return out

    asr = WhisperTranscriber()
    asr._model = Model()
    r = asr.transcribe("x.wav", "en-us", words=True)
    assert seen["word_timestamps"] is True and seen["language"] == "en"
    assert [(w.text, w.start_s, w.end_s) for w in r.segments[0].words] == [
        ("Hello", 0.0, 0.4), ("there.", 0.5, 0.9), ("obj", 1.3, 1.5),
    ]  # fmt: skip
    seen.clear()
    plain = asr.transcribe("x.wav", None)
    assert "word_timestamps" not in seen and plain.segments[0].words == ()
