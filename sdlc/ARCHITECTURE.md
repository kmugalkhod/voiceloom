# Voiceloom — architecture

Status: approved  
Approved by: Kunal Mugalkhod on the board  
Approved for: 2026-12-09-voice-studio-v1  
Approved on: 2026-12-09
Change: sdlc/changes/2026-12-09-voice-studio-v1
Updated: 2026-12-09

## Context

Voiceloom is a free, private, ElevenLabs-style voice studio that runs natively on the owner's Apple Silicon
MacBook Air (M4, 16 GB, fanless). A single local user pastes a script, picks a stock or cloned voice, and gets
a narration generated sentence by sentence. Any sentence can be edited and regenerated on its own, and the
result exports as WAV, MP3, timings JSON and SRT. The same features are available to the browser UI, to the
local REST API and to Claude through an MCP server. Models run only in a separate worker process. That process
works one job at a time and releases memory when idle, so the Mac stays responsive.

## Diagram

![Voiceloom architecture diagram](architecture.png)

The picture above is `sdlc/architecture.svg`, rendered from the Mermaid source below; it opens in any browser.
The block below is only the source for that picture. To change the diagram, edit the source rather than the
picture. `sdlc/architecture.drawio` opens in diagrams.net.

```mermaid
flowchart LR
  user((You in the browser))
  claude((Claude via MCP))

  subgraph apiproc [API process]
    api[Web UI and REST API]
  end

  subgraph data [Local data folder]
    db[(SQLite: jobs, events, metadata)]
    blobs[(Audio files)]
  end

  subgraph workerproc [Worker process]
    worker[Job Runner and TTS models]
  end

  user -- "use the studio" --> api
  claude -- "same API calls" --> api
  api == "queue jobs" ==> db
  db == "claim one job" ==> worker
  worker == "save audio" ==> blobs
  worker -- "progress events" --> db
  api -. "live progress SSE" .-> user
  api -- "read audio and export" --> blobs
```

The picture shows only the big pieces. The Components table below breaks them down: the API process also holds
the SSE stream and the Export Builder; the worker holds the Engine Manager with Kokoro, Qwen3-TTS and Whisper
(one model loaded at a time, downloaded from Hugging Face on first use); the MCP server is a separate small
process that calls the REST API.

## Components

