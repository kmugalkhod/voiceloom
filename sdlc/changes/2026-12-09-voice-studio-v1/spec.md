# Spec: Voiceloom v1 — local voice studio

From: intent.md (9117ba4) · Status: accepted · Record: none
Skills applied: none project-specific (no policy skills in `.claude/skills/`; `sdlc/MISSION.md` not filled in). REVIEW.md security pass used as the security baseline. `impeccable` is applied in the design stage.

## Summary
Voiceloom is a single-user voice studio that runs natively on an Apple Silicon Mac. You paste a script, pick a
stock or cloned voice, and get a narration generated sentence by sentence. Any sentence can be edited and
regenerated on its own. The narration exports as WAV, MP3 and a timings file. Every generation is kept in a
history. The same features are exposed through a local REST API and an MCP server.

There are four processes:
- a FastAPI **API** that serves the built React UI and handles requests, but never loads a model
- a **worker** that takes jobs one at a time from a SQLite-backed queue and unloads the model when idle
- the **MCP server**, a thin client of the REST API
- the **browser**

## Functional requirements

### Voices
- **FR-1** The app lists every available voice: the stock voices of the stock engine, plus all saved cloned
  voices. Each voice shows its name, kind (`stock` | `cloned`), engine, language and creation date (cloned voices only).
- **FR-2** Each stock voice can be previewed with a short fixed sentence. Previews are generated once through
  the queue and cached.
- **FR-3** The user can create a cloned voice by uploading an audio sample, giving a name and ticking a consent
  box ("This is my voice or I have permission to use it").
  - Accepted formats: WAV, MP3, M4A, FLAC and OGG/WebM, up to 20 MB.
  - Accepted length: 10–90 s; the UI recommends 30–60 s.
  - The user may type the exact words spoken in the sample. If they don't and the cloning engine needs a
    transcript, the worker produces one locally (see concern C-2).
- **FR-4** On upload, the sample is validated and normalised (mono, engine sample rate, loudness-normalised,
  silence trimmed). Any embedding or speaker prompt the engine needs is prepared by a `prepare_voice` job, and
  the voice is not `ready` until that job succeeds. Invalid samples are rejected with a clear reason: wrong
  format, too short, too long, silent, or clipped.
- **FR-5** A cloned voice can be renamed and deleted. Deleting removes its sample and derived files.
  Existing generations keep their audio and show the voice as "deleted".

### Generation (text to speech, long scripts)
- **FR-6** The user creates a generation from a title (optional; defaults to the first words), a script of up to
  20,000 characters and a voice. Optional settings: speed (0.7–1.3, where the engine supports it) and the pause
  between sentences (0–2000 ms, default 300 ms).
- **FR-7** The script is split into segments, one per sentence:
  - It handles common abbreviations (Mr., Dr., e.g., U.S.), decimals and numbers (3.14, $1.5M), ellipses,
    quotes and brackets, and treats line breaks and blank lines as hard boundaries.
  - A sentence longer than the engine's maximum (default 300 characters) is split further at a clause
    boundary (`;`, `:`, `,`, dash), or at a word boundary as a last resort.
  - Empty segments are dropped.
  - Splitting is deterministic: the same text always gives the same segments.
- **FR-8** Creating a generation enqueues one job per segment, in order. The worker generates each segment and
  stores its audio. Segment status moves `queued` → `generating` → `done` | `failed`, with an error message on
  failure. A failed segment does not stop the others.
- **FR-9** Progress is streamed over Server-Sent Events, one event per segment status change, plus a
  generation-level summary (`done_count`, `total`, `status`). A client that connects or reconnects
  mid-generation first receives the current state, then live events. `Last-Event-ID` is honoured.
- **FR-10** In the segment list, each segment can be:
  - **played**;
  - **edited** — saving new text marks only that segment `queued` and regenerates only it;
  - **regenerated** with the same text — a new take, the old audio is replaced once the new one succeeds.

  Other segments are not touched. Editing one segment's text into several sentences keeps it as one segment
  (no re-split). An explicit "split" action is out of scope for v1.
