# ADR-0006: Exports are built in the API process, not as worker jobs

Status: accepted
Date: 2026-12-09 · Change: sdlc/changes/2026-12-09-voice-studio-v1

## Context

FR-14 needs WAV, MP3, timings JSON and SRT built on demand and cached until a segment changes.
`GET /api/generations/{id}/export/{fmt}` returns the file directly, and MCP `export_generation` returns file
paths. The spec's component list names an `export` worker handler, but the owner's rule is only that the API
never runs a *model*. Building an export means concatenating PCM, adding fades and running ffmpeg. No model is
involved, and it takes about 1–3 s for a 25-minute narration.

## Options considered

1. **Build in the API**, inside the thread pool (`run_in_threadpool`), with one lock per generation and the
   cache in the `exports` table.
   - Pros: the download request returns as soon as the build is done; there is no wait behind a running
     segment or a model load; simpler HTTP semantics (200 with the file, or 409).
   - Cons: CPU work and about 100 MB of transient memory in the API process for the longest scripts.
2. **Worker `export` job at top priority, with the API waiting** (polling `exports`) up to a timeout and
   returning 202 if it is not ready.
   - Pros: keeps all heavy work in one place.
   - Cons: the export waits for the current segment (seconds) and can trigger needless engine state changes.
     The client needs a 202-then-retry flow, and the worker must be alive just to download a file.

## Decision

**Option 1.** `voiceloom.audio.export` is a pure module (numpy, soundfile and an ffmpeg subprocess) that the
API calls in the thread pool.
- The WAV and the timings come from the same in-memory concatenation.
- The MP3 is encoded from that WAV with `libmp3lame` at 192 kbps CBR.
- The SRT is generated from the timings.
- The result is written with temp-then-rename, and the `exports` row is recorded with its `segments_hash`.

Any segment change deletes the generation's `exports` rows. The worker does that when it commits a new take;
the API does it on edit, insert and delete.

## Consequences

- This departs from the spec's handler list (the worker loses `export`). It is listed as an open question for
  the owner, and the plan must reflect it.
- The non-audio p95 < 200 ms target is unaffected: export runs off the event loop, and export endpoints count
  as audio endpoints.
- Exports work even when the worker is down.

## Revisit when

- Exports become much larger (for example multi-hour audiobooks, or 48 kHz stereo) and the API's memory spikes
  matter. Then stream the concatenation chunk by chunk, or move it to a worker job.
- The API and the blob storage are split across machines (S3). Then build exports wherever the blobs are
  cheapest to read.