| Component | Responsibility | Technology | Owns data | Talks to |
|---|---|---|---|---|
| Static React UI | Studio, Voices and History screens. Uses only `/api`. | React + Vite + TypeScript, built to `frontend/dist`, served by FastAPI `StaticFiles` | none (browser state only) | REST API, SSE Event Stream |
| REST API (`voiceloom.api`) | Validates requests and splits scripts into segments (`voiceloom.text`). Validates and normalises uploads (`voiceloom.audio`). Writes metadata, enqueues jobs and appends API-side events. Health. **Never imports a model library.** | FastAPI 0.166, uvicorn 0.56, pydantic-settings, python-multipart, python-ulid, numpy, soundfile, pyloudnorm, ffmpeg/ffprobe subprocess | `voices`, `generations`, `segments`, `exports` rows; uploaded samples in the blob folder | SQLite (via `MetadataStore`, `JobQueue`), Blob folder (via `BlobStore`), Export Builder |
| SSE Event Stream | `GET /api/generations/{id}/events`. Sends a snapshot of the current state, then live events from the events table. Honours `Last-Event-ID`. One shared poller fans events out to all subscribers. | sse-starlette 3.7 on the API's asyncio loop; a poll query in a thread | none (reads `events`) | Events table, browser, MCP server |
| Export Builder (`voiceloom.audio.export`) | Joins segment WAVs with the configured pause and joint fades into one WAV. Encodes MP3 with ffmpeg and writes timings JSON and SRT. Caches the result by `segments_hash`. Runs in the API's thread pool, with one lock per generation. See ADR-0006. | numpy, soundfile, ffmpeg subprocess (`libmp3lame`, 192 kbps CBR) | export files in the blob folder; `exports` rows | Blob folder, SQLite |
| Job Runner (`voiceloom.worker`) | Claims jobs one at a time (atomic). Handlers: `generate_segment`, `prepare_voice`, `preview_voice`. Writes the heartbeat every 5 s, re-queues jobs orphaned by a crash, and unloads the model when idle. Runs under `nice 10`. | Python 3.12 process started by `start.sh` (`python -m voiceloom.worker`) | `jobs` status, `worker_status` row, segment audio blobs, voice artifacts | SQLite, Events table, Blob folder, Engine Manager |
| Engine Manager | Keeps at most one model loaded (TTS or ASR). Switching unloads the current model first. Unloading calls `del` and `gc.collect()`, then `mx.clear_cache()`. Reports `loading`, `downloading` and `generating` state to the heartbeat. | `voiceloom.engines` registry; adapters implement the `TTSEngine` protocol | in-memory model only | Kokoro, Qwen3-TTS and Whisper adapters, Hugging Face Hub (first use) |
| Kokoro stock engine | Stock voices: about 28 English voices (American and British), 24 kHz, speed control. See ADR-0001. | `mlx-audio==0.6.10`, model `mlx-community/Kokoro-82M-bf16`; G2P `misaki` + spaCy `en_core_web_sm` (pinned wheel) | none | Engine Manager |
| Qwen3-TTS clone engine | Zero-shot cloning from a reference clip plus its transcript, 24 kHz. See ADR-0001. | `mlx-audio==0.6.10`, model `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit` (0.6B Base as a config fallback) | none | Engine Manager |
| Whisper ASR transcriber | Transcribes every cloning sample with segment timestamps (the reference text comes from it, typed transcript or not; T-29). Loaded only for `prepare_voice`. See ADR-0002. | `mlx-audio==0.6.10` STT, model `mlx-community/whisper-large-v3-turbo-asr-fp16` | none | Engine Manager |
| MCP Server (`voiceloom.mcp`) | Exposes the six FR-18 tools over stdio as a thin client of the REST API. Waits on SSE (with a polling fallback) for `wait=true`. Never loads a model. See ADR-0007. | `mcp` 2.x Python SDK (FastMCP), `httpx`; console script `voiceloom-mcp` | none | REST API, SSE Event Stream |
| SQLite (metadata, jobs, events) | The system of record. WAL mode, `busy_timeout`, foreign keys on. | stdlib `sqlite3` (SQLite ≥ 3.35 for `RETURNING`; macOS Python ships 3.49) | all tables below | REST API, Job Runner |
| Audio blob folder | All audio, addressed by server-generated keys. Written to a temp name, then renamed into place. | `LocalBlobStore` under `$VOICELOOM_DATA/blobs` | samples, reference clips, segment takes, previews, exports | REST API, Export Builder, Job Runner |
| `start.sh` | Checks prerequisites, provisions the Python 3.12 venv (using uv if needed), builds the UI if it is stale, starts the API and worker, waits for health, opens the browser and stops both on Ctrl+C. Uses a PID file to detect a second run. | bash | `$VOICELOOM_DATA/run/*.pid` | API, Worker |

Interfaces (NFR-6): `MetadataStore`, `BlobStore`, `JobQueue` and `TTSEngine` (plus a small `Transcriber` protocol
for ASR) are `typing.Protocol` classes. The implementation is picked by config (`VOICELOOM_*_BACKEND`,
`VOICELOOM_ENGINES`). Tests use `FakeEngine`, `FakeTranscriber`, `MemoryBlobStore` and SQLite on a temp file.
Postgres, S3 and a remote worker are later implementations of the same protocols. A remote worker can claim jobs
through a future `HttpJobQueue`.

Process and Python layout (ADR-0003): the API and the MCP server depend only on the core package. The worker
also needs the `engines` extra (mlx-audio, misaki, spaCy). The core package and the test suite support Python
3.11–3.13. The real engines need Python 3.11–3.12 because `misaki` declares `requires_python <3.13`. `start.sh`
therefore runs the whole stack on Python 3.12.

