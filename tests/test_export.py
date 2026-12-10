"""Export Builder (FR-14, AC-8, ADR-0006)."""

from __future__ import annotations

import json
import subprocess
import threading

import numpy as np
import pytest
import soundfile as sf

from voiceloom.audio import io
from voiceloom.audio.export import (
    FORMATS,
    build_exports,
    concatenate,
    export_key,
    invalidate,
    segments_hash,
    srt,
)
from voiceloom.errors import AppError

SR = 24000
_n = [0]


def _id() -> str:
    _n[0] += 1
    return f"01ARZ3NDEKTSV4RRFFQ69G{_n[0]:04d}"


class StubStore:
    """The slice of the MetadataStore the builder uses (this branch predates the SQLite store)."""

    def __init__(self) -> None:
        self.generations: dict[str, dict] = {}
        self.segments: dict[str, dict] = {}
        self.exports: dict[tuple[str, str], dict] = {}
        self._tick = 0

    def insert_generation(self, *, text, voice_id, segments, title="", settings=None):
        gid = _id()
        self.generations[gid] = {
            "id": gid,
            "title": title,
            "voice_id": voice_id,
            "text": text,
            "settings_json": json.dumps(settings or {}),
            "status": "queued",
        }
        for i, piece in enumerate(segments, start=1):
            t, brk, pause = (piece, None, None) if isinstance(piece, str) else piece
            sid = _id()
            self.segments[sid] = {
                "id": sid,
                "generation_id": gid,
                "idx": float(i),
                "text": t,
                "status": "queued",
                "audio_blob": None,
                "take": 0,
                "rev": 1,
                "duration_s": None,
                "error": None,
                "brk": brk,
                "pause_after_ms": pause,
            }
        return self.generations[gid], self.list_segments(gid)

    def get_generation(self, gid):
        return self.generations.get(gid)

    def list_segments(self, gid):
        return sorted((dict(s) for s in self.segments.values() if s["generation_id"] == gid), key=lambda s: s["idx"])

    def update_segment(self, sid, **fields):
        self.segments[sid].update(fields)
        return dict(self.segments[sid])

    def upsert_export(self, gid, fmt, blob, digest):
        self._tick += 1
        self.exports[(gid, fmt)] = {
            "generation_id": gid,
            "format": fmt,
            "blob": blob,
            "segments_hash": digest,
            "built_at": str(self._tick),
        }

    def list_exports(self, gid):
        return [dict(r) for (g, _), r in self.exports.items() if g == gid]

    def delete_exports(self, gid):
        keys = [r["blob"] for r in self.list_exports(gid)]
        self.exports = {k: v for k, v in self.exports.items() if k[0] != gid}
        return keys


class DirBlobs:
    """Minimal BlobStore on a folder."""

    def __init__(self, root) -> None:
        self.root = root

    def local_path(self, key):
        return self.root / key

    def put(self, key, data):
        path = self.local_path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, key):
        return self.local_path(key).read_bytes()

    def exists(self, key):
        return self.local_path(key).is_file()

    def delete(self, key):
        self.local_path(key).unlink(missing_ok=True)


@pytest.fixture
def store():
    return StubStore()


@pytest.fixture
def blobs(tmp_path):
    return DirBlobs(tmp_path / "blobs")


def tone(seconds: float, freq: float = 220.0) -> np.ndarray:
    n = int(round(seconds * SR))
    return (0.3 * np.sin(2 * np.pi * freq * np.arange(n) / SR)).astype(np.float32)


def done_generation(store, blobs, durations=(1.0, 2.0, 1.5), pause_ms=300, title="Chapter 1"):
    texts = [f"Sentence number {i}." for i in range(1, len(durations) + 1)]
    gen, segs = store.insert_generation(
        text=" ".join(texts),
        voice_id="af_heart",
        segments=texts,
        title=title,
        settings={"pause_ms": pause_ms},
    )
    for seg, d in zip(segs, durations, strict=True):
        key = f"segments/{gen['id']}/{seg['id']}-1.wav"
        blobs.put(key, io.wav_bytes(tone(d), SR))
        store.update_segment(seg["id"], status="done", audio_blob=key, take=1, duration_s=d)
    return gen, store.list_segments(gen["id"])


