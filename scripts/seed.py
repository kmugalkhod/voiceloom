#!/usr/bin/env python3
"""Demo data for every state the design mockup shows (T-32, F-9), so screenshots of data-dependent frames
have something to show.

Usage:  .venv/bin/python scripts/seed.py [URL] [--data DIR] [--no-jobs]

Writes straight into the store, blob folder and queue of a data folder: --data, else VOICELOOM_DATA, else the
repo's ./data (voiceloom.config.dev_data_dir(), the folder the devserver serves). It refuses to write into the
user's real library (~/Library/Application Support/Voiceloom) unless --i-really-mean-the-user-library is
given. It also refuses a folder whose database already holds voices or narrations unless the folder carries the
`.voiceloom-dev` marker (the devserver and this script write it) or --force is given. Audio is synthetic WAV
audio, because the generations and voices REST APIs are not on every branch yet (plan.md Deviations). URL
(for example http://127.0.0.1:7860) is only used for an optional health check. Run it again any time: it
replaces its own rows and leaves everything else alone.

What it creates:
- cloned voices: "Kunal – studio mic" (ready), "Kunal – laptop" (preparing), "Grandad reading" (failed);
- narrations: done ("Skerryvore – episode 1", 14 sentences), generating, partial, failed, cancelled, queued,
  and more done rows for History.
Unless --no-jobs is given, the generating and queued narrations and the preparing voice get real jobs, so a
worker with the fake engine and VOICELOOM_FAKE_DELAY_S (for example 2) keeps them visibly in progress.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from voiceloom.audio.io import wav_bytes  # noqa: E402
from voiceloom.config import (  # noqa: E402
    DEV_MARKER,
    Settings,
    data_dir,
    dev_data_dir,
    is_user_library,
    mark_dev_data,
)
from voiceloom.queue import PRIORITY_VOICE  # noqa: E402

SR = 24000
STOCK_VOICE = "fake_a"

SKERRYVORE = [
    "In 1838, Alan Stevenson began building a lighthouse on a reef eleven miles west of Tiree.",
    "The rock was called Skerryvore, and at high tide most of it disappeared.",
    "Every stone was cut on the mainland, numbered, and shipped out in calm weather.",
    "Some summers the crew could land on the reef for only a handful of days.",
    "Dr. Stevenson designed the tower himself, down to the dovetailed granite courses.",
    "He was thirty-one years old.",
    "When it was finished in 1844, the tower stood 48 metres tall, the tallest in Scotland.",
    "Its light could be seen from eighteen nautical miles away.",
    "For more than a century, keepers lived inside it in shifts of six weeks.",
    "They kept the lamp trimmed, the glass clean, and a log of every ship that passed.",
    "In 1954, a fire gutted the tower, and the light went dark for five years.",
    "Today the light is automatic, and no one lives on the rock at all.",
    "But the logbooks survive, and they read like letters from the edge of the world.",
    "This is the story of the people who wrote them.",
]

CLONED_VOICES = [
    # name, status, error
    ("Kunal – studio mic", "ready", None),
    ("Kunal – laptop", "preparing", None),
    ("Grandad reading", "failed", "No speech was found in the sample."),
]

FAIL_MSG = "The engine stopped while generating this sentence. Try again."


def _sentences(topic: str, n: int) -> list[str]:
    return [f"{topic}, sentence {i}: a short line of demo narration for the mockup." for i in range(1, n + 1)]


# (title, voice key, hours ago, segment plan); a plan is a list of statuses, "cancel" marks a cancelled run.
NARRATIONS: list[dict[str, Any]] = [
    {"title": "Skerryvore – episode 1", "voice": "stock", "ago": 0.5, "texts": SKERRYVORE, "plan": ["done"] * 14},
    {
        "title": "Release notes v0.9, read-through",
        "voice": "Kunal – studio mic",
        "ago": 3.9,
        "texts": _sentences("Release notes", 22),
        "plan": ["done"] * 9 + ["generating"] + ["queued"] * 12,
    },
    {
        "title": "Chapter 2 – The keepers’ log",
        "voice": "stock",
        "ago": 26,
        "texts": _sentences("The keepers’ log", 12),
        "plan": ["done"] * 3 + ["failed"] + ["done"] * 8,
    },
    {
        "title": "Podcast intro, take B",
        "voice": "Kunal – studio mic",
        "ago": 30,
        "texts": _sentences("Podcast intro", 3),
        "plan": ["failed"] * 3,
    },
    {
        "title": "Onboarding video – scene 3",
        "voice": "stock",
        "ago": 50,
        "texts": _sentences("Onboarding", 12),
        "plan": ["done"] * 5 + ["queued"] * 7,
        "cancel": True,
    },
    {
        "title": "Test: abbreviations (Dr., e.g., U.S.)",
        "voice": "stock",
        "ago": 0.1,
        "texts": ["Dr. Smith moved to the U.S. in 2019.", "Bring snacks, e.g. fruit or nuts.", "That's all."],
        "plan": ["queued"] * 3,
    },
    {
        "title": "Product demo voice-over",
        "voice": "stock",
        "ago": 74,
        "texts": _sentences("Product demo", 31),
        "plan": ["done"] * 31,
    },
    {
        "title": "Letter to Ana",
        "voice": "Kunal – studio mic",
        "ago": 98,
        "texts": _sentences("Letter to Ana", 12),
        "plan": ["done"] * 12,
    },
]

SEED_TITLES = {n["title"] for n in NARRATIONS}
SEED_VOICES = {name for name, _, _ in CLONED_VOICES}


def fake_audio(seconds: float, seed: int) -> np.ndarray:
    """Speech-like synthetic audio: a few harmonics under a syllable-rate envelope."""
    t = np.arange(int(seconds * SR)) / SR
    rng = np.random.default_rng(seed)
    f0 = 110 + 40 * rng.random()
    tone = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in (1, 2, 3))
    env = 0.5 * (1 + np.sin(2 * np.pi * (3.5 + rng.random()) * t)) * np.minimum(1, np.minimum(t, t[::-1]) * 20)
    return (0.25 * tone * env / 1.83).astype(np.float32)


def _duration(text: str) -> float:
    return round(max(1.2, len(text) * 0.065), 3)


def _iso(hours_ago: float) -> str:
    return (datetime.now(UTC) - timedelta(hours=hours_ago)).isoformat(timespec="milliseconds")


def clear(store: Any, blobs: Any) -> None:
    """Remove what an earlier run created (matched by title / name), so the seed is repeatable."""
    for row in store.fetch_all("SELECT id, title FROM generations"):
        if row["title"] in SEED_TITLES:
            for key in store.delete_generation(row["id"]):
                blobs.delete(key)
            store.execute("DELETE FROM jobs WHERE generation_id = ?", (row["id"],))
    for row in store.fetch_all("SELECT id, name FROM voices WHERE kind = 'cloned'"):
        if row["name"] in SEED_VOICES:
            blobs.delete_prefix(f"voices/{row['id']}/")
            store.execute("DELETE FROM jobs WHERE kind = 'prepare_voice' AND payload_json LIKE ?", (f"%{row['id']}%",))
            store.execute("DELETE FROM voices WHERE id = ?", (row["id"],))


def seed_voices(store: Any, blobs: Any, queue: Any, *, jobs: bool) -> dict[str, str]:
    ids: dict[str, str] = {}
    for n, (name, status, error) in enumerate(CLONED_VOICES):
        transcript = "Hello, this is my voice, recorded for Voiceloom." if status == "ready" else None
        voice = store.insert_voice(
            name=name, kind="cloned", engine="fake", language="en", status=status, error=error, transcript=transcript
        )
        vid = voice["id"]
        prefix = f"voices/{vid}"
        blobs.put(f"{prefix}/sample.wav", wav_bytes(fake_audio(20, 100 + n), SR))
        fields: dict[str, Any] = {"sample_blob": f"{prefix}/sample.wav"}
        if status == "ready":
            blobs.put(f"{prefix}/ref.wav", wav_bytes(fake_audio(15, 200 + n), SR))
            meta = {"ref_text": transcript, "language": "en", "start_s": 0.0, "end_s": 15.0}
            blobs.put(f"{prefix}/ref.json", json.dumps(meta).encode())
            fields.update(ref_text=transcript, artifacts_blob=f"{prefix}/")
        store.update_voice(vid, **fields)
        store.execute("UPDATE voices SET created_at = ? WHERE id = ?", (_iso(200 - 40 * n), vid))
        if status == "preparing" and jobs:
            queue.enqueue("prepare_voice", {"voice_id": vid}, priority=PRIORITY_VOICE, engine="fake")
        ids[name] = vid
    return ids


def seed_narrations(store: Any, blobs: Any, queue: Any, voices: dict[str, str], *, jobs: bool) -> list[str]:
    created = []
    for n, spec in enumerate(NARRATIONS):
        voice_id = STOCK_VOICE if spec["voice"] == "stock" else voices[spec["voice"]]
        texts: list[str] = spec["texts"]
        gen, segs = store.insert_generation(
            title=spec["title"], text=" ".join(texts), voice_id=voice_id, segments=texts, settings={"pause_ms": 300}
        )
        for i, (seg, status) in enumerate(zip(segs, spec["plan"], strict=True)):
            if status == "done":
                dur = _duration(seg["text"])
                key = f"segments/{gen['id']}/{seg['id']}-1.wav"
                blobs.put(key, wav_bytes(fake_audio(dur, n * 100 + i), SR))
                store.update_segment(seg["id"], status="done", take=1, duration_s=dur, audio_blob=key)
            elif status == "failed":
                store.update_segment(seg["id"], status="failed", error=FAIL_MSG)
            elif status == "generating":
                store.update_segment(seg["id"], status="generating")
            if jobs and status in ("queued", "generating") and not spec.get("cancel"):
                cur = store.get_segment(seg["id"])
                queue.enqueue(
                    "generate_segment",
                    {"generation_id": gen["id"], "segment_id": seg["id"], "rev": cur["rev"]},
                    engine="fake",
                    generation_id=gen["id"],
                    segment_id=seg["id"],
                )
        if spec.get("cancel"):
            store.update_generation(gen["id"], status="cancelled")
        ts = _iso(spec["ago"])
        store.execute("UPDATE generations SET created_at = ?, updated_at = ? WHERE id = ?", (ts, ts, gen["id"]))
        created.append(gen["id"])
    return created


def health(url: str, http: Any = None) -> str:
    import httpx

    try:
        target = f"{url.rstrip('/')}/api/health"
        r = http.get(target) if http is not None else httpx.get(target, timeout=3)
        body = r.json()
        alive = body.get("worker", {}).get("alive")
        return f"API {body.get('api', r.status_code)}, worker {'alive' if alive else 'not running'}"
    except Exception as exc:  # optional: the seed works without a running API
        return f"not reachable ({type(exc).__name__}); seeded the data folder anyway"


def resolve_data(cli: Path | None, environ: dict[str, str] | None = None) -> Path:
    """--data, else VOICELOOM_DATA, else the devserver's repo-local folder; never Settings()' user default."""
    env = os.environ if environ is None else environ
    if cli is not None:
        return cli
    if env.get("VOICELOOM_DATA"):
        return Path(env["VOICELOOM_DATA"])
    return dev_data_dir()


def foreign_data(data: Path) -> bool:
    """True when `data` has a database with voices or narrations in it and no dev marker: somebody's real data."""
    db = data / "voiceloom.db"
    if (data / DEV_MARKER).exists() or not db.is_file():
        return False
    import sqlite3

    conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)  # as_uri() escapes ?, # and %
    try:
        rows = 0
        for table in ("generations", "voices"):
            with contextlib.suppress(sqlite3.OperationalError):  # no such table yet
                rows += conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return rows > 0
    finally:
        conn.close()


