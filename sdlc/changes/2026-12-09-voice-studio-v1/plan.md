# Plan: Voiceloom v1 — local voice studio

From: spec.md (8465d2b) · Status: implemented · Accepted by: Kunal Mugalkhod
Architecture: sdlc/ARCHITECTURE.md (approved, ADR-0001…0007). Built within it: no component, store or queue beyond it.

<!-- Status: draft -> accepted (engineer; tech lead for higher-risk) -> implemented.
     Keep this file in sync with the code: a deviation updates plan.md in the same commit. -->

## Files that change
Everything is new: the repo holds only README.md and the SDLC files.

**Python package** (`voiceloom/`, Python 3.12 venv; the core also runs on 3.11–3.13):

| Path | Why |
|---|---|
| `pyproject.toml` | Package metadata, core deps, `engines` and `dev` extras, console scripts `voiceloom-api`, `voiceloom-worker`, `voiceloom-mcp`, ruff and pytest config (`-m "not engine"` by default, marker `engine`). |
| `voiceloom/__init__.py`, `voiceloom/config.py` | `Settings` (pydantic-settings, every `VOICELOOM_*` variable in the ARCHITECTURE Configuration table), `data_dir()` with `0700`. |
| `voiceloom/ids.py` | ULID creation and validation (`python-ulid`), FastAPI `Path` validator. |
| `voiceloom/errors.py` | `AppError(code, message, status, details)` and the `{"error": {...}}` JSON shape. |
| `voiceloom/store/__init__.py` | `MetadataStore`, `BlobStore` Protocols. |
| `voiceloom/store/sqlite.py` | `SqliteMetadataStore`: schema (all tables and indexes in ARCHITECTURE "Data"), WAL, `busy_timeout`, FKs, `transaction()` context manager (`BEGIN IMMEDIATE`), CRUD for voices, generations, segments, exports, events, worker_status. Generation status derivation in the same transaction as each segment change. |
| `voiceloom/store/blobs.py` | `LocalBlobStore` (atomic tmp + `os.replace`, root confinement, `local_path`) and `MemoryBlobStore` (tests). |
| `voiceloom/queue/__init__.py`, `voiceloom/queue/sqlite.py` | `JobQueue` Protocol and `SqliteJobQueue`: `enqueue`, `claim(worker_id, loaded_engine)`, `complete`, `fail`, `cancel_for_generation`, `drop_queued_for_segment`, `requeue_orphans`, `depth`, `prune`. ADR-0004. |
| `voiceloom/events.py` | `append_event(tx, generation_id, type, payload)`, plus `EventPoller`: the one shared asyncio poller that fans out to subscribers. ADR-0005. |
| `voiceloom/text/split.py` | Deterministic sentence splitter (FR-7): abbreviations, decimals and currency, ellipses, quotes and brackets, hard line breaks, long-sentence clause and word fallback. |
| `voiceloom/audio/io.py` | ffprobe/ffmpeg wrappers (container allowlist, `-protocol_whitelist file`, `-nostdin`, timeout), decode to mono float32 24 kHz, write PCM16 WAV. |
| `voiceloom/audio/sample.py` | Sample validation and normalisation (FR-4): trim silence, length, silent and clipped checks, LUFS normalisation (pyloudnorm). |
| `voiceloom/audio/export.py` | Export Builder (ADR-0006): concatenate with pause and 5 ms fades, timings JSON, SRT, MP3 via ffmpeg, `segments_hash`, per-generation lock. |
| `voiceloom/services.py` | Use-case layer shared by the routers: create, edit, regenerate, insert, delete segments; cancel and delete generations; clone, rename and delete voices. Each runs as one transaction that writes rows, jobs and events. |
| `voiceloom/api/app.py` | `create_app(settings, store, blobs, queue)`: routers, TrustedHost + Origin check + JSON content-type middleware, error handlers, `StaticFiles` for `frontend/dist` with SPA fallback, `/api/docs`. |
| `voiceloom/api/routes_voices.py`, `routes_generations.py`, `routes_segments.py`, `routes_exports.py`, `routes_health.py`, `sse.py` | The REST surface in spec "Data and interfaces", plus SSE (sse-starlette, snapshot then live, `Last-Event-ID`, 15 s keep-alive). |
| `voiceloom/api/__main__.py` | `uvicorn` launch on `VOICELOOM_HOST` and `VOICELOOM_PORT`, with a warning if the host isn't loopback. |
| `voiceloom/engines/base.py` | `TTSEngine` and `Transcriber` Protocols, `SynthResult`, `VoiceInfo` (incl. `licence`). |
| `voiceloom/engines/registry.py` | Name → adapter factory, imported lazily. `stock_voices(engine)` reads the JSON manifest without importing the adapter. |
| `voiceloom/engines/fake.py` | `FakeEngine` (deterministic sine/noise audio, length ∝ text, configurable failure on a given text or index, configurable delay) and `FakeTranscriber`. |
| `voiceloom/engines/kokoro.py`, `kokoro_voices.json` | Kokoro adapter via mlx-audio (`load()` imports mlx inside), the English voice manifest (`a` and `b` langs). |
| `voiceloom/engines/qwen3tts.py` | Qwen3-TTS clone adapter via mlx-audio: `prepare_voice` picks the reference window, `synthesize` uses `ref.wav` + `ref_text`. |
| `voiceloom/engines/whisper.py` | Whisper transcriber via mlx-audio STT, with segment timestamps. |
| `voiceloom/worker/manager.py` | Engine Manager: one model at a time, switching, idle unload (`del`, `gc.collect`, `mx.clear_cache` if mlx was imported), state for the heartbeat. |
| `voiceloom/worker/handlers.py` | `generate_segment`, `prepare_voice`, `preview_voice`, all applying the result through the store, with the `rev` check. |
| `voiceloom/worker/runner.py`, `voiceloom/worker/__main__.py` | Claim loop, heartbeat thread (RSS included), orphan re-queue at start, `os.nice`, SIGTERM handling, pruning of events and jobs. |
| `voiceloom/mcp/server.py`, `voiceloom/mcp/__main__.py` | FastMCP stdio server with the six FR-18 tools, an httpx client of the REST API, waiting through SSE with a polling fallback, error mapping, and a "not running" message. ADR-0007. |
| `voiceloom/devserver.py` | Starts the API and worker in one command for QA (`commands.start` in sdlc.yaml): runs both as child processes on `VOICELOOM_PORT`, with `VOICELOOM_ENGINES=fake` unless set. |