- **FR-11** Segments can be inserted (after a given segment) and deleted. Inserting enqueues generation for the
  new segment only.
- **FR-12** A generation can be cancelled: queued jobs for it are dropped, and the running segment finishes or
  is abandoned. A generation can also be deleted, which removes its rows and audio.
- **FR-13** Full-narration playback: the UI plays the segments in order with the configured pause, and
  highlights the segment that is playing.

### Export
- **FR-14** A generation whose segments are all `done` can be exported as:
  - (a) **WAV** — 16-bit PCM at the engine's native rate: the segments in order, joined by the configured
    silence, with a short fade at each joint to avoid clicks;
  - (b) **MP3** — 192 kbps CBR, encoded from the same audio with ffmpeg;
  - (c) a **timings file** in JSON:
    `{"generation_id","title","voice","sample_rate","duration","segments":[{"index","text","start","end"}]}`,
    with start/end in seconds (3 decimals). Each segment's start/end measure that segment's own audio, so
    the pause between sentences belongs to no segment.
  - (d) **SRT** subtitles built from the same timings.

  Exports are built on demand and cached until a segment changes. Exporting with failed or pending segments is
  refused with a message listing which segments are not ready.

### History
- **FR-15** History lists all generations, newest first, with title, voice, created/updated time, segment count,
  total duration and status (`queued` | `generating` | `done` | `partial` | `failed` | `cancelled`). It is
  paginated (50 per page) and searchable by title or text.
- **FR-16** From history the user can replay a generation (full narration), download WAV/MP3/timings, open it
  in the studio to edit, or delete it.

### API, MCP, run
- **FR-17** All features above are available through a REST API under `/api` (shapes below), with an OpenAPI
  document at `/api/docs`. The UI uses only this API.
- **FR-18** The MCP server (stdio transport, launched as `voiceloom-mcp`) exposes these tools:
  - `list_voices`
  - `generate_speech(text, voice, title?, wait=true, timeout_s=600)` — returns the generation id, status and
    the absolute paths of the WAV, MP3 and timings files when done
  - `get_generation(id)`
  - `regenerate_segment(generation_id, index, text?)`
  - `export_generation(id, format)`
  - `list_history(limit, query?)`

  It calls the REST API (`VOICELOOM_URL`, default `http://127.0.0.1:7860`) and never loads a model. The README
  shows the Claude Desktop / Claude Code config snippet.
- **FR-19** `./start.sh` on macOS:
  - checks its prerequisites (python ≥ 3.11, node ≥ 20, ffmpeg) and prints the fix for anything missing;
  - creates `.venv` and installs dependencies if needed;
  - builds the frontend if `dist` is missing or stale;
  - starts the API and the worker, waits for `/api/health`, and opens the UI in the default browser;
  - stops both processes cleanly on Ctrl+C.

  A second run while one is already running opens the browser and exits.
- **FR-20** `/api/health` reports API status, worker heartbeat (last seen; the worker counts as alive if seen
  within the last 15 s), the loaded engine (or none), queue depth and free disk space. The UI shows a banner
  when the worker is down, and jobs stay queued until it is back.
- **FR-21** A `Dockerfile` (with a short `docs/gpu-hosting.md`) builds an image that can run the API or the
  worker with a CUDA engine. It is not used by `start.sh` and not run in CI.

## Non-functional requirements
- **NFR-1 Responsiveness.**
  - The API never imports model libraries; a test asserts that `torch`, `mlx` and the engine packages are not
    imported by the API module.
  - Non-audio API endpoints answer in p95 < 200 ms while the worker is busy.
  - The worker runs at lowered priority (`nice` 10) and uses one job at a time.
- **NFR-2 Memory.**
  - The worker keeps at most one engine loaded.
  - After `VOICELOOM_IDLE_UNLOAD_S` (default 300) without jobs, it unloads the model and frees the
    MPS/MLX cache; RSS drops below 600 MB.
  - Peak RSS while generating stays below 8 GB on a 16 GB machine.
  - Switching engines (stock → cloned voice) unloads the previous one first.
