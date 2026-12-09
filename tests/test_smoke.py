import sqlite3
import stat

from voiceloom import config, ids
from voiceloom.engines import SynthResult, Transcriber, TTSEngine, VoiceInfo
from voiceloom.queue import JobQueue
from voiceloom.store import BlobStore, MetadataStore
from voiceloom.store.schema import apply_schema

TABLES = {"voices", "generations", "segments", "jobs", "events", "worker_status", "exports"}


def test_settings_defaults(monkeypatch, tmp_path):
    for var in ("VOICELOOM_HOST", "VOICELOOM_PORT"):
        monkeypatch.delenv(var, raising=False)
    s = config.Settings(data=tmp_path / "data")
    assert s.host == "127.0.0.1"
    assert s.port == 7860
    assert s.is_loopback


def test_settings_read_env(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICELOOM_PORT", "9999")
    monkeypatch.setenv("VOICELOOM_DATA", str(tmp_path))
    s = config.Settings()
    assert s.port == 9999
    assert s.data == tmp_path


def test_data_dir_created_0700(tmp_path):
    s = config.Settings(data=tmp_path / "nested" / "data")
    root = config.data_dir(s)
    assert root.is_dir()
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert (root / "blobs").is_dir()


def test_new_id_is_valid_ulid():
    a, b = ids.new_id(), ids.new_id()
    assert ids.is_valid_id(a) and ids.is_valid_id(b)
    assert a != b and len(a) == 26


def test_is_valid_id_rejects_non_ulids():
    for bad in [
        "",
        "abc",
        "../etc/passwd",
        "0" * 25,
        "0" * 27,
        "8" + "0" * 25,
        "0" * 25 + "U",
        ids.new_id().lower(),
        None,
        123,
    ]:
        assert not ids.is_valid_id(bad), bad


def test_schema_applies_to_empty_db():
    conn = sqlite3.connect(":memory:")
    apply_schema(conn)
    apply_schema(conn)  # idempotent
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert names >= TABLES
    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    assert {
        "ix_jobs_status_priority",
        "ix_jobs_generation_status",
        "ix_segments_generation_idx",
        "ix_events_generation_seq",
        "ix_generations_created",
        "ix_voices_kind_deleted",
    } <= indexes


def test_interfaces_are_protocols():
    for proto in (MetadataStore, BlobStore, JobQueue, TTSEngine, Transcriber):
        assert getattr(proto, "_is_protocol", False), proto
    r = SynthResult(audio=__import__("numpy").zeros(2400, dtype="float32"), sample_rate=24000)
    assert r.duration_s == 0.1
    assert VoiceInfo(id="af_heart", name="Heart", engine="kokoro", language="en-us").kind == "stock"