**Tests** (`tests/`):
- `conftest.py`: temp data dir, `FakeEngine`, app fixture, and an inline worker fixture that drains the queue synchronously.
- `test_split.py`, `test_store.py`, `test_queue.py`, `test_events_sse.py`, `test_api_voices.py`,
  `test_api_generations.py`, `test_api_segments.py`, `test_export.py`, `test_history.py`, `test_worker.py`,
  `test_security.py`, `test_import_discipline.py`, `test_mcp.py`
- `tests/engines/test_real_engines.py` (`-m engine`)
- `tests/fixtures/`: a short generated tone WAV, plus a script that creates the larger fixtures at test time. No
  copyrighted audio. The AC-17 public-domain speech sample is downloaded by the engine test into the HF cache dir,
  never committed.

**Frontend** (`frontend/`, React + Vite + TypeScript):
- `package.json`, `package-lock.json`, `vite.config.ts` (dev proxy `/api` → 7860, `build.outDir = dist`),
  `tsconfig.json`, `eslint.config.js`, `index.html`, `vitest` setup
- `src/main.tsx`, `src/App.tsx` (router: `/studio`, `/studio/:id`, `/voices`, `/history`)
- `src/api/client.ts` (typed fetch wrappers and the error shape), `src/api/types.ts`, `src/api/sse.ts` (an
  EventSource hook that reconnects)
- `src/components/`: Sidebar with the worker status dot, VoicePicker, ScriptEditor, SegmentList and SegmentRow,
  NarrationPlayer (sequential playback with pause gaps and the highlighted segment), ExportMenu, CloneVoiceDialog,
  VoiceCard, HistoryTable, WorkerBanner, StatusChip, EmptyState, ConfirmDialog
- `src/pages/`: StudioPage, VoicesPage, HistoryPage
- `src/styles/`: tokens from DESIGN.md
- `src/**/*.test.tsx`: Vitest + Testing Library

**Run, packaging and docs:**
- `start.sh`: FR-19 per ARCHITECTURE. Checks prerequisites, sets up the uv 3.12 venv, `pip install -e
  ".[engines]"` if needed, builds `frontend/dist` if it's stale (mtime vs `frontend/src`), PID files, starts both
  processes, waits for health, `open`, traps Ctrl+C, restarts the worker if it exits, and if already running just
  opens the browser.
- `scripts/bench.py`: the NFR-3 RTF and latency bench on real engines, which also prints idle RSS after unload
  (NFR-2).
- `Dockerfile`, `docs/gpu-hosting.md` (FR-21), and `README.md` (modified: quick start, first-run download size,
  the MCP config snippet for Claude Desktop and Claude Code, the API docs link, licences).
- `DESIGN.md` and `design/mockup.html`, which the design stage produces (designer, D-1).
- `.gitignore` (modified: `frontend/dist/`, `data/`, `*.wav` outside fixtures).
- `CLAUDE.md` (modified: Architecture section folders).

## Dependencies
All new.
- **`pyproject.toml`, core** (`requires-python = ">=3.11"`):
  - `fastapi>=0.166,<0.167`
  - `uvicorn[standard]>=0.56,<0.57`
  - `sse-starlette>=3.7,<4`
  - `pydantic-settings>=2.11,<3`
  - `python-multipart>=0.0.20`
  - `python-ulid>=3,<4`
  - `numpy>=2.2,<3`
  - `soundfile>=0.13,<0.14`
  - `pyloudnorm>=0.1.1,<0.2`
  - `httpx>=0.28,<0.29`
  - `mcp>=2,<3`
  - `psutil>=7,<8` (RSS in the heartbeat)
- **`engines` extra** (each marked `python_version < "3.13"`, per ADR-0003):
  - `mlx-audio==0.6.10`
  - `mlx>=0.32.4,<0.33`
  - `misaki==0.9.4` (no `[en]`)
  - `spacy>=3.8,<3.9`
  - `num2words>=0.5.14`
  - `phonemizer-fork>=3.3`
  - `espeakng-loader>=0.2`
  - `en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl`
- **`dev` extra:** `pytest>=8.4,<9`, `pytest-timeout>=2.3`, `ruff>=0.14,<0.15`, `playwright>=1.56,<2` (browser QA and
  the design-fidelity check; approved by the human on F-6: A. It uses the Chromium already cached in
  `~/Library/Caches/ms-playwright`; verify never downloads browsers).