- **NFR-3 Speed (goal, measured by `scripts/bench.py`, not CI).** Measured as real-time factor (RTF):
  - stock engine RTF ≤ 0.5 on an M4 Air, i.e. 10 s of audio in ≤ 5 s;
  - cloning engine RTF ≤ 1.5;
  - first-segment latency after a cold start ≤ 30 s, excluding the first model download.
- **NFR-4 Reliability.**
  - Queue claims are atomic. A job running when the worker died is re-queued on worker start, up to 2
    attempts, then marked `failed`.
  - SQLite runs in WAL mode.
  - Audio files are written to a temp name and renamed into place, so a reader never sees a partial file.
- **NFR-5 Security / privacy.**
  - The API binds to 127.0.0.1 only by default (`VOICELOOM_HOST` to override, with a warning that there is no
    auth). CORS is off, since there is a single origin.
  - Uploads are checked by content (decoded with ffmpeg/soundfile), not by extension, and capped in size.
  - No user-supplied path reaches the filesystem: audio is addressed by ID only, and stored paths are
    generated server-side.
  - SSE and audio endpoints validate IDs.
  - No telemetry. Model downloads are the only network traffic and happen only on first use. After that,
    `HF_HUB_OFFLINE=1` works.
  - Logs never contain script text beyond a 60-character preview.
- **NFR-6 Extensibility.** Storage (`MetadataStore`, `BlobStore`), the queue (`JobQueue`) and engines
  (`TTSEngine`) are Python interfaces. The SQLite, local-folder and local-worker implementations are chosen by
  config. A fake engine and an in-memory blob store exist for tests.
- **NFR-7 Accessibility.**
  - Everything works by keyboard, with visible focus, labelled controls and status changes announced through
    an ARIA live region.
  - Contrast meets WCAG AA.
  - The playback position isn't conveyed by colour alone.
- **NFR-8 Testability.**
  - The whole backend test suite runs without downloading or loading a real model.
  - Real-engine smoke tests are opt-in: `pytest -m engine`.

## Design

### Components and changes
Python package `voiceloom/`:
- `api/` — FastAPI app, routers, SSE, static file serving of `frontend/dist`.
- `worker/` — run loop, idle unload, heartbeat, job handlers: `generate_segment`, `prepare_voice`,
  `preview_voice`, `export`.
- `engines/` — the `TTSEngine` protocol (`load()`, `unload()`, `voices()`, `synthesize(text, voice, **opts)
  -> (np.ndarray, sr)`, `prepare_voice(sample) -> artifacts`, `max_chars`, `sample_rate`,
  `supports_cloning`), the two real adapters the architect picks, and `FakeEngine`.
- `store/` — `MetadataStore` (SQLite), `BlobStore` (local folder under `VOICELOOM_DATA`, default
  `~/Library/Application Support/Voiceloom`, overridable to `./data`).
- `queue/` — the `JobQueue` interface and its SQLite implementation.
- `text/` — splitter.
- `audio/` — normalise, concatenate, encode, timings.
- `mcp/` — MCP server.

The frontend lives in `frontend/` (React + Vite + TypeScript), and `./start.sh`, `Dockerfile` and
`scripts/bench.py` sit at the repo root. The architect fixes the concrete models, libraries and process
layout in ARCHITECTURE.md.

### Data and interfaces
SQLite tables (metadata):
- `voices(id, name, kind, engine, engine_voice_id, language, status, sample_blob, artifacts_blob, transcript, created_at, deleted_at)`
- `generations(id, title, voice_id, text, settings_json, status, created_at, updated_at)`
- `segments(id, generation_id, idx, text, status, error, audio_blob, duration_s, take, updated_at)` — `idx` is a float or rank key, so inserts need no renumbering
- `jobs(id, kind, payload_json, status, attempts, priority, generation_id, segment_id, created_at, started_at, finished_at, error)`
- `exports(generation_id, format, blob, built_at, segments_hash)`