## Data

**Location.** `VOICELOOM_DATA`, default `~/Library/Application Support/Voiceloom`:
- `voiceloom.db`: SQLite in WAL mode
- `blobs/`: all audio
- `mcp-exports/`: copies the MCP server saves when the API's data folder is not on this machine (its
  `VOICELOOM_DATA/blobs/exports/<id>/` file is missing): `mcp-exports/<generation_id>/narration.<fmt>`. The MCP
  tools accept only ULID ids and check that every path they return or write resolves inside `blobs/` or
  `mcp-exports/`.
- `run/`: PID files
- `logs/`

Model weights live in the standard Hugging Face cache (`HF_HOME`, default `~/.cache/huggingface`), outside the
data folder.

**Tables** (spec tables, plus the additions marked ✚):

| Table | Main fields | Written by | Notes |
|---|---|---|---|
| `voices` | id (ULID), name, kind, engine, engine_voice_id, language, status (`preparing`/`ready`/`failed`), sample_blob, artifacts_blob, transcript, ✚ ref_text, ✚ error, created_at, deleted_at | API (create, rename, soft-delete); worker (`prepare_voice` result) | Stock voices are not stored here. The API lists them from a static manifest per engine (`engines/kokoro_voices.json`), so listing them never loads a model. |
| `generations` | id, title, voice_id, text, settings_json, status, created_at, updated_at | API; worker updates the status | `status` is derived from segment counts in the same transaction as each segment change. |
| `segments` | id, generation_id, idx (REAL rank), text, status, error, audio_blob, duration_s, take, ✚ rev, updated_at | API (create, edit, insert, delete); worker (status, audio, duration) | `rev` goes up on each edit or regenerate. A job carries the `rev` it was made for, and the worker writes its result only if `rev` still matches. This means a stale take never overwrites a newer edit. |
| `jobs` | id, kind, payload_json, status (`queued`/`running`/`done`/`failed`/`cancelled`), attempts, priority, ✚ engine, generation_id, segment_id, created_at, started_at, finished_at, error, ✚ worker_id | API (enqueue, cancel); worker (claim, finish) | See ADR-0004. |
| ✚ `events` | seq (INTEGER PRIMARY KEY AUTOINCREMENT), generation_id, type (`segment`/`generation`), payload_json, created_at | API and worker, in the same transaction as the state change they describe | `seq` is the SSE `id:`. See ADR-0005. |
| ✚ `worker_status` | single row: worker_id, pid, last_seen, state (`idle`/`downloading`/`loading`/`generating`), loaded_engine, current_job_id, ✚ rss_mb (worker RSS at the heartbeat) | worker | Read by `/api/health` (alive if seen within 15 s). `downloading` is reported while an engine whose pinned weights are not in the Hugging Face cache loads (optional `is_cached()` on the adapter). |
| `exports` | generation_id, format, blob, built_at, segments_hash | API (Export Builder) | `segments_hash` = sha256 over (segment id, take, idx) in order, pause_ms, sample rate, `EXPORT_FORMAT_VERSION` (bumped whenever an encoder changes; 2 = 192 kbps MP3 at 44.1 kHz) and the generation title and voice name the timings JSON carries. A mismatch rebuilds the export. |

**Indexes.**
- `jobs(status, priority, created_at)`
- `jobs(generation_id, status)`
- `segments(generation_id, idx)`
- `events(generation_id, seq)`
- `events(seq)` (the primary key)
- `generations(created_at DESC)`
- `voices(kind, deleted_at)`

History search (`q`) is a `LIKE` match on title and text. FTS5 is a revisit item once there are more than about
5k generations.

**Blob keys.** Generated server-side, never from user input:
- `voices/<voice_id>/sample.wav` (the normalised full sample, kept so a voice can be re-prepared)
- `voices/<voice_id>/ref.wav` and `ref.json` (the clone reference window and its text)
- `previews/<engine>/<voice_id>.wav`
- `segments/<generation_id>/<segment_id>-<take>.wav`
- `exports/<generation_id>/narration.{wav,mp3,json,srt}`