- **`frontend/package.json`:**
  - dependencies: `react@^19.2`, `react-dom@^19.2`, `react-router-dom@^7.9`
  - devDependencies: `vite@^7.2`, `@vitejs/plugin-react@^5.1`, `typescript@~5.9`, `vitest@^4`, `jsdom@^27`,
    `@testing-library/react@^16.3`, `@testing-library/user-event@^14.6`, `@testing-library/jest-dom@^6.9`,
    `eslint@^9.39`, `typescript-eslint@^8.48`, `eslint-plugin-react-hooks@^7`, `globals@^16`
- **System:** ffmpeg and ffprobe (Homebrew, already installed), uv (installed), node ≥ 20 (v22 installed).

The verify setup step (`sdlc.yaml`, set from architecture Q1) installs `.[dev,engines]` into the 3.12 venv. Exact
versions that fail to resolve get the nearest working release, recorded under Deviations.

**Working pins (T-1, resolved by `uv pip install -e '.[dev,engines]'` on Python 3.12, 2026-12-10).** Every
constraint above resolved as written, so nothing is a deviation: fastapi 0.166.0 (starlette 1.10.0),
uvicorn 0.56.0, sse-starlette 3.7.1, pydantic-settings 2.16.4, python-multipart 0.0.34, python-ulid 3.2.1,
numpy 2.5.5, soundfile 0.13.1, pyloudnorm 0.1.1, httpx 0.28.1, mcp 2.3.0, psutil 7.2.2; engines: mlx-audio 0.6.10,
mlx 0.32.5, misaki 0.9.4, spacy 3.8.18, num2words 0.5.14, phonemizer-fork 3.3.2, espeakng-loader 0.2.4,
en_core_web_sm 3.8.0; dev: pytest 8.4.2, pytest-timeout 2.4.0, ruff 0.14.14. `import mlx_audio` works.

## Order of work
Each step leaves `python3 .sdlc/bin/sdlc.py verify` green. Steps 2–5 (backend) and 7 (frontend) are independent
streams once step 1 is in.

1. **Scaffold.**
   - `pyproject.toml`, the `voiceloom` package skeleton with `config.py`, `ids.py` and `errors.py`, and a ruff
     config.
   - The Vite + React + TS app with one smoke test, `npm run build`, `test` (vitest run) and `lint` scripts,
     plus `.gitignore`.
   - A placeholder `tests/test_smoke.py`.
   - Verify goes green end to end. This proves the uv 3.12 + engines install path early.
2. **Core: splitter, store, blobs, queue, events.**
   - `text/split.py`; the store Protocols, `SqliteMetadataStore` (schema and transactions), `LocalBlobStore` and
     `MemoryBlobStore`; `SqliteJobQueue` and `events.py`.
   - Unit tests for AC-3 and AC-13, plus the store and queue semantics.
3. **Audio.** `audio/io.py`, `sample.py` and `export.py`, with tests for AC-8 (durations and timings, MP3 duration,
   SRT) and the sample checks (too short, too long, silent, clipped, not audio).
4. **Engines (fake first) and worker.**
   - The engine Protocols, the registry with stock manifests, and `FakeEngine` and `FakeTranscriber`.
   - The Engine Manager, the handlers and the runner (claim loop, heartbeat, idle unload, orphan re-queue, `rev`
     check, nice).
   - Tests for AC-5, AC-12 and AC-13, and the `rev` stale-take case.
5. **API.**
   - `services.py`, every router, SSE, health, and the security middleware.
   - Static serving with SPA fallback.
   - Tests for AC-1, AC-2, AC-4, AC-6, AC-7, AC-9, AC-11 and AC-15, against the app with an inline fake worker.
6. **MCP server.** The six tools plus an AC-10 test: a real uvicorn on a free port, the worker thread on the fake
   engine, and the MCP tool functions called directly. Also an in-memory MCP client session round-trip.
7. **Frontend.**
   - Implemented against `DESIGN.md` and `design/mockup.html` once the design is approved (the designer runs D-1
     on the board first).
   - API client and types; Sidebar, Studio, Voices and History pages and their components; every state in spec
     "UX" (empty, loading, generating, failed, worker offline, export not ready, upload rejected, model
     downloading).
   - Vitest tests for the components (below).
8. **Real engines.**
   - The Kokoro, Qwen3-TTS and Whisper adapters, with model revisions pinned in config.
   - `tests/engines/test_real_engines.py` (AC-17, `-m engine`, not in verify) and `scripts/bench.py`.
9. **Run and ship.** `start.sh`, `voiceloom/devserver.py`, `Dockerfile`, `docs/gpu-hosting.md`, README and
   CLAUDE.md. A manual AC-14 check (and a QA agent check) of `./start.sh` and Ctrl+C.
10. **End to end.** QA in the browser against `commands.start` (the fake engine) for AC-16. One manual run on the
    real engines (stock and cloned voice), with bench output pasted into review.md.

## Tests that prove it

