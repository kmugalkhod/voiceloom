# Review: Voiceloom v1 — local voice studio

Reviewed: 2026-12-10 · Against: spec.md, plan.md, REVIEW.md, sdlc/ARCHITECTURE.md · Diff: main..team/2026-12-09-voice-studio-v1 (d450d96)
Passes: bugs, security and compliance reviewers in parallel, plus a fresh-context verifier. A second bugs+security pass ran over the fix commits. Every Important finding was checked against the code by the lead before it was fixed.

## Tally
Important: 0 · Nit: 5 · Pre-existing: 0

All Important findings from both rounds are fixed on the branch, each with a test that failed before its fix (`review-fix:` commits 24a1ba3..d450d96). They are listed below for the record.

## Important
Fixed in round 1:
- [bugs] voiceloom/worker/handlers.py — a blob write or commit failure after synthesis left the segment `generating` forever, and a commit failure left the voice `preparing`. Fixed in 24a1ba3: the take is stored inside a guard that marks the segment or voice failed.
- [bugs] worker/handlers.py + services/segments.py — after a worker crash followed by a cancel, a segment could stay `generating` and never be re-enqueued. Fixed in 24a1ba3: `has_active_for_segment`, `cancel`/`_reopen` and the stale path hand the segment back.
- [bugs] frontend/src/pages/StudioPage.tsx — after a resume the page stayed "Cancelled" and hid the Cancel button. Fixed in 0de50a1.
- [bugs] services/voices.py — a failed preview was re-enqueued on every poll, about 80 jobs at priority 10. Fixed in 024a86e and bc14ac4: a 409 `preview_failed` with a 5-minute cooldown and a fixed message, and the client stops polling.
- [security] voiceloom/mcp/server.py — MCP ids weren't validated, so a crafted id could write export files outside VOICELOOM_DATA. Fixed in dee903c: strict ULID checks, including on ids the API returns, and resolved paths confined to data/blobs and data/mcp-exports.
- [security] Dockerfile — the usage line published the unauthenticated API on all interfaces. Fixed in 352a979: loopback-only `-p 127.0.0.1:7860:7860`, with a note that TrustedHost is not authentication.
- [compliance] worker/manager.py — the `downloading` state was never set, so the first-download banner could not appear. Fixed in 0632597: `is_cached()` via `hf_cached` (local files only), and a factory error resets the state.
- [compliance][bugs] start.sh + worker/runner.py — the worker was niced twice (to about 19). Fixed in 8317608.
- [compliance] mcp/server.py — the `mcp-exports/` storage wasn't documented. Recorded in plan.md and ARCHITECTURE.md (dee903c).

Fixed in round 2:
- [bugs] frontend/src/api/useGenerationEvents.ts — the client closed the stream on `cancelled` before the final segment event arrived. Fixed in bba9e75.

## Nits
1. [security] GET preview and export endpoints change state without an Origin check. A cross-site `<audio src>` can trigger renders; the impact is CPU only, and requests are deduplicated. Fix later: refuse when Sec-Fetch-Site is cross-site. Not fixed.
2. [security] audio/io.py — ffmpeg decode re-probes the container instead of pinning the allowlisted demuxer (`-f`). Defence in depth only; no exploit found. Not fixed.
3. [bugs] store/sqlite.py:211 — repeated inserts at the same spot halve the float `idx` gap until neighbours collide, after about 50 inserts in one place. Not fixed.
4. [bugs] History search `q` matches the original script text, not edited sentence text. The spec allows this ("title or text"). Not fixed.
5. [ux] There's no theme toggle in the mobile layout, which has no sidebar, and no "System" theme option (optional in DESIGN.md). Not fixed.

Also fixed from round 1, not counted above:
- the dev Vite origin is trusted only in dev mode
- no access log (so history queries aren't logged)
- the export hash includes the title and voice name
- ffmpeg stderr is no longer returned to clients
- the object URL is revoked after a delay (Safari)
- the devserver uses `dev_data_dir()`
- one orb style helper
- the seed guard uses `samefile` plus a `.voiceloom-dev` marker, and builds its sqlite URI safely
- the SSE server keeps a cancelled stream open until no segment is generating

## Verification
- `python3 .sdlc/bin/sdlc.py verify` on d450d96: setup SKIP (unchanged), build PASS, test PASS (pytest 574 passed, 3 engine tests deselected; vitest 153 passed), lint PASS.
- Fresh-context verifier on df2b095 with the fake engine, all PASS:
  - `./start.sh` comes up with the worker alive
  - a 5-sentence generation over SSE reaches done
  - PATCHing sentence 3 regenerates only sentence 3
  - WAV (24 kHz), MP3 (192 kbps, 44.1 kHz), timings JSON and SRT, with exact timings
  - MCP `list_voices` matches REST, and `generate_speech` returns file paths
  - cloning a 12 s sample reaches ready
  - SIGTERM and Ctrl+C leave no processes behind, and a second run is detected
- QA agents passed every task. Browser checks were run against the seeded app with Playwright; Studio frames were compared by eye (see the F-13 limitation below).

### Not verified, and needs a person
- **AC-17, NFR-2, NFR-3, real engines (follow-up F-1):** run `.venv/bin/pytest -m engine` and `.venv/bin/python scripts/bench.py` on the Mac. The first run downloads about 1.5 GB of models. Kokoro, Qwen3-TTS and Whisper have only been exercised through their adapters' import and laziness tests.
- **FR-21:** the Dockerfile has never been built, because Docker wasn't running.
- **F-13:** `fidelity.py` loads the literal `/studio/:id`, so the automated design check can't judge Studio frames for a specific narration. QA compared them by eye.
- **AC-14 by hand:** the agents ran it, and the verifier ran it on a temp data dir. A person running `./start.sh` on the default library hasn't been done yet.

## Plan conformance
The diff matches plan.md and ARCHITECTURE.md. Every departure is recorded in plan.md Deviations. The main ones:
- the `services/` layer
- SSE in api/sse.py
- the T-18 event contract
- ExportMenu stays enabled on a partial generation (approved mockup)
- unstarted segments stay `queued` after a cancel, and the UI shows them as Cancelled (T-35)
- Whisper always transcribes the clone sample, and the reference window is about 15 s (T-29, T-34)
- MP3 is encoded at 44.1 kHz and 192k, with EXPORT_FORMAT_VERSION in the export hash (T-36)
- `scripts/seed.py` writes directly to the store, with the seed command set by the lead on the human's F-12 answer
- the theme toggle (T-37)
- the MCP `mcp-exports/` fallback
- the files outside the planned file list

Status is `implemented`. ARCHITECTURE.md is updated for T-29, T-36, `rss_mb`/`downloading`, VOICELOOM_DEV_ORIGINS and mcp-exports.

## CLAUDE.md updates
- Done: the Architecture section lists `voiceloom/services/` and `scripts/`, and Commands notes that real-engine tests run manually with `-m engine`.
- Proposed for "Things Claude gets wrong", because it happened more than once in this change: "plan.md Deviations is append-only and merged with `merge=union` (see .gitattributes); never rewrite other tasks' entries." It also proposes: "A task's file list decides whether QA needs a mockup frame; give backend tasks no frontend files."
