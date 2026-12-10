"""Progress events (ADR-0005): appended in the same transaction as the state change they describe."""

from __future__ import annotations

import json
from typing import Any

from voiceloom.store import Row

SEGMENT_FIELDS = ("segment_id", "idx", "status", "take", "duration_s", "error")


def now_iso() -> str:
    from datetime import UTC, datetime

    return datetime.now(UTC).isoformat(timespec="milliseconds")


def append_event(tx: Any, generation_id: str, type_: str, payload: dict[str, Any]) -> int:
    """Insert one event and return its seq (monotonically increasing; it is the SSE `id:`)."""
    if type_ not in ("segment", "generation"):
        raise ValueError(f"unknown event type {type_!r}")
    cur = tx.execute(
        "INSERT INTO events (generation_id, type, payload_json, created_at) VALUES (?, ?, ?, ?)",
        (generation_id, type_, json.dumps(payload, separators=(",", ":")), now_iso()),
    )
    return int(cur.lastrowid)


def segment_payload(seg: Row) -> dict[str, Any]:
    return {
        "segment_id": seg["id"],
        "idx": seg["idx"],
        "status": seg["status"],
        "take": seg["take"],
        "duration_s": seg["duration_s"],
        "error": seg["error"],
        # script pacing (FR-16): fixed at create; null for legacy rows. Sent so a live-inserted row has them too.
        "brk": seg.get("brk"),
        "pause_after_ms": seg.get("pause_after_ms"),
    }


def generation_payload(status: str, counts: dict[str, int]) -> dict[str, Any]:
    return {
        "status": status,
        "done_count": counts.get("done", 0),
        "failed_count": counts.get("failed", 0),
        "total": counts.get("total", 0),
    }


def decode(row: Row) -> dict[str, Any]:
    return {
        "seq": row["seq"],
        "generation_id": row["generation_id"],
        "type": row["type"],
        "payload": json.loads(row["payload_json"]),
        "created_at": row["created_at"],
    }