Segment audio is 16-bit PCM mono at the engine rate (24 kHz for both engines).

**Retention.**
- Generations and voices are kept until the user deletes them.
- A new take replaces the old blob once it succeeds, and the old file is then deleted.
- Rows in `events` are pruned once they are older than `VOICELOOM_EVENTS_RETENTION_H` (default 24 h) and their
  generation is no longer active.
- Finished `jobs` rows are pruned after 7 days.
- Deleting a voice removes its blobs and soft-deletes the row, so history can still show the voice as "deleted".

**Volume and scale.**
- A 20,000-character script is about 250 sentences and about 20–25 min of audio. At 24 kHz × 16-bit that is
  about 70 MB of segment WAVs, plus a similar WAV export and a 30 MB MP3.
- 1,000 generations is tens of GB at worst. `/api/health` reports free disk space, and the UI warns below
  `VOICELOOM_MIN_FREE_GB`.
- Row counts stay small: about 250 segment rows per generation and about 750 events per full generation.
  SQLite handles this volume easily.

## Key flows

### 1. Generate a narration (stock or cloned voice)
1. The UI posts `POST /api/generations {text, voice_id, settings}`. The API splits the text deterministically
   (`voiceloom.text.split`, max chars = engine `max_chars`, default 300).
2. In one transaction, the API inserts the generation, N segments (`idx` = 1..N, status `queued`, `rev` = 1),
   N `generate_segment` jobs (priority 30, `engine` set) and the opening events. It returns 201 with the
   segments.
3. The UI opens `GET /api/generations/{id}/events`. The SSE handler sends a `generation` snapshot event, plus one
   `segment` event per segment with its current status. It then subscribes to the shared poller from that seq
   (or from `Last-Event-ID`).
4. The worker claims the next job (ADR-0004). If the job's engine is not the one loaded, it unloads the current
   engine and loads the new one. The `downloading` state shows "Downloading model… this happens once".
5. In one transaction, the worker marks the segment `generating` and appends an event. It then synthesises
   (Kokoro: voice id + speed; Qwen3-TTS: `ref.wav` + `ref_text` from the voice artifacts), writes
   `<segment>-<take>.wav.tmp` and renames it into place.
6. In one transaction, the worker checks that `rev` still matches and that the generation is not cancelled. If
   so, it sets the segment to `done` with its duration, take and blob, updates the generation counts and status,
   and appends the `segment` and `generation` events. On an exception it marks the segment `failed` with the
   error instead. If the check fails, the worker discards the audio.
7. Within about 200 ms the shared poller in the API reads the new events and pushes them to every SSE
   subscriber of that generation. A keep-alive comment goes out every 15 s.
8. When no job arrives for `VOICELOOM_IDLE_UNLOAD_S`, the worker unloads the model and the heartbeat shows
   `loaded_engine = null`.

### 2. Edit or regenerate one sentence
1. `PATCH /api/generations/{id}/segments/{sid} {text}` (or `POST …/regenerate`) runs one transaction:
   - updates the text (for an edit) and does `rev += 1`;
   - sets the segment to `queued`;
   - deletes any still-queued job for that segment and enqueues exactly one `generate_segment` job at priority
     20, so an edit jumps ahead of the bulk work;
   - deletes the generation's `exports` rows;
   - appends the event.
2. The worker runs flow 1, steps 4–6, for that one job. The old take stays playable until the new one succeeds.
   If the job fails, the segment shows `failed` with Retry, and the previous take's blob is kept.
3. Inserting (`idx` = the midpoint between neighbours) and deleting work the same way, and touch only the
   affected segment.

### 3. Clone a voice
1. `POST /api/voices` (multipart; size is capped while streaming, so anything over `VOICELOOM_MAX_UPLOAD_MB` gets
   413). The API checks `consent=true` (otherwise 422). It probes the file with `ffprobe`, using a container
   allowlist and `-protocol_whitelist file`, and rejects anything else as `not_audio`.
