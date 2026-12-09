"""Blob stores: atomic writes, keys confined to the root (AC-15)."""

from __future__ import annotations

import pytest

from voiceloom.store import BlobStore
from voiceloom.store.blobs import BlobKeyError, BlobNotFound, LocalBlobStore, MemoryBlobStore

BAD_KEYS = ["../escape.wav", "a/../../escape", "/etc/passwd", "~/x", "a//b", "a/./b", "", "a\\b", "a\x00b", ".."]


@pytest.fixture(params=["local", "memory"])
def any_blobs(request, tmp_path):
    return LocalBlobStore(tmp_path / "blobs") if request.param == "local" else MemoryBlobStore()


def test_roundtrip(any_blobs):
    assert isinstance(any_blobs, BlobStore)
    any_blobs.put("segments/g/s-1.wav", b"RIFF1234")
    assert any_blobs.exists("segments/g/s-1.wav")
    assert any_blobs.get("segments/g/s-1.wav") == b"RIFF1234"
    assert b"".join(any_blobs.open("segments/g/s-1.wav")) == b"RIFF1234"
    assert any_blobs.size("segments/g/s-1.wav") == 8
    any_blobs.put("segments/g/s-1.wav", [b"ab", b"cd"])  # chunks, overwrite
    assert any_blobs.get("segments/g/s-1.wav") == b"abcd"
    any_blobs.delete("segments/g/s-1.wav")
    assert not any_blobs.exists("segments/g/s-1.wav")
    with pytest.raises(BlobNotFound):
        any_blobs.get("segments/g/s-1.wav")


def test_delete_prefix(any_blobs):
    any_blobs.put("voices/v1/sample.wav", b"1")
    any_blobs.put("voices/v1/ref.wav", b"2")
    any_blobs.put("voices/v10/sample.wav", b"3")
    any_blobs.delete_prefix("voices/v1")
    assert not any_blobs.exists("voices/v1/sample.wav") and not any_blobs.exists("voices/v1/ref.wav")
    assert any_blobs.exists("voices/v10/sample.wav")


@pytest.mark.parametrize("key", BAD_KEYS)
def test_blob_key_cannot_escape_root(any_blobs, key, tmp_path):
    with pytest.raises(BlobKeyError):
        any_blobs.put(key, b"x")
    with pytest.raises(BlobKeyError):
        any_blobs.get(key)
    assert not (tmp_path / "escape.wav").exists()


def test_symlink_escape_refused(tmp_path):
    store = LocalBlobStore(tmp_path / "blobs")
    outside = tmp_path / "outside"
    outside.mkdir()
    (store.root / "link").symlink_to(outside)
    with pytest.raises(BlobKeyError):
        store.put("link/evil.wav", b"x")
    assert not (outside / "evil.wav").exists()


def test_interrupted_write_leaves_no_partial_blob(tmp_path):
    store = LocalBlobStore(tmp_path / "blobs")
    store.put("segments/g/s.wav", b"old")

    def chunks():
        yield b"new-part-1"
        raise OSError("disk unplugged")

    with pytest.raises(OSError):
        store.put("segments/g/s.wav", chunks())
    assert store.get("segments/g/s.wav") == b"old"
    assert [p.name for p in (store.root / "segments" / "g").iterdir()] == ["s.wav"]  # no temp left behind
    with pytest.raises(OSError):
        store.put("segments/g/new.wav", chunks())
    assert not store.exists("segments/g/new.wav")


def test_memory_interrupted_write_not_visible():
    store = MemoryBlobStore()

    def chunks():
        yield b"part"
        raise OSError("boom")

    with pytest.raises(OSError):
        store.put("a/b.wav", chunks())
    assert not store.exists("a/b.wav")


def test_local_path_and_permissions(tmp_path):
    store = LocalBlobStore(tmp_path / "blobs")
    assert store.local_path("a/b.wav") == store.root / "a" / "b.wav"
    assert (store.root.stat().st_mode & 0o777) == 0o700
    src = tmp_path / "src.bin"
    src.write_bytes(b"z" * 200_000)
    store.put_file("big/file.bin", src)
    assert store.size("big/file.bin") == 200_000
