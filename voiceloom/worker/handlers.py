"""Job handlers: generate_segment, prepare_voice, preview_voice.

A handler returns normally on success (or when it discards a stale result) and raises JobError when the
job failed; it has already recorded the failure on the segment or voice by then.
"""

from __future__ import annotations

import json
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from voiceloom.audio.io import wav_bytes
from voiceloom.config import Settings
from voiceloom.ids import is_valid_id
from voiceloom.queue import Job
from voiceloom.store import BlobStore
from voiceloom.worker.manager import EngineManager

log = logging.getLogger("voiceloom.worker")

REF_SLACK_S = 1.0  # the reference window may run this far past VOICELOOM_CLONE_REF_S

PREVIEW_TEXT = "Hello! This is a short preview of my voice, so you can hear how I sound."


class JobError(RuntimeError):
    pass


@dataclass
class Context:
    settings: Settings
    store: Any  # SqliteMetadataStore
    blobs: BlobStore
    queue: Any
    manager: EngineManager
    cache_dir: Path = field(default_factory=lambda: Path(tempfile.mkdtemp(prefix="voiceloom-")))


def _short(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:500]


def _local_file(ctx: Context, key: str) -> Path:
    """A filesystem path for a blob: the blob itself for LocalBlobStore, else a cached copy."""
    local = getattr(ctx.blobs, "local_path", None)
    if callable(local):
        return local(key)
    dest = ctx.cache_dir / key
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(ctx.blobs.get(key))
    return dest


def voice_dir(ctx: Context, voice: dict[str, Any]) -> Path:
    """Local folder holding the cloned voice's ref.wav and ref.json."""
    prefix = f"voices/{voice['id']}"
    ref = _local_file(ctx, f"{prefix}/ref.wav")
    _local_file(ctx, f"{prefix}/ref.json")
    return ref.parent


def resolve_voice(ctx: Context, voice_id: str, engine_hint: str | None) -> tuple[str | None, Any]:
    """(engine name, voice argument for synthesize). Cloned voices are ULIDs; stock ids are engine voice ids."""
    if is_valid_id(voice_id):
        voice = ctx.store.get_voice(voice_id)
        if voice is None or voice["deleted_at"]:
            raise JobError("The voice was deleted.")
        if voice["status"] != "ready":
            raise JobError("The voice is not ready yet.")
        return voice["engine"], voice_dir(ctx, voice)
    if ":" in voice_id:
        engine, _, stock_id = voice_id.partition(":")
        return engine, stock_id
    return engine_hint or ctx.settings.stock_engine, voice_id


def _speed(generation: dict[str, Any]) -> float:
    try:
        speed = float(json.loads(generation.get("settings_json") or "{}").get("speed", 1.0))
    except (TypeError, ValueError):
        return 1.0
    return min(1.3, max(0.7, speed))


def generate_segment(ctx: Context, job: Job) -> None:
    store, payload = ctx.store, job["payload"]
    seg_id = payload.get("segment_id") or job.get("segment_id")
    seg = store.get_segment(seg_id) if seg_id else None
    if seg is None:
        return  # segment deleted meanwhile
    gen = store.get_generation(seg["generation_id"])
    want_rev = payload.get("rev", seg["rev"])
    if gen is None or gen["status"] == "cancelled" or seg["rev"] != want_rev:
        log.info("discarding stale job %s for segment %s", job["id"], seg_id)
        return
    if store.update_segment(seg_id, expect_rev=want_rev, status="generating", error=None) is None:
        return
    try:
        engine_name, voice = resolve_voice(ctx, gen["voice_id"], job.get("engine"))
        engine = ctx.manager.tts(engine_name)
        ctx.manager.set_state("generating")
        result = engine.synthesize(seg["text"], voice, speed=_speed(gen))
    except Exception as exc:
        store.update_segment(seg_id, expect_rev=want_rev, status="failed", error=_short(exc))
        raise JobError(_short(exc)) from exc
    finally:
        ctx.manager.set_state("idle")
        ctx.manager.touch()

    take = seg["take"] + 1
    key = f"segments/{gen['id']}/{seg_id}-{take}.wav"
    ctx.blobs.put(key, wav_bytes(result.audio, result.sample_rate))
    old_blob = None
    with store.transaction():
        cur = store.get_segment(seg_id)
        cur_gen = store.get_generation(seg["generation_id"])
        keep = cur is not None and cur["rev"] == want_rev and cur_gen is not None and cur_gen["status"] != "cancelled"
        if keep:
            old_blob = cur["audio_blob"]
            store.update_segment(
                seg_id,
                status="done",
                error=None,
                audio_blob=key,
                take=take,
                duration_s=round(result.duration_s, 3),
            )
        elif cur is not None and cur["rev"] == want_rev:
            store.update_segment(seg_id, status="queued")  # cancelled while generating: abandon the take
    if not keep:
        ctx.blobs.delete(key)
        log.info("discarded stale take for segment %s", seg_id)
    elif old_blob and old_blob != key:
        ctx.blobs.delete(old_blob)


# -- voices -----------------------------------------------------------------------------------------
def _rms_db(x: np.ndarray) -> float:
    return float(20 * np.log10(max(float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if x.size else 0, 1e-10)))