2. The API decodes the sample with ffmpeg to mono float32 at 24 kHz, then:
   - trims leading and trailing silence;
   - checks the length (10–90 s, otherwise `too_short` or `too_long`), silence (`silent`) and clipping
     (`clipped`);
   - loudness-normalises to -20 LUFS with pyloudnorm.

   It stores `sample.wav`, inserts the voice as `preparing`, enqueues `prepare_voice` (priority 10) and returns 202.
3. The worker runs `prepare_voice`:
   - It always loads Whisper (unloading any TTS model first), transcribes with segment timestamps and unloads
     Whisper, even when the user typed a transcript (T-29): the reference text must be the words spoken inside
     the window. A typed transcript is kept only as the voice's `transcript` metadata.
   - It picks the best reference window of about `VOICELOOM_CLONE_REF_S` (default 15 s, at most +1 s) on segment
     boundaries, preferring a high speech ratio and steady loudness; `ref_text` comes from the Whisper segments
     inside the window.
   - It writes `ref.wav` and `ref.json` (`ref_text`, language) and sets the voice to `ready`, or to `failed`
     with a reason.

   A short reference keeps the per-sentence prefill cost low. The full sample is kept so the voice can be
   re-prepared later.
4. The UI polls `GET /api/voices` while any voice is `preparing`. Voices are not tied to a generation, so they
   have no SSE stream.

### 4. Export
1. `GET /api/generations/{id}/export/{fmt}`:
   - If any segment is not `done`, the API returns 409 with the list of segments that are not ready.
   - If an `exports` row with the current `segments_hash` exists, the API streams the file.
