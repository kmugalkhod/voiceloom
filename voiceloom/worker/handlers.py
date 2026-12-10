"""Job handlers: generate_segment, prepare_voice, preview_voice.

A handler returns normally on success (or when it discards a stale result) and raises JobError when the
job failed; it has already recorded the failure on the segment or voice by then.
"""

from __future__ import annotations

import json
import logging
import secrets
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
from voiceloom.voice.reference import Sentence, pick_window, sentences_from_words, window_from
from voiceloom.worker.manager import EngineManager

log = logging.getLogger("voiceloom.worker")

REF_SLACK_S = 1.0  # the reference window may run this far past VOICELOOM_CLONE_REF_S

PREVIEW_TEXT = "Hello! This is a short preview of my voice, so you can hear how I sound."


class JobError(RuntimeError):
    pass


class RepickError(JobError):
    """A re-pick asked for a start sentence the sample does not have (or one too long or too short to use)."""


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


def voice_seed(ctx: Context, voice_id: str) -> int | None:
    """The cloned voice's seed (FR-11); None for stock voices and for clones without one."""
    if not is_valid_id(voice_id):
        return None
    row = ctx.store.get_voice(voice_id)
    return None if row is None or row.get("seed") is None else int(row["seed"])


def take_seed(base: int | None, take: int) -> int | None:
    """Seed for the take being made: take 1 uses the voice's seed, each Regenerate the next one (seed + take - 1)."""
    return None if base is None else base + take - 1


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
        if gen is not None and seg["status"] == "generating" and seg["rev"] == want_rev:
            # left `generating` by a worker that died mid-job: hand it back so a resume re-enqueues it
            store.update_segment(seg_id, expect_rev=want_rev, status="queued")
        return
    if store.update_segment(seg_id, expect_rev=want_rev, status="generating", error=None) is None:
        return
    try:
        engine_name, voice = resolve_voice(ctx, gen["voice_id"], job.get("engine"))
        seed = take_seed(voice_seed(ctx, gen["voice_id"]), seg["take"] + 1)
        engine = ctx.manager.tts(engine_name)
        ctx.manager.set_state("generating")
        result = engine.synthesize(seg["text"], voice, speed=_speed(gen), seed=seed)
    except Exception as exc:
        store.update_segment(seg_id, expect_rev=want_rev, status="failed", error=_short(exc))
        raise JobError(_short(exc)) from exc
    finally:
        ctx.manager.set_state("idle")
        ctx.manager.touch()

    take = seg["take"] + 1
    key = f"segments/{gen['id']}/{seg_id}-{take}.wav"
    try:
        keep, old_blob = _store_take(ctx, seg, want_rev, key, take, result)
    except Exception as exc:
        # never leave the segment `generating`: a failed write or commit marks it failed
        log.exception("could not store the take for segment %s", seg_id)
        _quietly(ctx.blobs.delete, key)
        _quietly(store.update_segment, seg_id, expect_rev=want_rev, status="failed", error=_short(exc))
        raise JobError(_short(exc)) from exc
    if not keep:
        ctx.blobs.delete(key)
        log.info("discarded stale take for segment %s", seg_id)
    elif old_blob and old_blob != key:
        ctx.blobs.delete(old_blob)


def _quietly(fn: Any, *args: Any, **kwargs: Any) -> None:
    try:
        fn(*args, **kwargs)
    except Exception:
        log.exception("cleanup step %s failed", getattr(fn, "__name__", fn))


def _store_take(
    ctx: Context, seg: dict[str, Any], want_rev: int, key: str, take: int, result: Any
) -> tuple[bool, str | None]:
    """Write the take's audio and commit it if the segment is still current. Returns (kept, previous blob)."""
    store, seg_id = ctx.store, seg["id"]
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
    return keep, old_blob


# -- voices -----------------------------------------------------------------------------------------
def _rms_db(x: np.ndarray) -> float:
    return float(20 * np.log10(max(float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if x.size else 0, 1e-10)))