| AC | Test |
|---|---|
| AC-1 | `test_api_voices.py::test_lists_stock_and_cloned` |
| AC-2 | `test_api_voices.py::test_clone_202_then_ready`, `::test_requires_consent_422`, `::test_rejects_too_short/too_long/not_audio`, plus `test_worker.py::test_prepare_voice_transcribes_when_no_transcript` (FakeTranscriber) |
| AC-3 | `test_split.py`: the spec example, a table of abbreviations, decimals, currency, ellipses, quotes, line breaks; a 900-char sentence ≥ 3 parts ≤ 300 chars; idempotence; property-style checks (no empty segments, concatenation preserves the words) |
| AC-4 | `test_events_sse.py::test_stream_emits_five_segments_then_done`, `::test_last_event_id_resumes_after_seq`, `::test_snapshot_first` |
| AC-5 | `test_worker.py::test_failure_isolated_partial` (FakeEngine fails on index 3) |
| AC-6 | `test_api_segments.py::test_patch_enqueues_exactly_one_job`, `::test_only_that_segment_changes`, `::test_exports_invalidated`; `test_worker.py::test_stale_rev_result_discarded` |
| AC-7 | `test_api_segments.py::test_insert_between_and_enqueue_only_it`; `test_api_generations.py::test_cancel_drops_queued_and_sets_cancelled` |
| AC-8 | `test_export.py::test_wav_duration_and_timings` ([1.0, 2.0, 1.5] s with 300 ms → 5.1 s and the exact timings), `::test_mp3_duration_within_50ms`, `::test_srt_three_cues`, `::test_409_lists_not_ready`, `::test_cached_until_segment_changes` |
| AC-9 | `test_history.py::test_paginates_50_newest_first`, `::test_q_filters_title_and_text`, `::test_delete_removes_rows_and_blobs` |
| AC-10 | `test_mcp.py::test_generate_speech_wait_returns_paths` (files exist), `::test_list_voices_matches_rest`, `::test_api_down_message` |
| AC-11 | `test_import_discipline.py` (subprocess `import voiceloom.api`; asserts that `torch`, `mlx`, `mlx_audio` and `misaki` are not in `sys.modules`); `test_api_generations.py::test_list_fast_while_worker_busy` (slow fake job in a thread, < 200 ms) |
| AC-12 | `test_worker.py::test_idle_unload_after_timeout` (`IDLE_UNLOAD_S=1`), `::test_engine_switch_unloads_first`, plus health reports `loaded_engine: null` |
| AC-13 | `test_queue.py::test_orphan_requeued_attempts_incremented`, `::test_failed_after_max_attempts`, `::test_concurrent_claims_never_duplicate` (2 threads × separate connections, 200 jobs) |
| AC-14 | Manual or QA: `./start.sh` → health alive < 20 s → Ctrl+C → `pgrep -f voiceloom` is empty. Result recorded in review.md. |
| AC-15 | `test_security.py::test_default_bind_loopback` (settings), `::test_non_ulid_ids_rejected`, `::test_upload_over_cap_413`, `::test_foreign_origin_post_403`, `::test_bad_host_400`, `::test_blob_key_cannot_escape_root` |
| AC-16 | Vitest: `ScriptEditor.test.tsx` (counter, disabled states), `SegmentRow.test.tsx` (edit Save calls PATCH for that row only, Esc cancels), `CloneVoiceDialog.test.tsx` (submit blocked without consent, length hint), `ExportMenu.test.tsx` (disabled until complete; four formats), `useGenerationEvents.test.ts` (applies SSE events). Also a QA browser pass on the board. |
| AC-17 | `tests/engines/test_real_engines.py` (`-m engine`): Kokoro two sentences produce non-silent audio at 24 kHz; Qwen3 prepares and synthesises from a public-domain LibriVox clip. Run manually; output goes into review.md. |

## Risks
- **Riskiest step: real engines on mlx-audio (step 8).**
  - The community ports change quickly, and the APIs of `mlx_audio.tts.utils.load_model` and of Qwen3's
    `ref_audio`/`ref_text` handling may differ from the ADR.
  - Mitigations:
    - fake-first design, so nothing else depends on step 8;
    - adapters isolated behind `TTSEngine`;
    - exact pin of `mlx-audio==0.6.10`, plus an early spike in step 1 that only *imports* mlx_audio in the
      venv (no weights);
    - fallbacks as listed in ADR-0001 and ADR-0003: Qwen3 0.6B, then Chatterbox-Turbo.
- **Engines install in verify** (about 1.5 GB, misaki on 3.12, the spaCy wheel URL).
  - If the install breaks on a resolver conflict, every developer is blocked.
  - Mitigation: step 1 does it first and records the exact working pins. If it fails we escalate rather than
    drop the extra.
- **Concurrency between the API and the worker on SQLite.**
  - Lock contention could break NFR-1, and stale takes could overwrite edits.
  - Mitigations:
    - WAL;
    - short `BEGIN IMMEDIATE` transactions;
    - `busy_timeout` 5 s;
    - the `rev` check;
    - the AC-11 timing test;
    - the AC-13 concurrency test.
- **SSE under uvicorn with the shared poller.**
  - Leaks or missed events on reconnect.
  - Mitigations:
    - events are written in the same transaction as the state change;
    - the snapshot and then `seq > last`;
    - an explicit test for reconnect and keep-alive;
    - unsubscribe on disconnect (`finally`).
- **Audio correctness of exports.**
  - Off-by-one frames and sample-rate drift in MP3.
  - Mitigations: timings computed from integer sample counts, and the AC-8 test with exact durations.
- **Upload handling.**
  - ffmpeg as an attack surface.
  - Mitigations: ffprobe allowlist, `-protocol_whitelist file`, timeouts, a size cap while streaming, and the
    security tests.
- **What this could break:** nothing exists yet. The governance files are untouched, and `sdlc.yaml` changed
  only through the approved Q1.

## Alternatives considered
- **PyTorch/MPS upstream packages:** rejected in ADR-0003 (memory release, size).
- **Redis or Celery queue:** rejected in ADR-0004. It adds a daemon, and SQLite meets the single-worker scale.
- **Building exports as worker jobs:** rejected in ADR-0006 (Q2). No model is involved, and an export shouldn't
  wait behind synthesis.