2. Otherwise the API takes the per-generation lock in a thread-pool worker. It joins the segment WAVs with
   `pause_ms` silence and a 5 ms fade at each joint, then writes WAV, timings JSON and SRT. Segment start and
   end measure that segment's own audio. It encodes MP3 with
   `ffmpeg -nostdin -protocol_whitelist file -i narration.wav -codec:a libmp3lame -ar 44100 -b:a 192k` (T-36:
   192 kbps needs MPEG-1, so 44.1 kHz; at the engines' 24 kHz MPEG-2 caps at 160 kbps), records the `exports`
   rows and streams the file. A failed encode logs ffmpeg's stderr and returns a plain 500 `export_failed`.
3. The MCP `export_generation` and `generate_speech(wait=true)` call this endpoint, then return the absolute
   paths from `BlobStore.local_path(key)`.

## Quality attributes

| Target (spec) | How the design meets it |
|---|---|
| NFR-1: non-audio endpoints p95 < 200 ms while generating | Models run only in the worker process, which runs at `nice 10`. The API uses short WAL transactions (a reader never blocks behind the worker's writes; `busy_timeout` 5 s). Blocking SQLite and ffmpeg work runs in the thread pool, off the event loop. A CI test asserts that importing `voiceloom.api` imports neither `torch`, `mlx`, `mlx_audio` nor `misaki`. |
| NFR-2: at most one engine loaded; RSS < 600 MB when idle; peak RSS < 8 GB | The Engine Manager holds one model at a time, and Whisper counts as one. Expected peak sizes: Kokoro bf16 about 0.5–1 GB; Qwen3-TTS 1.7B 8-bit about 3–4.5 GB (mlx-audio reports 3.9 GB at 6-bit); Whisper turbo fp16 about 2 GB. Unload calls `del`, `gc.collect()` and `mx.clear_cache()`. If the bench shows idle RSS above 600 MB after unload, there is a fallback: the worker recycles itself (exits, and `start.sh` restarts it). See ADR-0004. |
| NFR-3: stock RTF ≤ 0.5 | Kokoro-82M on MLX runs far faster than real time on M-series chips (expected RTF about 0.05–0.15 on an M4 Air). This leaves wide headroom for thermal throttling. |
| NFR-3: clone RTF ≤ 1.5 | Qwen3-TTS 1.7B 8-bit runs at 12.5 frames/s. mlx-audio reports about 1.67× real time for 1.7B at 6-bit (machine not stated). The M4 Air has about 120 GB/s of memory bandwidth, so RTF is expected around 0.7–1.2. The short reference window bounds the prefill cost. If `scripts/bench.py` measures RTF > 1.5, set `VOICELOOM_QWEN3_MODEL` to the 0.6B Base (about 2× faster). |
| NFR-3: first segment ≤ 30 s from cold | Loading weights from the local HF cache takes about 2–8 s. The first stock segment needs well under 1 s of synthesis. |
| NFR-4: atomic claims, orphan re-queue, WAL, atomic files | Claims use `BEGIN IMMEDIATE`, then `UPDATE … WHERE id = (SELECT … LIMIT 1) RETURNING *`. On start the worker re-queues `running` jobs whose `worker_id` is not alive, with `attempts + 1`, and marks a job `failed` once `attempts` reaches `VOICELOOM_JOB_MAX_ATTEMPTS`. Files are written to a temp name and renamed with `os.replace`. |
| FR-9: live per-segment progress | Events are appended in the same transaction as the state change, so they are never lost or duplicated. Visible latency is the poll interval (200 ms) plus the time to send. |
| FR-20: health | The `worker_status` heartbeat is written every 5 s and on every state change. Health counts the worker as alive if seen within 15 s. Queue depth is a count of `queued` jobs, and free disk comes from `shutil.disk_usage`. |
| Availability | Single user, local. If the worker is down, jobs stay queued and the UI shows a banner. `start.sh` restarts the worker if it exits. |

## Security

- **Trust boundary.** Everything runs on one Mac, as one OS user. The untrusted inputs are:
  - browser pages from other origins (CSRF and DNS rebinding against `127.0.0.1:7860`);
  - uploaded audio files;
  - script text.
- **Binding.** The API binds `127.0.0.1` by default. Setting `VOICELOOM_HOST` to anything else logs a warning
  that there is no authentication.
- **DNS rebinding and CSRF.**
  - A `TrustedHostMiddleware` allowlist (`127.0.0.1`, `localhost`, plus `VOICELOOM_ALLOWED_HOSTS`) rejects
    rebinding requests.
  - State-changing requests (POST, PATCH, DELETE) that carry an `Origin` header must match the server's own
    origin. The MCP server and curl send no `Origin` and are allowed.
  - JSON endpoints require `Content-Type: application/json`, so a cross-site form cannot reach them.
  - CORS stays off.
- **Authentication and authorisation.** None in v1 (single local user, as in the spec). The MCP server
  inherits this: anything that can start a local process can already use the API.
- **Uploads.**
  - Size is capped while streaming (413).
  - The type is checked by content with `ffprobe`, against a container allowlist: wav, mp3, mov/mp4 (m4a),
    flac, ogg, matroska/webm.
  - ffmpeg runs with `-protocol_whitelist file`, which blocks playlist and concat tricks that would fetch other
    files or URLs. It also runs with `-nostdin` and a timeout.
  - The decoded duration is checked before any further work.
- **Paths.** Audio is addressed only by ULID. FastAPI path parameters are validated as ULIDs (otherwise 404 or
  422). Blob keys are built server-side, and `LocalBlobStore` resolves every key under its root and refuses to
  leave it.
- **Secrets.** None. All chosen models are ungated on Hugging Face, so no HF token is needed. If the user sets
  `HF_TOKEN` for some other model, it stays in the environment and is never logged.
- **PII.** Voice samples and scripts are personal data. They stay in `VOICELOOM_DATA` with user-only
  permissions (`0700` on the folder). Logs show at most a 60-character preview of script text and never
  transcripts. No telemetry; `HF_HUB_DISABLE_TELEMETRY=1` is set by `start.sh`. The only network traffic is the
  first-use weight download, and after that `HF_HUB_OFFLINE=1` works.
- **Model supply chain.** Models are loaded by repo id at a pinned revision (`VOICELOOM_*_REVISION`), as
  safetensors only.

## Configuration

Read by `pydantic-settings` (`voiceloom.config.Settings`). Every value can be set by an env var or an optional
`$VOICELOOM_DATA/voiceloom.env`. `start.sh` passes them through.

| Variable | Default | Used by |
|---|---|---|
| `VOICELOOM_HOST` | `127.0.0.1` | API |
| `VOICELOOM_PORT` | `7860` | API, start.sh |
| `VOICELOOM_ALLOWED_HOSTS` | (empty) | API host allowlist additions |
| `VOICELOOM_URL` | `http://127.0.0.1:7860` | MCP server |
| `VOICELOOM_DATA` | `~/Library/Application Support/Voiceloom` | all |
| `VOICELOOM_METADATA_BACKEND` | `sqlite` | API, worker |
| `VOICELOOM_BLOB_BACKEND` | `local` | API, worker |
| `VOICELOOM_QUEUE_BACKEND` | `sqlite` | API, worker |
| `VOICELOOM_ENGINES` | `kokoro,qwen3tts` (tests: `fake`) | worker; API (stock voice manifest only) |
| `VOICELOOM_STOCK_ENGINE` / `VOICELOOM_CLONE_ENGINE` | `kokoro` / `qwen3tts` | API, worker |
| `VOICELOOM_KOKORO_MODEL` / `_REVISION` | `mlx-community/Kokoro-82M-bf16` / pinned sha | worker |
| `VOICELOOM_KOKORO_LANGS` | `a,b` (American and British English) | API, worker |
| `VOICELOOM_QWEN3_MODEL` / `_REVISION` | `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit` / pinned sha | worker |
| `VOICELOOM_ASR_MODEL` / `_REVISION` | `mlx-community/whisper-large-v3-turbo-asr-fp16` / pinned sha | worker |
| `VOICELOOM_CLONE_REF_S` | `15` | worker |
| `VOICELOOM_IDLE_UNLOAD_S` | `300` | worker |
| `VOICELOOM_WORKER_POLL_MS` | `250` | worker |
| `VOICELOOM_HEARTBEAT_S` / `VOICELOOM_WORKER_ALIVE_S` | `5` / `15` | worker / API |
| `VOICELOOM_WORKER_NICE` | `10` | worker |
| `VOICELOOM_JOB_MAX_ATTEMPTS` | `2` | worker |
| `VOICELOOM_SSE_POLL_MS` / `VOICELOOM_SSE_KEEPALIVE_S` | `200` / `15` | API |
| `VOICELOOM_EVENTS_RETENTION_H` | `24` | worker (pruning) |
| `VOICELOOM_MAX_SCRIPT_CHARS` / `VOICELOOM_SEGMENT_MAX_CHARS` | `20000` / `300` (capped at the engine `max_chars`) | API |
| `VOICELOOM_MAX_UPLOAD_MB` / `VOICELOOM_SAMPLE_MIN_S` / `_MAX_S` | `20` / `10` / `90` | API |
| `VOICELOOM_TARGET_LUFS` | `-20` | API |
| `VOICELOOM_MP3_BITRATE` | `192k` | Export Builder |
| `VOICELOOM_FFMPEG` / `VOICELOOM_FFPROBE` | `ffmpeg` / `ffprobe` on PATH | API |
| `VOICELOOM_MIN_FREE_GB` | `2` | API health |
| `VOICELOOM_LOG_LEVEL` | `INFO` | all |
| `VOICELOOM_DEV_ORIGINS` | off (the devserver turns it on) | API: also trust the Vite dev server origins (`localhost:5173`) on state-changing requests |
| `VOICELOOM_PYTHON` | `3.12` | start.sh |
| `HF_HOME`, `HF_HUB_OFFLINE`, `HF_HUB_DISABLE_TELEMETRY` | HF defaults, unset, `1` | worker |

## Decisions

- [ADR-0001: TTS models: Kokoro-82M for stock voices, Qwen3-TTS-1.7B-Base for cloning](adr/0001-tts-models.md)
- [ADR-0002: Local ASR for clone samples: Whisper large-v3-turbo via mlx-audio](adr/0002-sample-transcription-asr.md)
- [ADR-0003: Model runtime: mlx-audio on MLX (no PyTorch); engine runtime on Python 3.12](adr/0003-model-runtime-mlx-audio.md)
- [ADR-0004: SQLite job queue and a single-job worker with idle unload](adr/0004-sqlite-job-queue-and-worker.md)
- [ADR-0005: Worker-to-SSE progress through an events table that the API tails](adr/0005-progress-events-table-sse.md)
- [ADR-0006: Exports are built in the API process, not as worker jobs](adr/0006-exports-in-api.md)
- [ADR-0007: MCP server: official Python SDK over stdio, as a REST client](adr/0007-mcp-server.md)

## Open questions

- [x] **Python version of the project venv.** — decided: (a) one uv-managed Python 3.12 venv — by Kunal Mugalkhod (architecture approved on the board, accepting the recommendations, 2026-12-09) The real engines need Python ≤ 3.12 (`misaki` declares
  `<3.13`). The `sdlc.yaml` setup command uses `python3 -m venv`, which is 3.13 on this Mac.
  - (a) **Recommended:** change the setup command to `uv venv -p 3.12 .venv && uv pip install -p .venv -e ".[dev,engines]"`,
    so one venv on 3.12 is used everywhere.
  - (b) Keep 3.13 for verify and tests (the `engines` extra has a `python_version < "3.13"` marker and is
    skipped), and let `start.sh` build its own 3.12 venv. This means two venvs.
  - (c) Install misaki with `--ignore-requires-python` on 3.13. This is fragile and not recommended.
- [x] **Exports in the API instead of a worker `export` job.** — decided: (a) exports built in the API; no worker `export` handler — by Kunal Mugalkhod (architecture approved on the board, accepting the recommendations, 2026-12-09) The spec's worker handler list includes
  `export`. ADR-0006 moves it to the API, because it involves no model and should not wait behind a running
  segment.
  - (a) **Recommended:** accept this, and the plan drops the worker `export` handler.
  - (b) Keep exports as a high-priority worker job, with the API waiting on it.
- [x] **Stock voice languages in v1.** — decided: (a) English only (Kokoro US and UK voices) — by Kunal Mugalkhod (architecture approved on the board, accepting the recommendations, 2026-12-09)
  - (a) **Recommended:** English only (Kokoro `a` and `b`, about 28 voices).
  - (b) Also expose Kokoro's es, fr, it, pt and hi voices, which use espeak-based G2P (lower quality), labelled
    by language.
  - (c) Also add ja and zh, which need the heavy `misaki[ja,zh]` extras.
- [x] **Clone model size.** — decided: (a) 1.7B Base 8-bit, falling back to 0.6B only if the bench misses RTF 1.5 — by Kunal Mugalkhod (architecture approved on the board, accepting the recommendations, 2026-12-09) The default is 1.7B Base 8-bit (best similarity).
  - (a) **Recommended:** keep the default, and switch to 0.6B only if the bench misses RTF 1.5.
  - (b) Default to 0.6B for speed and lower heat on the fanless Air, with 1.7B as an opt-in.

## Out of scope

- Authentication, multiple users, remote access. Binding to anything other than localhost only prints a warning.
- Parallel jobs, a remote GPU worker and Postgres or S3 implementations. The interfaces exist; the
  implementations do not.
- CUDA engine adapters. The Dockerfile and `docs/gpu-hosting.md` describe how one would be added (for example
  the PyTorch `kokoro` and `qwen-tts` packages). They are not built or tested in v1.
- Word-level timings, per-segment pauses, SSML, take history (A/B), an explicit split action, in-browser
  recording.
- Speech-to-speech, dubbing, music and sound effects, even though mlx-audio supports some of them.
- Automatic model updates. Model revisions are pinned and changed by hand.