def _get(obj: Any, name: str) -> Any:
    return obj[name] if isinstance(obj, dict) else getattr(obj, name)


def trim_segment(seg: Any, limit: float) -> tuple[float, str] | None:
    """Cut one over-long transcript segment to at most `limit` seconds from its start, keeping only the words
    spoken in that time. Returns (end_s, text), or None if the segment has no words.

    With word timestamps (a `words` list of start_s/end_s/text) the cut is exact. Without them the words are
    assumed evenly spread, so the cut lands on a word boundary at the matching fraction of the segment."""
    start = seg.start_s
    words = getattr(seg, "words", None)
    if words:
        kept = [w for w in words if _get(w, "end_s") <= start + limit]
        if not kept:  # one word longer than the limit: keep it, cut at the limit
            return min(float(_get(words[0], "end_s")), start + limit), str(_get(words[0], "text")).strip()
        return float(_get(kept[-1], "end_s")), " ".join(str(_get(w, "text")).strip() for w in kept)
    tokens = seg.text.split()
    duration = seg.end_s - start
    if not tokens or duration <= 0:
        return None
    keep = max(1, int(len(tokens) * limit / duration))
    return min(start + duration * keep / len(tokens), start + limit), " ".join(tokens[:keep])


TRIM_PENALTY = 0.25  # an estimated (proportional) cut is a worse match than whole segments


def pick_reference_window(
    segments: list[Any], audio: np.ndarray, sample_rate: int, target_s: float
) -> tuple[float, float, str]:
    """Best reference window lasting about target_s and never more than target_s + 1 s, whose text matches its
    audio. Returns (start_s, end_s, text).

    Candidates are runs of whole transcript segments (they start and end on segment boundaries), scored on
    closeness to the target length, speech ratio and steady loudness. A single segment longer than the limit on
    its own is also a candidate, trimmed by trim_segment() so its text is cut where its audio is."""
    total = len(audio) / sample_rate
    limit = target_s + REF_SLACK_S
    segs = [s for s in segments if s.end_s > s.start_s]
    if not segs:
        return 0.0, min(total, target_s), ""
    best: tuple[float, float, float, str] | None = None
    for i in range(len(segs)):
        for j in range(i, len(segs)):
            start, end = segs[i].start_s, min(segs[j].end_s, total)
            run = segs[i : j + 1]
            text = " ".join(s.text.strip() for s in run)
            penalty = 0.0
            if end - start > limit:
                if j > i:
                    break
                trimmed = trim_segment(segs[i], min(limit, total - start))
                if trimmed is None:
                    break
                end, text = trimmed
                penalty = 0.0 if getattr(segs[i], "words", None) else TRIM_PENALTY
            span = end - start
            if span <= 0:
                continue
            speech = min(sum(min(s.end_s, end) - s.start_s for s in run) / span, 1.0)
            levels = [_rms_db(audio[int(s.start_s * sample_rate) : int(min(s.end_s, end) * sample_rate)]) for s in run]
            steadiness = float(np.std(levels)) if len(levels) > 1 else 0.0
            score = -abs(span - target_s) / target_s + 0.5 * speech - 0.02 * steadiness - penalty
            if best is None or score > best[0]:
                best = (score, start, end, text)
            if penalty or end < min(segs[j].end_s, total):
                break  # a trimmed segment can't be extended
    if best is None:  # nothing usable (no word fits): fall back to the first segment, cut at the limit
        first = segs[0]
        return first.start_s, min(first.end_s, first.start_s + limit, total), first.text.strip()
    return best[1], best[2], best[3]


def _voice_deleted(ctx: Context, voice_id: str) -> bool:
    row = ctx.store.get_voice(voice_id)
    return row is None or bool(row["deleted_at"])


REF_MIN_S = 3.0  # the reference clip the clone engine accepts (checked with sf.info; no model is loaded)
REF_MAX_S = 30.0
REF_VERSION = 2


