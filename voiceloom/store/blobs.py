"""Blob stores. Keys are server-generated, relative, and can never leave the store root."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath

CHUNK = 64 * 1024


class BlobKeyError(ValueError):
    pass


class BlobNotFound(KeyError):
    pass


def check_key(key: str) -> str:
    """Reject empty, absolute, backslash, NUL or `..` keys."""
    if not isinstance(key, str) or not key or "\x00" in key or "\\" in key:
        raise BlobKeyError(f"invalid blob key {key!r}")
    p = PurePosixPath(key)
    if p.is_absolute() or any(part in ("..", ".", "") for part in key.split("/")) or key.startswith("~"):
        raise BlobKeyError(f"invalid blob key {key!r}")
    return key


def _chunks(data: bytes | Iterable[bytes]) -> Iterator[bytes]:
    if isinstance(data, (bytes, bytearray, memoryview)):
        yield bytes(data)
    else:
        yield from data


class LocalBlobStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def local_path(self, key: str) -> Path:
        path = (self.root / check_key(key)).resolve()
        if path != self.root and self.root not in path.parents:
            raise BlobKeyError(f"blob key escapes the store: {key!r}")
        return path

    def put(self, key: str, data: bytes | Iterable[bytes]) -> None:
        """Write to a temp file in the same folder, fsync, then os.replace: readers never see a partial blob."""
        dest = self.local_path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=dest.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                for chunk in _chunks(data):
                    fh.write(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, dest)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def put_file(self, key: str, src: str | Path) -> None:
        with open(src, "rb") as fh:
            self.put(key, iter(lambda: fh.read(CHUNK), b""))

    def get(self, key: str) -> bytes:
        try:
            return self.local_path(key).read_bytes()
        except FileNotFoundError as exc:
            raise BlobNotFound(key) from exc

    def open(self, key: str) -> Iterator[bytes]:
        path = self.local_path(key)
        if not path.is_file():
            raise BlobNotFound(key)

        def gen() -> Iterator[bytes]:
            with open(path, "rb") as fh:
                while chunk := fh.read(CHUNK):
                    yield chunk

        return gen()

    def exists(self, key: str) -> bool:
        return self.local_path(key).is_file()

    def size(self, key: str) -> int:
        try:
            return self.local_path(key).stat().st_size
        except FileNotFoundError as exc:
            raise BlobNotFound(key) from exc

    def delete(self, key: str) -> None:
        self.local_path(key).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> None:
        path = self.local_path(prefix.rstrip("/"))
        if path == self.root:
            raise BlobKeyError("refusing to delete the store root")
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink(missing_ok=True)


class MemoryBlobStore:
    """In-memory BlobStore for tests."""

    def __init__(self) -> None:
        self.data: dict[str, bytes] = {}
        self._lock = threading.Lock()

    def put(self, key: str, data: bytes | Iterable[bytes]) -> None:
        body = b"".join(_chunks(data))  # fully read before it becomes visible
        with self._lock:
            self.data[check_key(key)] = body

    def get(self, key: str) -> bytes:
        try:
            return self.data[check_key(key)]
        except KeyError as exc:
            raise BlobNotFound(key) from exc

    def open(self, key: str) -> Iterator[bytes]:
        body = self.get(key)
        return iter([body[i : i + CHUNK] for i in range(0, len(body), CHUNK)] or [b""])

    def exists(self, key: str) -> bool:
        return check_key(key) in self.data

    def size(self, key: str) -> int:
        return len(self.get(key))

    def delete(self, key: str) -> None:
        with self._lock:
            self.data.pop(check_key(key), None)

    def delete_prefix(self, prefix: str) -> None:
        prefix = check_key(prefix.rstrip("/")) + "/"
        with self._lock:
            for k in [k for k in self.data if k.startswith(prefix)]:
                del self.data[k]