- **WebSockets instead of SSE:** the owner fixed SSE. It's one-way and simpler to reconnect.
- **A frontend component library (MUI, shadcn):** not chosen up front. The designer sets the tokens in DESIGN.md,
  and plain CSS modules keep the bundle small with no extra deps. Revisit if the design calls for one.
- **Playwright e2e in verify:** not added. Browser checks are done by the QA agents on the board, which keeps
  verify fast and without browsers.
- **Splitting with spaCy or NLTK:** rejected for the API side, since it would pull NLP models into the API
  process. A rule-based splitter is deterministic and table-tested.

## Verification target
- `python3 .sdlc/bin/sdlc.py verify` is green, with all four steps:
  - setup: the uv 3.12 venv with `.[dev,engines]` and `npm install`;
  - build: `vite build` to `frontend/dist`;
  - test: `pytest -q` (all ACs except 14, 16-browser and 17) and `vitest run`;
  - lint: `ruff check .` and `eslint`.
- `pytest -m engine` passes on this Mac, and `scripts/bench.py` reports:
  - stock RTF ≤ 0.5;
  - clone RTF ≤ 1.5, or the 0.6B fallback is noted;
  - idle RSS < 600 MB after unload.
- `./start.sh`:
  - opens `http://127.0.0.1:7860`;
  - a 5-sentence script generates live with a stock voice and with a cloned voice;
  - editing sentence 3 regenerates only it;
  - WAV, MP3, JSON and SRT download;
  - History replays;
  - Ctrl+C leaves no processes.
- `voiceloom-mcp`, registered in Claude Code, can `list_voices` and `generate_speech`.
- The UI matches the approved `design/mockup.html` on every listed state.

## Deviations
<!-- Appended during build: date — what changed vs the plan — why. -->
- 2026-12-10 — Layout (from the task breakdown): `voiceloom/services.py` becomes the package `voiceloom/services/`
  (`__init__.py`, `voices.py`, `generations.py`, `segments.py`, `exports.py`); the health route lives in
  `voiceloom/api/app.py` instead of `routes_health.py`; the `EventPoller` lives in `voiceloom/api/sse.py` instead of
  `voiceloom/events.py` (which keeps `append_event`). Extra test files beyond the list above: `test_api_exports.py`,
  `test_blobs.py`, `test_devserver.py`, `test_engines_fake.py`, `test_sample.py`, `test_smoke.py`,
  `tests/engines/__init__.py`, `tests/fixtures/make_fixtures.py`. Why: smaller modules per use case and one test
  file per module, so parallel tasks don't collide.
- 2026-12-10 — Frontend tooling (T-2): `vitest` is pinned `~4.0.18` (still within `^4`) because npm 10.9.2 crashes
  (`Cannot read properties of null (reading 'edgesOut')`) resolving vitest 4.1's optional-peer set with vite 7.
  Added `@types/react@^19.2` and `@types/react-dom@^19.2` (needed for `tsc`, omitted from the list). One
  `tsconfig.json` (noEmit, covers `src` and `vite.config.ts`) instead of the generator's app/node split; the
  generator's oxlint is replaced by the planned eslint flat config; build is `tsc --noEmit && vite build`.
- 2026-12-10 — Frontend API client (T-18): the UI's SSE contract assumptions, which the backend `api/sse.py` and
  services should match. A `segment` event payload is `{segment_id, idx, status, take, duration_s, error}` plus an
  optional `text` for inserted or edited segments; a deleted segment is sent as `status: "deleted"`. The
  `generation` payload's `total` counts the segments in the snapshot that follows it, and the client uses it to
  drop segments missing from a completed snapshot. The history list response is `{items, page, page_size, total}`.
  The client closes the stream itself on a terminal status and reopens it after an edit (`resume()`).