def _check_reference(path: Path) -> float:
    """Static length check of the written ref.wav (replaces the engine's prepare_voice, which loaded a model)."""
    duration = float(sf.info(str(path)).duration)
    if not REF_MIN_S <= duration <= REF_MAX_S:
        raise JobError(f"The reference clip is {duration:.1f} s; it must be {REF_MIN_S:g}-{REF_MAX_S:g} s.")
    return duration


def _transcribe(ctx: Context, sample: Path, language: str | None) -> Any:
    """Transcribe with word timestamps, then free Whisper (the next job loads its own model)."""
    try:
        return ctx.manager.transcriber().transcribe(sample, language, words=True)
    finally:
        _quietly(ctx.manager.unload)


def _sentences_of(result: Any) -> list[Sentence]:
    return sentences_from_words(w for seg in result.segments for w in (getattr(seg, "words", None) or ()))


def _load_sentences(ctx: Context, key: str) -> list[Sentence] | None:
    """The sentence list from transcript.json, or None when the file is missing or unreadable."""
    if not ctx.blobs.exists(key):
        return None
    try:
        data = json.loads(ctx.blobs.get(key))
        return [
            Sentence(index=int(s["index"]), start_s=float(s["start_s"]), end_s=float(s["end_s"]), text=str(s["text"]))
            for s in data["sentences"]
        ]
    except (ValueError, KeyError, TypeError):
        log.warning("unreadable %s; transcribing again", key)
        return None


def _write_transcript(ctx: Context, key: str, sentences: list[Sentence], language: str | None) -> None:
    payload = {"language": language, "sentences": [s.to_dict() for s in sentences]}
    ctx.blobs.put(key, json.dumps(payload).encode())


def _ensure_seed(ctx: Context, voice_id: str) -> int:
    """The voice's seed; a voice without one (cloned before seeds existed) gets a random one, set only if NULL."""
    with ctx.store.transaction() as tx:
        tx.execute("UPDATE voices SET seed = ? WHERE id = ? AND seed IS NULL", (secrets.randbelow(2**31), voice_id))
        row = ctx.store.get_voice(voice_id)
    return int(row["seed"])  # type: ignore[index]


def _keeps_old_reference(ctx: Context, payload: dict[str, Any], prefix: str, exc: BaseException) -> bool:
    """True when a failed re-pick should leave the voice as it was: it was ready and its reference is intact."""
    return (
        isinstance(exc, RepickError)
        and payload.get("previous_status") == "ready"
        and ctx.blobs.exists(f"{prefix}/ref.wav")
        and ctx.blobs.exists(f"{prefix}/ref.json")
    )