def test_wav_duration_and_timings(store, blobs):
    gen, _ = done_generation(store, blobs)
    keys = build_exports(store, blobs, gen["id"], voice="Heart")
    info = sf.info(str(blobs.local_path(keys["wav"])))
    assert (info.samplerate, info.channels, info.subtype) == (SR, 1, "PCM_16")
    assert abs(info.frames - int(5.1 * SR)) <= 1  # 5.1 s ± 1 frame
    doc = json.loads(blobs.get(keys["json"]))
    assert [(s["start"], s["end"]) for s in doc["segments"]] == [(0.0, 1.0), (1.3, 3.3), (3.6, 5.1)]
    assert doc["duration"] == 5.1 and doc["sample_rate"] == SR
    assert doc["generation_id"] == gen["id"] and doc["title"] == "Chapter 1" and doc["voice"] == "Heart"
    assert [s["index"] for s in doc["segments"]] == [1, 2, 3]
    assert doc["segments"][1]["text"] == "Sentence number 2."


def test_pause_is_silence_and_joints_are_faded():
    n = concatenate([tone(1.0), tone(1.0)], SR, 300)
    a, b = n.spans
    assert n.spans == [(0, SR), (SR + 7200, 2 * SR + 7200)]
    assert np.all(n.audio[a[1] : b[0]] == 0)  # the pause belongs to no segment
    fade = int(0.005 * SR)
    raw = tone(1.0)
    assert np.allclose(n.audio[:fade], raw[:fade])  # no fade-in at the very start
    assert abs(n.audio[a[1] - 1]) < 0.01 and abs(n.audio[b[0]]) < 0.01  # faded at the joint
    assert np.allclose(n.audio[a[1] - 2 * fade - 10 : a[1] - fade - 10], raw[-2 * fade - 10 : -fade - 10])


def test_mp3_duration_within_50ms(store, blobs):
    gen, _ = done_generation(store, blobs)
    keys = build_exports(store, blobs, gen["id"])
    mp3 = blobs.local_path(keys["mp3"])
    probe = io.probe(mp3)
    assert "mp3" in probe.format_name
    decoded = io.decode(mp3)
    assert abs(len(decoded) / SR - 5.1) <= 0.05
    assert abs(probe.duration_s - 5.1) <= 0.05


def _ffprobe_stream(path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=bit_rate,sample_rate",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, check=True, text=True,
    )  # fmt: skip
    data = json.loads(out.stdout)
    return {**data["streams"][0], "duration": float(data["format"]["duration"])}


def test_mp3_is_192k_at_44100_and_matches_wav_duration(store, blobs):
    """T-36: the MP3 is 192 kbps as the export menu says (MPEG-1 at 44.1 kHz); the WAV stays at 24 kHz."""
    gen, _ = done_generation(store, blobs)
    keys = build_exports(store, blobs, gen["id"])
    mp3 = _ffprobe_stream(blobs.local_path(keys["mp3"]))
    wav = _ffprobe_stream(blobs.local_path(keys["wav"]))
    assert int(mp3["bit_rate"]) == 192_000
    assert int(mp3["sample_rate"]) == 44_100
    assert int(wav["sample_rate"]) == SR
    assert abs(mp3["duration"] - wav["duration"]) <= 0.05


def test_srt_three_cues(store, blobs):
    gen, _ = done_generation(store, blobs)
    text = blobs.get(build_exports(store, blobs, gen["id"])["srt"]).decode()
    cues = text.strip().split("\n\n")
    assert len(cues) == 3
    assert cues[0].splitlines() == ["1", "00:00:00,000 --> 00:00:01,000", "Sentence number 1."]
    assert cues[1].splitlines()[1] == "00:00:01,300 --> 00:00:03,300"
    assert cues[2].splitlines()[1] == "00:00:03,600 --> 00:00:05,100"


def test_srt_hours_and_whitespace():
    out = srt([(3725.5, 3726.25)], ["multi\nline   text"])
    assert out == "1\n01:02:05,500 --> 01:02:06,250\nmulti line text\n"


def test_segments_hash_stable_and_sensitive(store, blobs):
    gen, segs = done_generation(store, blobs)
    h = segments_hash(segs, 300, SR)
    assert h == segments_hash(list(reversed(segs)), 300, SR)  # same segments, same hash
    assert h == segments_hash([dict(s) for s in store.list_segments(gen["id"])], 300, SR)
    assert h != segments_hash(segs, 400, SR)
    assert h != segments_hash(segs, 300, 22050)
    changed = [dict(s) for s in segs]
    changed[1]["take"] = 2
    assert h != segments_hash(changed, 300, SR)
    moved = [dict(s) for s in segs]
    moved[2]["idx"] = 0.5
    assert h != segments_hash(moved, 300, SR)