- 2026-12-10 — Shell (T-4, T-5): extra frontend files beyond the task lists: `src/styles/app.css` (the mockup's
  app CSS lifted verbatim, with its `@container app` rule turned into `@media (max-width: 640px)` as the design
  notes ask), `src/components/Icon.tsx` (the mockup's icon sprite lives in `index.html`), and
  `src/api/useHealth.ts` (one `/api/health` poll every 5 s shared by the sidebar dot, the mobile dot and the
  WorkerBanner). ConfirmDialog renders into `<body>` with its scrim and dialog fixed to the viewport. Fonts load
  from Google Fonts as in the mockup; offline, the system fallbacks apply.
- 2026-12-10 — Dev server (T-28): `voiceloom/devserver.py` runs the app `voiceloom.api.__main__.build_app` builds
  (real SQLite store, queue and blob folder) in-process with uvicorn, and starts `python -m voiceloom.worker` as a
  child with the same environment (fake engines unless `VOICELOOM_ENGINES` is set). Its data defaults to the
  repo's gitignored `data/`. Test: `tests/test_devserver.py` (health shows the worker alive).
  T-30: before the app starts it builds `frontend/dist` (`npm --prefix frontend run build`) when the build is
  missing or older than `frontend/index.html` or `frontend/src`; a failed build stops the start;
  `VOICELOOM_DEV_SKIP_BUILD=1` skips it.
- 2026-12-10 — Voices UI (T-9): `src/components/Modal.tsx` holds the shared modal layer (portal, scrim, focus
  trap, Esc, focus restore) used by ConfirmDialog and CloneVoiceDialog. The stock VoiceCard shows its licence as
  the card's tooltip; the visible licence lines (Kokoro under stock voices, Qwen3-TTS/Whisper in the dialog) are
  passed in by the Voices page from `/api/voices` (T-10), never hardcoded. `VoicesPage` gets a first cut (page head,
  "Clone a voice", the created voices) so the dialog can be used in a browser before T-10.
- ExportMenu enabled on partial per approved mockup (spec UX said disabled); the 409 notice lists not-ready sentences (T-23, lead decision)
- 2026-12-10 — Backend core (T-6, T-11 to T-14, dev-1):
  - `Transcriber.transcribe` returns `TranscriptResult(text, segments, language)` rather than a bare segment list,
    so `prepare_voice` gets both.
  - The `JobQueue` Protocol uses the ADR-0004 method names (`complete`, `fail`, `cancel_for_generation`,
    `drop_queued_for_segment`, `requeue_orphans(live_ids, max_attempts) -> (requeued, failed_jobs)`, `prune`).
    `attempts` is counted at claim time, and an orphan fails once `attempts >= VOICELOOM_JOB_MAX_ATTEMPTS`.
  - `worker_status` gains `rss_mb` (heartbeat RSS). Settings gain `VOICELOOM_ASR_ENGINE` (default `whisper`) plus
    `VOICELOOM_FAKE_DELAY_S` and `VOICELOOM_FAKE_FAIL_ON_TEXT`, so QA can slow the fake engine or make it fail.
    With `VOICELOOM_ENGINES=fake`, the worker runs every job, ASR included, on the fake engine.
  - Voice ids: a ULID is a cloned voice (`voices` row). Anything else is a stock voice id for the job's `engine`
    (or `VOICELOOM_STOCK_ENGINE`), and `engine:voice` is also accepted. `prepare_voice` always transcribes
    and picks a short reference window (superseded by T-29 below).
  - The event contract follows the frontend: `segment` events carry `text` on insert or text edit, a deleted
    segment is `status: "deleted"`, and history returns `{items, page, page_size, total}`. `events` rows have no
    FK, so `delete_generation` deletes them explicitly.
  - ruff `line-length` is 120 (was 110), so the SQL strings stay on one line.
- 2026-12-10 — T-29 (dev-1): `prepare_voice` always transcribes the sample with Whisper and cuts a reference window of
  about `VOICELOOM_CLONE_REF_S` (at most +1 s), even when the user typed a transcript. `ref_text` comes from the Whisper
  segments inside the window; the typed transcript is kept only as the voice's `transcript` metadata. Why: Qwen3-TTS
  reads the whole reference before every sentence, so a 90 s reference would break the NFR-3 clone RTF target.
- 2026-12-10 — Voices API (T-8, dev-2): the preview is `GET /api/voices/{id}/preview` as in the spec table (the
  task text said POST): the cached WAV, or 202 `{"status": "pending"}` after enqueueing `preview_voice` once
  (no second job while one is queued or running for the same blob key). A clone that is not `ready` gets 409
  `voice_not_ready`; an unknown stock id gets 404. Missing consent is 422 `consent_required`. The 413 cap is
  `VOICELOOM_MAX_UPLOAD_MB` plus 64 KB for the form fields, checked on `Content-Length` and again while the body
  streams in. Deleting a voice also cancels its queued `prepare_voice`/`preview_voice` jobs.
- T-27: devserver lives in T-28 (T-4 branch); start.sh uses voiceloom.api + voiceloom.worker directly
- 2026-12-10 — T-32 (dev-1): `scripts/seed.py` writes the demo data straight into the store, blob folder and queue under
  `VOICELOOM_DATA` (synthetic WAV audio) instead of through the REST API, because the generations (T-16) and voices (T-8)
  APIs were not on the integration branch yet. Its `{url}` argument is kept for compatibility and only used for an
  optional `/api/health` check. It is repeatable (replaces its own rows by title/name). Its data folder is `--data`,
  else `VOICELOOM_DATA`, else the repo's `./data` from `voiceloom.config.dev_data_dir()`, the one helper the devserver
  should also use for its default (the T-4 devserver has its own `REPO_ROOT / "data"` constant; switch it to the
  helper when T-4 merges). It exits 2 rather than write into the user's library (`~/Library/Application
  Support/Voiceloom`) unless `--i-really-mean-the-user-library` is given. For the board, the human sets
  `commands.seed` in sdlc.yaml (F-9) to: `.venv/bin/python scripts/seed.py {url} --data data`, the folder
  `commands.start` (the devserver) serves. Its worker should use `VOICELOOM_ENGINES=fake` and e.g.
  `VOICELOOM_FAKE_DELAY_S=2` so the generating narration and the preparing voice stay visibly in progress.
- 2026-12-10 — Generations and segments API (T-16, T-17, dev-2):
  - Segments are addressed by id, as in the spec table. `idx` stays the REAL ordering rank (the same value the
    SSE events carry, so the UI can sort REST and SSE data together); REST responses add `position`, the 1-based
    place in the list, which is always contiguous after an insert or delete. "Insert after an index" is
    `after_id`, and an unknown segment (or one from another generation) gets 404.
  - Generation responses add `voice_name`, `voice_deleted` (FR-5: history shows a deleted voice),
    `segment_count` and `total_duration_s`; list rows carry no `segments`.
  - Error codes: `script_too_long`, `empty_script`, `unknown_voice`, `voice_not_ready` (all 422),
    `segment_too_long` (422) and `not_cancellable` (409 when cancelling a finished generation).
  - Editing, regenerating or inserting into a `cancelled` generation resumes it: the status goes back to
    `queued`, and the segments the cancel left queued get their jobs back (priority 30), so it can finish.
  - Edit, regenerate, insert and delete each delete the generation's `exports` rows and their blobs.
- 2026-12-10 — Repo (dev-1, lead): `.gitattributes` sets `sdlc/changes/*/plan.md merge=union`, so parallel task
  branches that each append a Deviations entry merge without conflicts (git keeps both sides' lines). Check the
  merged plan.md for line order after a merge; union does not resolve edits to the same line.
- 2026-12-10 — Exports API and segment audio (T-22, T-33, dev-2): `GET /api/generations/{id}/export/{fmt}` (POST
  is accepted too) calls `build_exports` in the API's threadpool and streams the requested file with
  `Content-Disposition: attachment` and a filename slugged from the title (ASCII, falling back to
  `voiceloom-<id>`). 409 `export_not_ready` lists `{segment_id, index, status}` for every segment that is not
  done; an unknown format is 422. `GET /api/segments/{sid}/audio` lives in `routes_exports.py`: it streams the
  current take (`?take=` is only a cache-buster) and returns 404 for an unknown or deleted segment or one with no
  audio yet. `services.generations._voice_names` is now public as `voice_names`, since exports use it too.
- 2026-12-10 — T-34 (dev-1): the clone reference window always ends where its text ends. Candidates are runs of whole
  Whisper segments within `VOICELOOM_CLONE_REF_S` + 1 s. Only a single segment longer than that on its own is trimmed: at
  the last word that fits if the segment carries word timestamps (`words`), otherwise at a word boundary in proportion
  to its duration (words assumed evenly spread). A proportional trim scores 0.25 lower, so whole segments win when
  they give a comparable window. The Whisper adapter does not request word timestamps yet, so in practice the
  proportional cut applies.
- 2026-12-10 — T-35 (dev-1, lead decision): after `POST /cancel` the API keeps unstarted segments `queued` (segment
  statuses have no `cancelled`). The frontend shows them as "Cancelled" with no spinner while the generation is
  `cancelled`: `segmentChipStatus(segment, generation)` in `components/StatusChip.tsx` maps queued/generating to the
  `cancelled` chip. SegmentRow (T-19, not merged yet) must render its chip through this helper.
- 2026-12-10 — T-32 (dev-1, lead): T-32 tagged on the 'History – populated' mockup frame so fidelity can check seeded
  data; seed command set in sdlc.yaml by the lead (F-12)
- 2026-12-10 — T-36 (dev-2, lead decision): the MP3 export is encoded at 44.1 kHz (`-ar 44100 -b:a 192k`, MPEG-1
  layer III) so it really is the 192 kbps the export menu says. At the engines' 24 kHz an MP3 is MPEG-2, which caps
  at 160 kbps. The WAV, timings and SRT stay at 24 kHz. `tests/test_export.py` checks the bitrate, the sample rate
  and that the MP3 duration matches the WAV within 50 ms, all with ffprobe.
- 2026-12-10 — T-10 (dev-1): the Voices page builds the stock licence line from the stock voices' `licence` field in
  `GET /api/voices` plus a display name per engine (`kokoro` → "Kokoro-82M"; the API has no model display name).
  Cloned voices carry `licence: null`, so the clone dialog's line (Qwen3-TTS 1.7B Base, Apache-2.0; Whisper
  large-v3-turbo, MIT) is the mockup's copy as a constant in `VoicesPage.tsx`. The page polls `GET /api/voices`
  every 2 s only while a cloned voice is `preparing`. The loading state (no mockup frame) uses the existing `.skel`
  shimmer inside `.vcard` tiles; a failed first load shows the `.notice-err` banner with "Try again".
- 2026-12-10 — T-10 QA fix (dev-1): a hovered `.vcard` has a transform, so each card is its own stacking context
  and the open ⋯ menu was painted under the next card, which took the clicks. The card whose menu is open gets
  `vcard-menu-open` (`z-index:10`). Vitest now processes `app.css` (`test.css.include` in vite.config.ts) so a test
  can read the stylesheet with `?raw` and check that rule.
- 2026-12-10 — T-20 (dev-1): Generate is also disabled while the worker is offline (the task's criterion); the
  mockup has no reason copy for it, so the line reads "The worker isn’t running. Generate is back when it is." The
  reasons are checked in this order: empty script, over the limit, no ready voice, worker offline. The voice picker's
  keyboard highlight reuses the option hover colour (`.opt:hover,.opt-active` in app.css), and its preview buttons
  reuse T-9's `usePreview`/`PreviewButton` (now exported from VoiceCard, with a `small` size). The NarrationPlayer
  renders at the end of the page content (the mockup draws it just outside `main.content`) and only once the
  narration is `done`. Edits, regenerates, inserts and deletes call `resume()` on the event stream instead of
  patching rows locally. Cancel shows the cancelled state as soon as `POST /cancel` succeeds.
- 2026-12-10 — T-37 (dev-1, lead decision): a theme toggle in the sidebar footer, beside "Runs on this Mac" (the
  mockup has no theme control). It is an icon button named "Light theme" with `aria-pressed` (a sun icon, and a moon
  while light is on; the moon symbol is added to the sprite in index.html). It sets `data-theme` on `<html>` and
  saves the choice in localStorage (`voiceloom-theme`); `main.tsx` applies the saved theme before the first render,
  and dark stays the default. No "System" option yet. The mobile layout has no sidebar, so the toggle is desktop-only
  for now. Also, /studio/:id treats a 422 (malformed id) like a 404 and shows the not-found state.
- 2026-12-10 — History page (T-24, dev-2): the row download is `ExportMenu` with `variant="icon"` (the designed
  icon button, menu items without sub lines, disabled unless the narration is `done`). Play is enabled for `done`
  and `partial` rows. It fetches the generation and plays it in `NarrationPlayer` (autoPlay from sentence 1)
  below the table. `Generation.voice_deleted` is added to `api/types.ts` for the "(deleted)" voice. The 20 px orb
  uses `historyOrbStyle` in `HistoryTable.tsx`, the same hash as T-9's `orbStyle` (VoiceCard, not on integration
  yet). Fold both into one helper once T-9 merges. The page states follow the search the data was loaded for, so
  clearing a search does not flash the empty-library state.
- 2026-12-10 — T-36 follow-up (dev-2, lead): `segments_hash` now includes `EXPORT_FORMAT_VERSION` (2 = 192 kbps MP3
  at 44.1 kHz), so exports cached by the old 160 kbps encoder are rebuilt on the next download. Bump it whenever
  an encoder changes. Test: `test_export_format_version_is_part_of_the_hash`. The lead also asked to add T-36 to
  the `data-task` of the mockup frame "Studio – done, playing, export open", the frame that shows the MP3
  "192 kbps" label, so fidelity has a frame to check T-36 against. Only that attribute changed.
- 2026-12-10 — T-37 follow-up (dev-1, lead): T-37 is added to the `data-task` of the mockup frame "Studio – done,
  light theme", the frame that shows the light theme, so fidelity has a frame to check T-37 against. Only that
  attribute changed. QA nit: `main.tsx` applied the theme after the CSS loaded, so a slow load could flash dark. An
  inline script in `index.html`'s `<head>`, before the stylesheets, now reads localStorage `voiceloom-theme` and sets
  `data-theme` on `<html>` (light if saved, dark otherwise). It mirrors `theme.ts`, and `main.tsx` still applies the
  theme as a fallback. Tests in `theme.test.tsx` check that the script comes before any stylesheet and gives the
  same result as `storedTheme()`.
- 2026-12-10 — Review fix (MCP, security): `export_path` falls back to `VOICELOOM_DATA/mcp-exports/<generation_id>/
  narration.<fmt>` when the API's blob is not on this machine. This folder was not in the plan; it is now in
  ARCHITECTURE.md's Data section. Every MCP tool rejects an id that is not a ULID (`voiceloom.ids.is_valid_id`),
  including ids the API hands back, and `export_path` checks that both paths resolve inside `data/blobs` and
  `data/mcp-exports`. The existing `test_api_errors_are_mapped` used `01JNOPE…` for an unknown id, which is not a
  ULID (O is outside Crockford base32); it now uses a well-formed unknown ULID so it still exercises the API's 404.
- 2026-12-10 — Review fix (worker state): engines get an optional `is_cached()` (Kokoro, Qwen3-TTS and Whisper
  check their pinned snapshot with `huggingface_hub.snapshot_download(local_files_only=True)` via
  `engines.base.hf_cached`). `EngineManager._switch` reports `downloading` while it loads an engine whose weights
  are not cached, `loading` otherwise; the factory call moved inside the try, so a factory error resets the state
  to `idle`. Tests: `test_manager_reports_downloading_when_the_model_is_not_cached` and neighbours in
  `tests/test_worker.py`.
- 2026-12-10 — Files not in the list above: `voiceloom/store/schema.py` (DDL split out of `sqlite.py`),
  `.dockerignore`, `PRODUCT.md`, `tests/test_qa_s1_shell.py`, `tests/test_qa_s2_voices.py`,
  `tests/test_qa_s3_reference_window.py` (QA regression checks per story), `tests/test_seed.py`,
  `frontend/src/api/useGenerationEvents.ts` (+ test; the SSE hook the Studio uses). Some AC tests sit in other
  files than "Tests that prove it" names: worker and recovery ACs in `test_worker.py`, export ACs in
  `test_export.py` and `test_api_exports.py`, SSE in `test_events_sse.py`, security/host/origin in
  `test_security.py`, and the QA-story checks in `test_qa_s*.py`.
- 2026-12-10 — Review fixes (beyond MCP and worker state above): a failed `preview_voice` job makes
  `GET /api/voices/{id}/preview` answer 409 `preview_failed` (retried after 5 min) instead of re-enqueueing per
  poll, and VoiceCard shows the reason; cancel and resume treat a `generating` segment with no queued or running
  job as `queued` (new `JobQueue.has_active_for_segment`); the Vite origins are trusted only with
  `VOICELOOM_DEV_ORIGINS` (set by the devserver); uvicorn runs without an access log; a cancelled SSE stream
  closes only once no segment is generating; `segments_hash` includes the title and voice name; `start.sh` no
  longer wraps the worker in `nice`; `scripts/seed.py` refuses an unmarked non-empty data folder without
  `--force` (marker `.voiceloom-dev`, written by the devserver and seed.py).
- 2026-12-10 — Review round 2: `preview_failed` carries a fixed message and `retry_after_s`; the job error is only
  logged. The client's `useGenerationEvents` keeps a `cancelled` stream open until no segment is `generating`
  (the server's rule), so the final segment event is applied. `seed.py` opens the DB with `Path.as_uri()`.