def main(argv: list[str] | None = None, *, http: Any = None) -> dict[str, Any]:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("url", nargs="?", help="running Voiceloom, e.g. http://127.0.0.1:7860 (health check only)")
    parser.add_argument("--data", type=Path, help="data folder (default: VOICELOOM_DATA, else the repo's ./data)")
    parser.add_argument("--no-jobs", action="store_true", help="don't enqueue jobs for in-progress items")
    parser.add_argument(
        "--i-really-mean-the-user-library",
        action="store_true",
        dest="user_library",
        help="allow seeding ~/Library/Application Support/Voiceloom (your real narrations and voices)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=f"seed a folder that already has voices or narrations but no {DEV_MARKER} marker",
    )
    args = parser.parse_args(argv)
    data = resolve_data(args.data)
    if is_user_library(data) and not args.user_library:
        parser.exit(
            2,
            f"seed.py: refusing to write demo data into your real Voiceloom library ({data}).\n"
            "Pass --data DIR (for the devserver: --data data) or set VOICELOOM_DATA, or add "
            "--i-really-mean-the-user-library if that is what you want.\n",
        )

    if foreign_data(data) and not (args.force or args.user_library):
        parser.exit(
            2,
            f"seed.py: {data} already has voices or narrations and is not marked as dev data ({DEV_MARKER}).\n"
            "Pass --force if it really is a scratch folder.\n",
        )

    from voiceloom.queue.sqlite import SqliteJobQueue
    from voiceloom.store.blobs import LocalBlobStore
    from voiceloom.store.sqlite import SqliteMetadataStore

    settings = Settings(data=data)
    data_dir(settings)
    if not is_user_library(data):
        mark_dev_data(data)
    store = SqliteMetadataStore(settings.db_path)
    try:
        store.init_schema()
        blobs = LocalBlobStore(settings.blobs_dir)
        queue = SqliteJobQueue(store)
        clear(store, blobs)
        voices = seed_voices(store, blobs, queue, jobs=not args.no_jobs)
        gens = seed_narrations(store, blobs, queue, voices, jobs=not args.no_jobs)
    finally:
        store.close()
    print(f"seeded {len(voices)} cloned voices and {len(gens)} narrations into {settings.data}")
    if args.url:
        print(f"health at {args.url}: {health(args.url, http)}")
    return {"voices": voices, "generations": gens}


if __name__ == "__main__":
    main()