def test_export_format_version_is_part_of_the_hash(store, blobs, monkeypatch):
    """T-36: bumping EXPORT_FORMAT_VERSION changes the hash, so exports cached by an older encoder are rebuilt."""
    import voiceloom.audio.export as export_mod

    gen, segs = done_generation(store, blobs)
    assert export_mod.EXPORT_FORMAT_VERSION == 3  # 2 = 192 kbps MP3 at 44.1 kHz; 3 = per-joint pauses (FR-19)
    assert segments_hash(segs, 300, SR) == segments_hash(segs, 300, SR, version=export_mod.EXPORT_FORMAT_VERSION)
    assert segments_hash(segs, 300, SR, version=1) != segments_hash(segs, 300, SR, version=2)

    build_exports(store, blobs, gen["id"])
    calls = []
    real = export_mod.encode_mp3
    monkeypatch.setattr(export_mod, "encode_mp3", lambda *a, **k: calls.append(1) or real(*a, **k))
    build_exports(store, blobs, gen["id"])
    assert calls == []  # cached at the current version
    monkeypatch.setattr(export_mod, "EXPORT_FORMAT_VERSION", export_mod.EXPORT_FORMAT_VERSION + 1)
    build_exports(store, blobs, gen["id"])
    assert calls == [1]  # a new version rebuilds the cached MP3


def test_renaming_the_title_or_voice_rebuilds_the_exports(store, blobs):
    """The timings JSON carries the title and voice name, so they are part of segments_hash."""
    gen, segs = done_generation(store, blobs)
    h = segments_hash(segs, 300, SR, title="Chapter 1", voice="Heart")
    assert h != segments_hash(segs, 300, SR, title="Chapter 2", voice="Heart")
    assert h != segments_hash(segs, 300, SR, title="Chapter 1", voice="Bella")

    first = build_exports(store, blobs, gen["id"], voice="Heart")
    assert json.loads(blobs.get(first["json"]))["title"] == "Chapter 1"
    store.generations[gen["id"]]["title"] = "Chapter 1, revised"
    keys = build_exports(store, blobs, gen["id"], voice="Heart")
    assert json.loads(blobs.get(keys["json"]))["title"] == "Chapter 1, revised"
    keys = build_exports(store, blobs, gen["id"], voice="Heart (renamed)")
    assert json.loads(blobs.get(keys["json"]))["voice"] == "Heart (renamed)"


def test_ffmpeg_failure_does_not_leak_stderr(tmp_path):
    from voiceloom.audio.export import encode_mp3
    from voiceloom.errors import AppError

    fake = tmp_path / "ffmpeg"
    fake.write_text("#!/bin/sh\necho 'cannot open /Users/someone/secret/path.wav' >&2\nexit 1\n")
    fake.chmod(0o755)
    wav = tmp_path / "in.wav"
    wav.write_bytes(io.wav_bytes(tone(0.2), SR))
    with pytest.raises(AppError) as err:
        encode_mp3(wav, ffmpeg=str(fake))
    assert err.value.code == "export_failed" and err.value.status == 500
    assert "secret" not in json.dumps(err.value.details or {}) and "secret" not in err.value.message


def test_cached_until_segment_changes(store, blobs, monkeypatch):
    gen, segs = done_generation(store, blobs)
    first = build_exports(store, blobs, gen["id"])
    assert set(first) == set(FORMATS) and all(blobs.exists(k) for k in first.values())
    assert first["wav"] == export_key(gen["id"], "wav")
    built_at = {r["format"]: r["built_at"] for r in store.list_exports(gen["id"])}

    import voiceloom.audio.export as export_mod

    calls = []
    real = export_mod.encode_mp3
    monkeypatch.setattr(export_mod, "encode_mp3", lambda *a, **k: calls.append(1) or real(*a, **k))
    build_exports(store, blobs, gen["id"])
    assert calls == []  # cached
    assert {r["format"]: r["built_at"] for r in store.list_exports(gen["id"])} == built_at

    key = f"segments/{gen['id']}/{segs[0]['id']}-2.wav"
    blobs.put(key, io.wav_bytes(tone(0.5), SR))
    store.update_segment(segs[0]["id"], audio_blob=key, take=2, duration_s=0.5)
    build_exports(store, blobs, gen["id"])
    assert calls == [1]  # the new take changed segments_hash, so it was rebuilt
    doc = json.loads(blobs.get(first["json"]))
    assert doc["duration"] == 4.6