def pick_reference_window(
    segments: list[Any], audio: np.ndarray, sample_rate: int, target_s: float
) -> tuple[float, float, str]:
    """Best run of whole transcript segments lasting about target_s (never more than target_s + 1 s): close to
    the target length, a high speech ratio and steady loudness. Returns (start_s, end_s, text).

    A single segment longer than the limit is cut at the limit (its text is kept whole)."""
    total = len(audio) / sample_rate
    limit = target_s + REF_SLACK_S
    segs = [s for s in segments if s.end_s > s.start_s]
    if not segs:
        return 0.0, min(total, target_s), ""
    best: tuple[float, float, float, str] | None = None
    for i in range(len(segs)):
        for j in range(i, len(segs)):
            start, end = segs[i].start_s, min(segs[j].end_s, total)
            if j > i and end - start > limit:
                break
            end = min(end, start + limit)
            span = end - start
            run = segs[i : j + 1]
            speech = sum(s.end_s - s.start_s for s in run) / span if span > 0 else 0
            levels = [_rms_db(audio[int(s.start_s * sample_rate) : int(s.end_s * sample_rate)]) for s in run]
            steadiness = float(np.std(levels)) if len(levels) > 1 else 0.0
            score = -abs(span - target_s) / target_s + 0.5 * min(speech, 1.0) - 0.02 * steadiness
            text = " ".join(s.text.strip() for s in run)
            if best is None or score > best[0]:
                best = (score, start, end, text)
    assert best is not None
    return best[1], best[2], best[3]


def _voice_deleted(ctx: Context, voice_id: str) -> bool:
    row = ctx.store.get_voice(voice_id)
    return row is None or bool(row["deleted_at"])


def prepare_voice(ctx: Context, job: Job) -> None:
    store = ctx.store
    voice_id = job["payload"]["voice_id"]
    voice = store.get_voice(voice_id)
    if voice is None or voice["deleted_at"]:
        return
    prefix = f"voices/{voice_id}"
    try:
        sample = _local_file(ctx, voice["sample_blob"])
        audio, sr = sf.read(str(sample), dtype="float32", always_2d=False)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        # Always transcribe and cut a short reference (~VOICELOOM_CLONE_REF_S): the clone engine reads the whole
        # reference before every sentence (NFR-3). A typed transcript is kept only as the voice's metadata; the
        # reference text comes from the Whisper segments inside the window, so words and audio match.
        typed = (voice["transcript"] or "").strip()
        result = ctx.manager.transcriber().transcribe(sample, voice["language"])
        heard = result.text.strip()
        if not heard:
            raise JobError("No speech was found in the sample.")
        transcript = typed or heard
        start, end, ref_text = pick_reference_window(result.segments, audio, sr, ctx.settings.clone_ref_s)
        ref_text = ref_text or heard
        ref = audio[int(start * sr) : int(end * sr)]
        ctx.blobs.put(f"{prefix}/ref.wav", wav_bytes(ref, sr))
        meta = {"ref_text": ref_text, "language": voice["language"] or "en", "start_s": start, "end_s": end}
        ctx.blobs.put(f"{prefix}/ref.json", json.dumps(meta).encode())
        engine = ctx.manager.tts(voice["engine"])
        with tempfile.TemporaryDirectory() as tmp:
            engine.prepare_voice(_local_file(ctx, f"{prefix}/ref.wav"), ref_text, Path(tmp))
            for extra in sorted(Path(tmp).iterdir()):
                if extra.is_file():
                    ctx.blobs.put(f"{prefix}/engine/{extra.name}", extra.read_bytes())
    except Exception as exc:
        if _voice_deleted(ctx, voice_id):  # deleted mid-job (its sample may be gone): just clean up
            ctx.blobs.delete_prefix(prefix)
            return
        store.update_voice(voice_id, status="failed", error=_short(exc))
        raise JobError(_short(exc)) from exc
    finally:
        ctx.manager.touch()
    # The user may have deleted the voice while this job ran. Re-check inside the same transaction that marks
    # it ready; if it is gone, remove what this job wrote instead (the delete has already removed the rest).
    with store.transaction():
        deleted = _voice_deleted(ctx, voice_id)
        if not deleted:
            store.update_voice(
                voice_id,
                status="ready",
                error=None,
                ref_text=ref_text,
                transcript=transcript,
                artifacts_blob=f"{prefix}/",
            )
    if deleted:
        log.info("voice %s was deleted during prepare_voice; removing its files", voice_id)
        ctx.blobs.delete_prefix(prefix)


def preview_key(engine: str, voice_id: str) -> str:
    return f"previews/{engine}/{voice_id}.wav"


def preview_voice(ctx: Context, job: Job) -> None:
    payload = job["payload"]
    voice_id = payload["voice_id"]
    engine_name, voice = resolve_voice(ctx, voice_id, payload.get("engine") or job.get("engine"))
    try:
        engine = ctx.manager.tts(engine_name)
        ctx.manager.set_state("generating")
        result = engine.synthesize(payload.get("text") or PREVIEW_TEXT, voice)
    finally:
        ctx.manager.set_state("idle")
        ctx.manager.touch()
    key = payload.get("blob") or preview_key(engine_name or "default", voice_id.replace(":", "_"))
    ctx.blobs.put(key, wav_bytes(result.audio, result.sample_rate))
    if is_valid_id(voice_id) and _voice_deleted(ctx, voice_id):
        ctx.blobs.delete(key)  # the cloned voice was deleted while its preview rendered


HANDLERS = {
    "generate_segment": generate_segment,
    "prepare_voice": prepare_voice,
    "preview_voice": preview_voice,
}


def handle(ctx: Context, job: Job) -> None:
    handler = HANDLERS.get(job["kind"])
    if handler is None:
        raise JobError(f"unknown job kind {job['kind']!r}")
    handler(ctx, job)