REST (JSON; IDs are ULIDs):

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/voices` | list (FR-1) |
| POST | `/api/voices` (multipart: `file`, `name`, `consent=true`, `transcript?`) | clone → 202 + voice `preparing` |
| PATCH / DELETE | `/api/voices/{id}` | rename / delete |
| GET | `/api/voices/{id}/preview` | audio/wav (enqueues and returns 202 if not cached) |
| POST | `/api/generations` `{title?, text, voice_id, settings?}` | 201 + generation with segments |
| GET | `/api/generations?page&q` | history |
| GET / DELETE | `/api/generations/{id}` | detail with segments / delete |
| POST | `/api/generations/{id}/cancel` | cancel |
| GET | `/api/generations/{id}/events` | SSE: `segment` and `generation` events, `id:` = monotonically increasing event seq |
| PATCH | `/api/generations/{id}/segments/{sid}` `{text}` | edit → regenerates only that segment |
| POST | `/api/generations/{id}/segments/{sid}/regenerate` | new take |
| POST | `/api/generations/{id}/segments` `{after_id?, text}` | insert |
| DELETE | `/api/generations/{id}/segments/{sid}` | delete segment |
| GET | `/api/segments/{sid}/audio` | audio/wav |
| GET | `/api/generations/{id}/export/{wav\|mp3\|json\|srt}` | file download (409 + not-ready list if incomplete) |
| GET | `/api/health` | FR-20 |

Errors use one JSON shape: `{"error": {"code", "message", "details?"}}`.

### UX
The look follows the ElevenLabs studio: a calm, dark-capable, content-first layout. The design stage produces
DESIGN.md and a mockup.
- **Shell:** a left sidebar with Studio, Voices and History, plus a worker status dot (idle / loading model /
  generating / offline). The main area is on the right.
- **Studio (new):**
  - a title field and a large script editor with a character counter (n / 20,000);
  - a voice picker (searchable, grouped Stock / My voices, with a ▶ preview per voice);
  - collapsible settings (speed, pause);
  - a primary "Generate" button, disabled when the script is empty, the voice is missing or the script is
    over the limit.
- **Studio (generation open):**
  - A segment list. Each row shows the index, the text, a status chip (queued / generating with spinner /
    done with duration / failed with reason and Retry) and the actions ▶ play, ✎ edit inline (Save
    regenerates, Esc cancels), ↻ regenerate, ⋯ (insert below, delete).
  - A sticky bottom player plays the full narration, with a progress bar that marks segment boundaries and
    highlights the segment being played.
  - A header shows overall progress "12 / 40 sentences", plus Cancel and Export ▾ (WAV / MP3 / Timings JSON /
    SRT). Export is disabled with a tooltip until the narration is complete.
- **Voices:**
  - Stock and My voices sections, shown as cards (name, language, ▶ preview).
  - "Clone a voice" opens a dialog: drop zone or file picker, live length check (10–90 s, recommends 30–60 s),
    name, optional transcript, consent checkbox (required) and the licence note for the cloning model.
  - It shows the voice as Preparing, then Ready, or Failed with a reason.
  - Rename and delete with confirmation.
- **History:**
  - A searchable table: title, voice, date, duration, status, and row actions (▶ play, ⤓ download menu, Open,
    Delete with confirmation).
  - An empty state links to Studio.
- **States to design:** empty (no generations, no cloned voices), loading, generating (mixed statuses), failed
  segment, worker offline banner, export not ready, upload rejected (each reason), model first download
  ("Downloading model… this happens once").

## Acceptance criteria
Unless noted, each criterion runs against the fake engine.

- **AC-1 (FR-1)**
  - **Given** the stock engine and one ready cloned voice
  - **When** GET `/api/voices`
  - **Then** the stock voices and the cloned voice are listed with `kind` set correctly.
- **AC-2 (FR-3, FR-4)**
  - **Given** a 40 s WAV and `consent=true`
  - **When** POST `/api/voices`
  - **Then** 202 with status `preparing`, a `prepare_voice` job is queued, and after the worker runs it the
    voice is `ready`.
  - Without consent → 422.
  - A 5 s, a 120 s or a non-audio file → 422 with codes `too_short`, `too_long` or `not_audio`.
- **AC-3 (FR-7)**
  - **Given** `"Dr. Smith paid $3.50. Then he left!\n\nNew para"`
  - **When** split
  - **Then** the segments are `["Dr. Smith paid $3.50.", "Then he left!", "New para"]`.
  - A 900-character sentence becomes ≥ 3 segments, each ≤ 300 characters, split at commas or words.
  - Splitting the same input twice gives identical output.
- **AC-4 (FR-8, FR-9)**
  - **Given** a 5-sentence script
  - **When** a generation is created and the worker runs
  - **Then** the SSE stream emits status events for all 5 segments in order and a final generation `done`.
  - A client reconnecting with `Last-Event-ID` gets the current state and the events after that ID only.
- **AC-5 (FR-8)**
  - **Given** the engine fails on segment 3
  - **Then** segments 1, 2, 4 and 5 are `done`, segment 3 is `failed` with an error, and the generation is
    `partial`.
- **AC-6 (FR-10)**
  - **Given** a done 20-segment generation
  - **When** segment 7's text is PATCHed
  - **Then** exactly one `generate_segment` job is enqueued, for segment 7, only segment 7's audio and `take`
    change, and the cached exports are invalidated.
- **AC-7 (FR-11, FR-12)**
  - Inserting after segment 2 creates a segment ordered between 2 and 3 and enqueues only it.
  - Cancelling while queued leaves no queued jobs for that generation, and its status becomes `cancelled`.
- **AC-8 (FR-14)**
  - **Given** a done generation with segment durations [1.0, 2.0, 1.5] s and pause 300 ms
  - **When** exported
  - **Then:**
    - the WAV duration is 5.1 s ± 1 frame;
    - the timings are [0.000–1.000, 1.300–3.300, 3.600–5.100];
    - the MP3 decodes to the same duration ± 50 ms;
    - the SRT has 3 cues with matching times.
  - With a failed segment, the export → 409 listing that segment.
- **AC-9 (FR-15, FR-16)**
  - **Given** 60 generations
  - **When** GET `/api/generations?page=1`
  - **Then** 50 newest-first; `q` filters by title or text; DELETE removes rows and audio files.
- **AC-10 (FR-18)**
  - **Given** the API and worker are running with the fake engine
  - **When** the MCP `generate_speech` tool is called with `wait=true`
  - **Then** it returns status `done` and existing WAV, MP3 and timings paths.
  - `list_voices` returns the same voices as REST.
- **AC-11 (NFR-1)**
  - Importing `voiceloom.api` does not import `torch`, `mlx` or any engine package.
  - While a slow fake job runs, GET `/api/generations` answers in < 200 ms.
- **AC-12 (NFR-2)**
  - **Given** `VOICELOOM_IDLE_UNLOAD_S=1`
  - **When** the worker finishes a job and stays idle for 1.5 s
  - **Then** the engine's `unload()` was called and health reports no loaded engine.
  - A job for a different engine unloads the current engine before loading the new one.
- **AC-13 (NFR-4)**
  - **Given** a job left `running` by a dead worker
  - **When** a worker starts
  - **Then** the job is re-queued with `attempts` incremented.
  - After 2 attempts it is `failed`.
  - Two workers polling concurrently never claim the same job.
- **AC-14 (FR-19, FR-20)**
  - `./start.sh` on a machine with everything installed starts both processes, `/api/health` reports the
    worker alive within 20 s, and Ctrl+C leaves no Voiceloom process running.
  - Checked manually or by a QA agent, not in unit CI.
- **AC-15 (NFR-5)**
  - The server listens on 127.0.0.1 by default.
  - The segment audio and export endpoints reject non-ULID IDs with 404 or 422.
  - A 25 MB upload → 413.
- **AC-16 (UI)**
  - In the browser: paste a 5-sentence script, pick a voice and Generate. The rows go from queued to done
    live; editing row 3 regenerates only row 3; Export ▾ downloads all four formats.
  - History shows the generation and replays it.
  - The cloning dialog blocks submit without consent.
- **AC-17 (real engines, opt-in `-m engine`)**
  - With the real stock engine, a 2-sentence script produces non-silent audio at the engine's rate.
  - With the real cloning engine and a bundled public-domain sample, a cloned voice is prepared and
    synthesises non-silent audio.

## Open questions carried from intent.md
- **Single local user, 127.0.0.1, no auth** — adopted (NFR-5). Auth stays out of scope.
- **English first** — v1 guarantees English. Other languages appear only if the chosen engines support them,
  and the voice picker shows each voice's language.
- **M4 / 16 GB** — NFR-2 and NFR-3 are set for 16 GB, and the architect must pick models that fit.
- **One-time model download** — adopted. The UI shows a "downloading model (once)" state, and later runs work
  offline.
- **Consent note** — FR-3 makes it a required checkbox.
- **ffmpeg for MP3** — adopted (FR-14). `start.sh` checks for it.
- **Speed target** — NFR-3 sets goals for the bench script.

## Flagged concerns
- [x] **C-1 Model licences — policy: open-source licence / personal use — owner: Kunal Mugalkhod.**
  - Some of the strongest free cloning models ship weights under non-commercial or custom licences, for
    example CC-BY-NC or the Coqui Public Model License. That is fine for personal use, but Voiceloom could
    not be used commercially with them.
  - **Recommendation:** allow non-commercial weights for v1 (personal use). The architect records each
    model's licence in ARCHITECTURE.md, and the UI shows the cloning model's licence in the clone dialog.
    Prefer Apache/MIT weights where quality is comparable.
  - **Approving this spec accepts the recommendation.** To require commercially usable weights only, reply
    "C-1: commercial only".
- [~] ASSUMED: **C-2 Sample transcript** — when the cloning engine needs the words spoken in the sample and the
  user leaves the transcript empty, the worker transcribes the sample locally with a small open-source ASR
  model (e.g. a Whisper variant on MLX). This is offline and free, and loaded only for `prepare_voice` —
  that's better than forcing the user to type it.
- [~] ASSUMED: Upload only for samples. In-browser recording is a cheap follow-up but isn't asked for in v1.
- [~] ASSUMED: Regenerating keeps only the latest take per segment. Takes history (A/B between takes) is a
  later feature; `take` is kept as a counter.
- [~] ASSUMED: Pause between sentences is one global setting per generation. Per-segment pauses and SSML are
  out of scope.
- [~] ASSUMED: Timings are per sentence, not per word. Word-level alignment isn't asked for.
- [~] ASSUMED: Data lives in `~/Library/Application Support/Voiceloom` by default, so a `git clean` can't
  wipe the user's voices. `VOICELOOM_DATA` overrides it.
- [~] ASSUMED: Port 7860 for the API/UI, overridable by `VOICELOOM_PORT`.
- [~] ASSUMED: The MCP server uses stdio transport only; it's what Claude Desktop and Claude Code use for
  local servers.

## Risks
- **Model quality vs. memory on a fanless 16 GB Air.**
  - Cloning models can be slow or heavy, and thermal throttling can stretch long scripts.
  - Mitigations: one job at a time, idle unload, the bench script, and the engine interface so a model
    can be swapped.
- **MPS/MLX library churn.**
  - Apple Silicon support in TTS libraries changes fast.
  - Mitigations: pin versions, and smoke-test with `-m engine`.
- **Sentence splitting quality.**
  - Edge cases will surface in real scripts.
  - Mitigations: the splitter is isolated and table-tested, and users can edit or insert segments to
    correct it.
- **Voice misuse.**
  - Cloning someone else's voice.
  - Mitigations: a consent checkbox and local-only use. There is no technical enforcement, which is
    acceptable for a single-user local tool.
- **First-run download size** (several GB): shown clearly in the UI and README.