def test_409_lists_not_ready(store, blobs):
    gen, segs = done_generation(store, blobs)
    store.update_segment(segs[1]["id"], status="failed", error="boom", audio_blob=None)
    with pytest.raises(AppError) as exc:
        build_exports(store, blobs, gen["id"])
    assert exc.value.status == 409 and exc.value.code == "export_not_ready"
    assert exc.value.details == {"not_ready": [{"segment_id": segs[1]["id"], "index": 2, "status": "failed"}]}
    assert store.list_exports(gen["id"]) == []
    with pytest.raises(AppError) as missing:
        build_exports(store, blobs, "01ARZ3NDEKTSV4RRFFQ69G5FAV")
    assert missing.value.status == 404


def test_invalidate_removes_rows_and_files(store, blobs):
    gen, _ = done_generation(store, blobs)
    keys = build_exports(store, blobs, gen["id"])
    invalidate(store, blobs, gen["id"])
    assert store.list_exports(gen["id"]) == []
    assert not any(blobs.exists(k) for k in keys.values())


def test_concurrent_builds_are_serialised(store, blobs, monkeypatch):
    gen, _ = done_generation(store, blobs, durations=(0.5, 0.5))
    import voiceloom.audio.export as export_mod

    active, peak, calls = [0], [0], []
    real = export_mod.encode_mp3
    guard = threading.Lock()

    def counting(*a, **k):
        with guard:
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            calls.append(1)
        try:
            return real(*a, **k)
        finally:
            with guard:
                active[0] -= 1

    monkeypatch.setattr(export_mod, "encode_mp3", counting)
    results = []
    threads = [
        threading.Thread(target=lambda: results.append(build_exports(store, blobs, gen["id"]))) for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 4 and all(r == results[0] for r in results)
    assert peak[0] == 1 and calls == [1]  # one build; the others reused it


# -- script pacing (FR-19, AC-11, AC-12) -----------------------------------------------------------------

AC9_PIECES = [
    ("The Ganga. It flows east.", "line", 350),
    ("Why?", "paragraph", 900),
    ("It waits...", "ellipsis", 800),
    ("and then it floods. Done.", "end", 0),
]


def speechy(words: list[float], gap: float = 0.12) -> np.ndarray:
    """Tone bursts of the given lengths separated by `gap` seconds of silence (like words with pauses)."""
    parts = []
    for k, w in enumerate(words):
        if k:
            parts.append(np.zeros(int(round(gap * SR)), dtype=np.float32))
        parts.append(tone(w))
    return np.concatenate(parts)


def paced_generation(store, blobs, pieces=AC9_PIECES, clips=None):
    clips = clips or [speechy([0.9, 1.1]), tone(0.6), tone(0.9), speechy([1.4, 0.5])]
    gen, segs = store.insert_generation(
        text="x", voice_id="af_heart", segments=pieces, title="Ganga", settings={"pacing": "script"}
    )
    for seg, clip in zip(segs, clips, strict=True):
        key = f"segments/{gen['id']}/{seg['id']}-1.wav"
        blobs.put(key, io.wav_bytes(clip, SR))
        store.update_segment(seg["id"], status="done", audio_blob=key, take=1, duration_s=len(clip) / SR)
    return gen, store.list_segments(gen["id"]), clips


def _cues(text: str) -> list[tuple[float, float, str]]:
    def secs(t: str) -> float:
        h, m, rest = t.split(":")
        s, ms = rest.split(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000

    out = []
    for block in text.strip().split("\n\n"):
        _, times, body = block.split("\n", 2)
        a, b = times.split(" --> ")
        out.append((secs(a), secs(b), body))
    return out


def test_script_paced_export_pauses_and_srt_cues(store, blobs):
    gen, segs, clips = paced_generation(store, blobs)
    keys = build_exports(store, blobs, gen["id"], voice="Heart")
    audio, sr = sf.read(str(blobs.local_path(keys["wav"])), dtype="float32")
    doc = json.loads(blobs.get(keys["json"]))
    entries = doc["segments"]
    assert len(entries) == 4
    assert [e["pause_after_ms"] for e in entries] == [350, 900, 800, 0]
    # the joints carry 350, 900 and 800 ms of silence (±1 sample)
    for e, nxt, ms in zip(entries, entries[1:], (350, 900, 800), strict=False):
        assert abs(round((nxt["start"] - e["end"]) * SR) - ms * SR / 1000) <= 1
        gap = audio[int(round(e["end"] * SR)) + 1 : int(round(nxt["start"] * SR)) - 1]
        assert np.all(np.abs(gap) < 1e-4)
    total = sum(len(c) for c in clips) + int(2.05 * SR)
    assert abs(len(audio) - total) <= 1
    cues = _cues(blobs.get(keys["srt"]).decode())
    assert [c[2] for c in cues] == [
        "The Ganga.",
        "It flows east.",
        "Why?",
        "It waits...",
        "and then it floods.",
        "Done.",
    ]
    owners = [0, 0, 1, 2, 3, 3]
    for (a, b, _), k in zip(cues, owners, strict=True):
        assert entries[k]["start"] - 0.001 <= a < b <= entries[k]["end"] + 0.001
    assert all(cues[i][1] <= cues[i + 1][0] + 0.001 for i in range(len(cues) - 1))
    # the inner cut snapped into the 120 ms silence between the two bursts of segment 1
    first = entries[0]["sentences"]
    assert [s["text"] for s in first] == ["The Ganga.", "It flows east."]
    assert first[0]["end"] == first[1]["start"]
    assert 0.9 <= first[0]["end"] - entries[0]["start"] <= 1.02
    assert entries[3]["sentences"][1]["text"] == "Done."


def test_legacy_generation_uniform_pause(store, blobs):
    gen, segs = done_generation(store, blobs, durations=(1.0, 2.0, 1.5), pause_ms=420)
    keys = build_exports(store, blobs, gen["id"], voice="Heart")
    clips = [sf.read(str(blobs.local_path(s["audio_blob"])), dtype="float32")[0] for s in segs]
    v2 = concatenate(clips, SR, 420)  # a single int: the version-2 uniform pause
    assert blobs.get(keys["wav"]) == io.wav_bytes(v2.audio, SR)
    texts = [s["text"] for s in segs]
    expected = {
        "generation_id": gen["id"],
        "title": "Chapter 1",
        "voice": "Heart",
        "sample_rate": SR,
        "duration": round(v2.duration_s, 3),
        "segments": [
            {"index": i, "text": t, "start": a, "end": b}
            for i, (t, (a, b)) in enumerate(zip(texts, v2.timings(), strict=True), start=1)
        ],
    }
    assert json.loads(blobs.get(keys["json"])) == expected
    assert blobs.get(keys["srt"]).decode() == srt(v2.timings(), texts)


def test_changing_one_pause_changes_the_hash(store, blobs):
    _, segs, _ = paced_generation(store, blobs)
    h = segments_hash(segs, 300, SR)
    changed = [dict(s) for s in segs]
    changed[1]["pause_after_ms"] = 450
    assert h != segments_hash(changed, 300, SR)


def test_concatenate_pause_sequence_and_validation():
    n = concatenate([tone(0.5), tone(0.5), tone(0.5)], SR, [100, 250, 999])
    assert n.spans == [(0, 12000), (14400, 26400), (32400, 44400)]
    assert concatenate([tone(0.5), tone(0.5)], SR, 300).spans == concatenate([tone(0.5), tone(0.5)], SR, [300]).spans
    with pytest.raises(ValueError):
        concatenate([tone(0.5), tone(0.5), tone(0.5)], SR, [100])


def test_sentence_spans_char_share_snap_and_order():
    from voiceloom.audio.export import sentence_spans

    audio = speechy([1.0, 1.0], gap=0.2)  # the silence is at 1.0..1.2 s
    spans = sentence_spans(audio, (0, len(audio)), ["Aaaa.", "Bbbb."], SR)
    cut = spans[0][1]
    assert spans[0][0] == 0 and spans[1][1] == len(audio) and spans[1][0] == cut
    assert int(1.0 * SR) <= cut <= int(1.2 * SR)
    # with no quiet frame in reach the cut stays at the character-share estimate, inside the span
    flat = tone(3.0)
    spans = sentence_spans(flat, (100, 100 + len(flat)), ["a" * 10, "b" * 20, "c" * 30], SR)
    assert spans[0][0] == 100 and spans[-1][1] == 100 + len(flat)
    assert all(a < b for a, b in spans) and all(spans[i][1] == spans[i + 1][0] for i in range(2))
    tiny = sentence_spans(np.zeros(2, dtype=np.float32), (0, 2), ["a.", "b.", "c."], SR)
    assert len(tiny) == 3 and tiny[0][0] == 0 and tiny[-1][1] == 2
    assert sentence_spans(flat, (5, 50), ["Only one."], SR) == [(5, 50)]
