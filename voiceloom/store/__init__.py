"""Metadata and blob storage: the Protocols every backend implements (NFR-6)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import AbstractContextManager
from typing import Any, Protocol, runtime_checkable

Row = dict[str, Any]


@runtime_checkable
class MetadataStore(Protocol):
    """Relational metadata (voices, generations, segments, jobs, events, worker status, exports)."""

    def init_schema(self) -> None:
        """Create every table and index if missing."""
        ...

    def transaction(self) -> AbstractContextManager[Any]:
        """A unit of work: state changes and their events commit together."""
        ...

    def execute(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> int:
        """Run a write statement and return the number of rows affected."""
        ...

    def fetch_one(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> Row | None: ...

    def fetch_all(self, sql: str, params: tuple[Any, ...] | dict[str, Any] = ()) -> list[Row]: ...

    def worker_status(self) -> Row | None:
        """The single `worker_status` heartbeat row, or None if the worker never ran."""
        ...

    def close(self) -> None: ...


@runtime_checkable
class BlobStore(Protocol):
    """Audio blobs addressed by server-generated keys. Keys can never escape the store root."""

    def put(self, key: str, data: bytes) -> None:
        """Write atomically (temp name, then rename)."""
        ...

    def get(self, key: str) -> bytes: ...

    def open(self, key: str) -> Iterator[bytes]:
        """Stream a blob in chunks."""
        ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def delete_prefix(self, prefix: str) -> None: ...

    def size(self, key: str) -> int: ...