def prepare_voice(ctx: Context, job: Job) -> None:
    """Pick the clone reference and write ref.wav, ref.json (v2) and transcript.json.

    Payload {voice_id, start_sentence?}. Without start_sentence, the sample is transcribed with word timestamps and
    the best whole-sentence window is picked (falling back to the segment picker, method "segments"). With it, the
    window starts at that sentence, reusing transcript.json (transcribing first only if it is missing). No TTS model
    is loaded: the reference is only length-checked."""
    store, payload = ctx.store, job["payload"]
    voice_id = payload["voice_id"]
    start_sentence = payload.get("start_sentence")
    voice = store.get_voice(voice_id)
    if voice is None or voice["deleted_at"]:
        return
    prefix = f"voices/{voice_id}"
    transcript_key = f"{prefix}/transcript.json"
    settings = ctx.settings
    try:
        sample = _local_file(ctx, voice["sample_blob"])
        audio, sr = sf.read(str(sample), dtype="float32", always_2d=False)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        duration = len(audio) / sr
        # A typed transcript is kept only as the voice's metadata; ref_text always comes from the recognised words
        # inside the window, so words and audio match (T-29).
        transcript = (voice["transcript"] or "").strip() or None
        sentences = _load_sentences(ctx, transcript_key) if start_sentence is not None else None
        result = None
        if sentences is None:
            result = _transcribe(ctx, sample, voice["language"])
            heard = result.text.strip()
            if not heard:
                raise JobError("No speech was found in the sample.")
            transcript = transcript or heard
            sentences = _sentences_of(result)
            _write_transcript(ctx, transcript_key, sentences, result.language or voice["language"])

        method, first, last = "sentences", None, None
        if start_sentence is not None:
            try:
                window = window_from(
                    sentences,
                    int(start_sentence),
                    target=settings.clone_ref_s,
                    max_s=settings.clone_ref_max_s,
                    hard_max=REF_MAX_S,
                    duration_s=duration,
                )
            except IndexError as exc:
                raise RepickError(f"There is no sentence {start_sentence} in the sample.") from exc
            if window is None:
                raise RepickError(f"Sentence {start_sentence} is longer than {REF_MAX_S:g} s.")
        else:
            window = pick_window(
                sentences,
                audio,
                sr,
                target=settings.clone_ref_s,
                min_s=settings.clone_ref_min_s,
                max_s=settings.clone_ref_max_s,
                hard_max=REF_MAX_S,
            )
        if window is not None:
            start, end, ref_text = window.start_s, window.end_s, window.text
            first, last = window.start_sentence, window.end_sentence
        else:  # no whole-sentence run (or no word timestamps): today's segment picker (FR-3)
            assert result is not None  # a re-pick always has a window or raised above
            method = "segments"
            start, end, ref_text = pick_reference_window(result.segments, audio, sr, settings.clone_ref_s)
            ref_text = ref_text or result.text.strip()
        ref = audio[int(start * sr) : int(end * sr)]
        if start_sentence is not None and len(ref) / sr < REF_MIN_S:
            # Checked before writing, so a ready voice keeps its old ref.wav (e.g. a short last sentence that the
            # window cannot extend past).
            raise RepickError(
                f"Sentence {start_sentence} gives a {len(ref) / sr:.1f} s clip; it must be {REF_MIN_S:g} s or more."
            )
        ctx.blobs.put(f"{prefix}/ref.wav", wav_bytes(ref, sr))
        _check_reference(_local_file(ctx, f"{prefix}/ref.wav"))
        seed = _ensure_seed(ctx, voice_id)
        meta = {
            "ref_text": ref_text,
            "language": voice["language"] or "en",
            "start_s": start,
            "end_s": end,
            "method": method,
            "start_sentence": first,
            "end_sentence": last,
            "seed": seed,
            "version": REF_VERSION,
        }
        ctx.blobs.put(f"{prefix}/ref.json", json.dumps(meta).encode())
    except Exception as exc:
        if _voice_deleted(ctx, voice_id):  # deleted mid-job (its sample may be gone): just clean up
            ctx.blobs.delete_prefix(prefix)
            return
        if _keeps_old_reference(ctx, payload, prefix, exc):
            # A bad re-pick index (the API could not check it: no transcript.json yet) or a window too short to use
            # leaves a ready voice ready with its old reference; the transcript.json written above lets the next
            # re-pick index be checked up front.
            log.warning("re-pick for voice %s failed, keeping its reference: %s", voice_id, exc)
            store.update_voice(voice_id, status="ready", error=None)
        else:
            store.update_voice(voice_id, status="failed", error=_short(exc))
        raise JobError(_short(exc)) from exc
    finally:
        ctx.manager.touch()
    # The user may have deleted the voice while this job ran. Re-check inside the same transaction that marks
    # it ready; if it is gone, remove what this job wrote instead (the delete has already removed the rest).
    try:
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
    except Exception as exc:  # never leave the voice `preparing`
        log.exception("could not mark voice %s ready", voice_id)
        _quietly(store.update_voice, voice_id, status="failed", error=_short(exc))
        raise JobError(_short(exc)) from exc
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
        result = engine.synthesize(payload.get("text") or PREVIEW_TEXT, voice, seed=voice_seed(ctx, voice_id))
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
