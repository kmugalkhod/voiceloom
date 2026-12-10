# Voiceloom — architecture

Status: approved  
Approved by: YOLO (Kunal Mugalkhod on the board)  
Approved for: 2026-12-10-clone-quality-pacing  
Approved on: 2026-12-10
Change: sdlc/changes/2026-12-10-clone-quality-pacing
Updated: 2026-12-10
Previous approval: Kunal Mugalkhod, 2026-12-09, for 2026-12-09-voice-studio-v1

## Context

Voiceloom is a free, private, ElevenLabs-style voice studio that runs natively on the owner's Apple Silicon
MacBook Air (M4, 16 GB, fanless). A single local user pastes a script, picks a stock or cloned voice, and gets
a narration that follows the script's pacing: sentences of a paragraph are spoken together in parts of up to
300 characters, with real pauses at "...", questions and paragraph breaks. Any part can be edited and regenerated
on its own, and the result exports as WAV, MP3, timings JSON and SRT (one cue per sentence). The same features are available to the browser UI, to the
local REST API and to Claude through an MCP server. Models run only in a separate worker process. That process
works one job at a time and releases memory when idle, so the Mac stays responsive.

### What changed in this revision (2026-12-10-clone-quality-pacing)

Brownfield delta on the approved v1 design. No new process, data store, queue or external service.
- **Reference selection.** New pure module `voiceloom/voice/reference.py` picks the clone reference on sentence
  boundaries in silence gaps, from Whisper **word** timestamps. The worker writes `ref.json` v2 and a new
  `transcript.json` blob. `prepare_voice` takes an optional `start_sentence` and no longer loads the TTS model.
- **New REST surface.** `POST /api/voices/{id}/prepare`, `GET`/`POST /api/voices/{id}/reference`,
  `GET /api/voices/{id}/reference/audio`. The voice shape adds `ref_text` and `reference_outdated`; the segment
  shape adds `brk` and `pause_after_ms`.
- **Schema.** Additive columns `voices.seed`, `segments.brk`, `segments.pause_after_ms`, added at startup by an
  idempotent `ADD COLUMN` migration in `store/schema.py`.
- **Cloning defaults.** Qwen3-TTS 1.7B Base **bf16** pinned by revision, sampling 0.6 / 0.9 / 50 / 1.05, a seed per
  voice, `lang_code` from the voice language (ADR-0008, which supersedes part of ADR-0001).
- **Script pacing.** A segment is now a group of sentences (≤ 300 chars) with a stored boundary kind and pause.
  Exports join with per-segment pauses and estimate per-sentence SRT cues (ADR-0009). `EXPORT_FORMAT_VERSION` = 3.
- **Config.** 14 new or changed settings (Configuration table, marked ✚).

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
    blobs[(Audio and voice files)]
  end

  subgraph workerproc [Worker process]
    worker[Job Runner, TTS and ASR]
  end

  user -- "use the studio" --> api
  claude -- "same API calls" --> api
  api == "queue jobs" ==> db
  db == "claim one job" ==> worker
  worker == "save audio" ==> blobs
  worker -- "progress events" --> db
  api -. "live progress SSE" .-> user
  api -- "read audio, reference, export" --> blobs
```

The picture shows only the big pieces. The Components table below breaks them down: the API process also holds
the SSE stream and the Export Builder; the worker holds the Engine Manager with Kokoro, Qwen3-TTS and Whisper
(one model loaded at a time, downloaded from Hugging Face on first use) and the Reference Picker; the MCP server
is a separate small process that calls the REST API. "Audio and voice files" includes each cloned voice's
`ref.wav`, `ref.json` and `transcript.json`.

## Components

| Component | Responsibility | Technology | Owns data | Talks to |
|---|---|---|---|---|
| Static React UI | Studio, Voices and History screens. Uses only `/api`. | React + Vite + TypeScript, built to `frontend/dist`, served by FastAPI `StaticFiles` | none (browser state only) | REST API, SSE Event Stream |
| REST API (`voiceloom.api`) | Validates requests and splits scripts into script-paced segments (`voiceloom.text.split.split_script`), fixing each segment's `brk` and `pause_after_ms` at creation and on edit/insert (`services/generations.py`, `services/segments.py`). Validates and normalises uploads (`voiceloom.audio`). Writes metadata, enqueues jobs and appends API-side events. ✚ Voice reference endpoints: re-prepare, re-pick, read the reference (from `ref.json` + `transcript.json`, never exposing paths) and stream `ref.wav`. Health. **Never imports a model library.** | FastAPI 0.166, uvicorn 0.56, pydantic-settings, python-multipart, python-ulid, numpy, soundfile, pyloudnorm, ffmpeg/ffprobe subprocess | `voices`, `generations`, `segments`, `exports` rows; uploaded samples in the blob folder | SQLite (via `MetadataStore`, `JobQueue`), Blob folder (via `BlobStore`), Export Builder |
| SSE Event Stream | `GET /api/generations/{id}/events`. Sends a snapshot of the current state, then live events from the events table. Honours `Last-Event-ID`. One shared poller fans events out to all subscribers. | sse-starlette 3.7 on the API's asyncio loop; a poll query in a thread | none (reads `events`) | Events table, browser, MCP server |
| Export Builder (`voiceloom.audio.export`) | Joins segment WAVs with ✚ each joint's own pause (`pause_after_ms` of the segment before it; legacy segments use the generation's `pause_ms`) and joint fades into one WAV. ✚ Estimates sentence times inside each segment (character-proportional, snapped to the quietest 20 ms frame within ±300 ms). Encodes MP3 with ffmpeg and writes timings JSON (per segment, with `sentences`) and SRT (one cue per sentence). Caches the result by `segments_hash`. Runs in the API's thread pool, with one lock per generation. See ADR-0006, ADR-0009. | numpy, soundfile, ffmpeg subprocess (`libmp3lame`, 192 kbps CBR) | export files in the blob folder; `exports` rows | Blob folder, SQLite |
| Job Runner (`voiceloom.worker`) | Claims jobs one at a time (atomic). Handlers: `generate_segment` (✚ passes `seed + take − 1`), `prepare_voice` (✚ payload `{voice_id, start_sentence?}`; writes `ref.wav`, `ref.json` v2, `transcript.json`; assigns a missing seed), `preview_voice` (✚ passes the voice seed). Writes the heartbeat every 5 s, re-queues jobs orphaned by a crash, and unloads the model when idle. Runs under `nice 10`. | Python 3.12 process started by `start.sh` (`python -m voiceloom.worker`) | `jobs` status, `worker_status` row, segment audio blobs, voice artifacts | SQLite, Events table, Blob folder, Engine Manager |
| Engine Manager | Keeps at most one model loaded (TTS or ASR). Switching unloads the current model first. Unloading calls `del` and `gc.collect()`, then `mx.clear_cache()`. Reports `loading`, `downloading` and `generating` state to the heartbeat. | `voiceloom.engines` registry; adapters implement the `TTSEngine` protocol | in-memory model only | Kokoro, Qwen3-TTS and Whisper adapters, Hugging Face Hub (first use) |
| ✚ Reference Picker (`voiceloom.voice.reference`) | Pure functions, no I/O and no model: build sentences from Whisper words, list whole-sentence candidate windows with silence-gap boundaries, score them (target length, speech ratio, loudness steadiness), and pick from a given start sentence. Falls back to the old segment-based `pick_reference_window` when there are no words. See ADR-0008. | Python, numpy | none | Called by `prepare_voice` |
| Kokoro stock engine | Stock voices: about 28 English voices (American and British), 24 kHz, speed control. See ADR-0001. | `mlx-audio==0.6.10`, model `mlx-community/Kokoro-82M-bf16`; G2P `misaki` + spaCy `en_core_web_sm` (pinned wheel) | none | Engine Manager |
| Qwen3-TTS clone engine | Zero-shot cloning from a reference clip plus its transcript, 24 kHz. ✚ Passes the sampling settings to every `generate`, seeds `mx.random` before each call, and maps the voice language to `lang_code`. Its reference check is static (soundfile only), so preparing a voice never loads it. See ADR-0001, ADR-0008. | `mlx-audio==0.6.10`, ✚ model `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` at a pinned revision (8-bit is one env var away) | none | Engine Manager |
| Whisper ASR transcriber | Transcribes every cloning sample with segment timestamps and ✚ word timestamps (`words=True` → `TranscriptSegment.words`; the reference text comes from it, typed transcript or not; T-29). Loaded only for a `prepare_voice` that has no usable `transcript.json` (first prepare and re-prepare; never for a re-pick). See ADR-0002. | `mlx-audio==0.6.10` STT, model `mlx-community/whisper-large-v3-turbo-asr-fp16` | none | Engine Manager |
| MCP Server (`voiceloom.mcp`) | Exposes the six FR-18 tools over stdio as a thin client of the REST API. Waits on SSE (with a polling fallback) for `wait=true`. Never loads a model. See ADR-0007. | `mcp` 2.x Python SDK (FastMCP), `httpx`; console script `voiceloom-mcp` | none | REST API, SSE Event Stream |
| SQLite (metadata, jobs, events) | The system of record. WAL mode, `busy_timeout`, foreign keys on. | stdlib `sqlite3` (SQLite ≥ 3.35 for `RETURNING`; macOS Python ships 3.49) | all tables below | REST API, Job Runner |
| Audio blob folder | All audio and voice artifacts, addressed by server-generated keys. Written to a temp name, then renamed into place. | `LocalBlobStore` under `$VOICELOOM_DATA/blobs` | samples, reference clips and their `ref.json` / ✚ `transcript.json`, segment takes, previews, exports | REST API, Export Builder, Job Runner |
| `start.sh` | Checks prerequisites, provisions the Python 3.12 venv (using uv if needed), builds the UI if it is stale, starts the API and worker, waits for health, opens the browser and stops both on Ctrl+C. Uses a PID file to detect a second run. | bash | `$VOICELOOM_DATA/run/*.pid` | API, Worker |

Interfaces (NFR-6): `MetadataStore`, `BlobStore`, `JobQueue` and `TTSEngine` (plus a small `Transcriber` protocol
for ASR) are `typing.Protocol` classes. ✚ `TTSEngine.synthesize` gains an optional keyword-only `seed: int | None`
(Kokoro and the fake engine accept it; only the fake records it), and `TranscriptSegment` an optional `words` list
of `TranscriptWord(start_s, end_s, text)`. Both are backwards compatible. The implementation is picked by config (`VOICELOOM_*_BACKEND`,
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
| `voices` | id (ULID), name, kind, engine, engine_voice_id, language, status (`preparing`/`ready`/`failed`), sample_blob, artifacts_blob, transcript, ref_text, error, ✚ seed (INTEGER NULL, 0 ≤ seed < 2³¹), created_at, deleted_at | API (create with a random seed from `secrets.randbelow(2**31)`, rename, soft-delete, set `preparing` on re-prepare/re-pick); worker (`prepare_voice` result; sets the seed only `WHERE seed IS NULL`) | Stock voices are not stored here. The API lists them from a static manifest per engine (`engines/kokoro_voices.json`), so listing them never loads a model. |
| `generations` | id, title, voice_id, text, settings_json, status, created_at, updated_at | API; worker updates the status | `status` is derived from segment counts in the same transaction as each segment change. |
| `segments` | id, generation_id, idx (REAL rank), text, status, error, audio_blob, duration_s, take, rev, ✚ brk (TEXT NULL: `sentence`/`question`/`ellipsis`/`clause`/`line`/`paragraph`/`end`), ✚ pause_after_ms (INTEGER NULL), updated_at | API (create, edit, insert, delete; `brk` and `pause_after_ms` are written only by the API); worker (status, audio, duration) | `rev` goes up on each edit or regenerate. A job carries the `rev` it was made for, and the worker writes its result only if `rev` still matches. This means a stale take never overwrites a newer edit. ✚ NULL `brk` marks a legacy (pre-pacing) segment: the uniform `pause_ms` applies. The CHECK on `brk` exists only in fresh databases. |
| `jobs` | id, kind, payload_json, status (`queued`/`running`/`done`/`failed`/`cancelled`), attempts, priority, ✚ engine, generation_id, segment_id, created_at, started_at, finished_at, error, ✚ worker_id | API (enqueue, cancel); worker (claim, finish) | See ADR-0004. |
| ✚ `events` | seq (INTEGER PRIMARY KEY AUTOINCREMENT), generation_id, type (`segment`/`generation`), payload_json, created_at | API and worker, in the same transaction as the state change they describe | `seq` is the SSE `id:`. See ADR-0005. |
| ✚ `worker_status` | single row: worker_id, pid, last_seen, state (`idle`/`downloading`/`loading`/`generating`), loaded_engine, current_job_id, ✚ rss_mb (worker RSS at the heartbeat) | worker | Read by `/api/health` (alive if seen within 15 s). `downloading` is reported while an engine whose pinned weights are not in the Hugging Face cache loads (optional `is_cached()` on the adapter). |
| `exports` | generation_id, format, blob, built_at, segments_hash | API (Export Builder) | `segments_hash` = sha256 over (segment id, take, idx, ✚ pause_after_ms) in order, pause_ms, sample rate, `EXPORT_FORMAT_VERSION` (bumped whenever an encoder changes; 2 = 192 kbps MP3 at 44.1 kHz; ✚ 3 = per-segment pauses and per-sentence SRT) and the generation title and voice name the timings JSON carries. A mismatch rebuilds the export. |

**Migration (✚).** `store/schema.apply_schema` runs the `CREATE … IF NOT EXISTS` script as today, then, inside
`BEGIN IMMEDIATE`, reads `PRAGMA table_info` for `voices` and `segments` and runs `ALTER TABLE … ADD COLUMN` for
each missing column (`voices.seed INTEGER`, `segments.brk TEXT`, `segments.pause_after_ms INTEGER`). The write lock
serialises the API and the worker when both start at once, and a "duplicate column name" error is treated as
done. No backfill: existing rows keep NULL. `PRAGMA user_version` is set to 2 for the record, but the column check
(not the version) decides what runs, so a half-migrated file still converges. The bigger CREATE script gives fresh
databases the same columns plus the `brk` CHECK.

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
- `voices/<voice_id>/ref.wav` and `ref.json` (the clone reference window and its text). ✚ `ref.json` v2:
  `{ref_text, language, start_s, end_s, method: "sentences"|"segments", start_sentence, end_sentence, seed,
  version: 2}`. A v1 file has no `method`; the API reports such a voice as `reference_outdated`.
- ✚ `voices/<voice_id>/transcript.json`: `{language, sentences: [{index, start_s, end_s, text}]}` (sentence ends
  in the sample's time base). Lets a re-pick skip Whisper. Deleted with the voice.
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
- A 20,000-character script is about 250 sentences and about 20–25 min of audio. ✚ With script pacing that is
  about 70–100 segments (groups of ≤ 300 characters), so fewer jobs, rows and events per generation. At 24 kHz × 16-bit that is
  about 70 MB of segment WAVs, plus a similar WAV export and a 30 MB MP3.
- 1,000 generations is tens of GB at worst. `/api/health` reports free disk space, and the UI warns below
  `VOICELOOM_MIN_FREE_GB`.
- Row counts stay small: at most about 250 segment rows per generation (legacy) and about 750 events per full
  generation.
  SQLite handles this volume easily.

## Key flows

### 1. Generate a narration (stock or cloned voice)
1. The UI posts `POST /api/generations {text, voice_id, settings}`. ✚ The API splits the text deterministically
   with `split_script(text, max_chars)` (max chars = engine `max_chars`, default 300) into pieces `(text, brk)`:
   consecutive sentences of one line are packed up to 300 characters; an ellipsis followed by whitespace, a line
   break and a blank line (paragraph) always end a piece; a sentence over the limit is cut at clauses.
2. ✚ The API resolves each piece's pause from its `brk` and the pause settings (FR-15): `sentence`/`line` →
   `VOICELOOM_PAUSE_SENTENCE_MS`, `question` → `_QUESTION_MS`, `ellipsis` → `_ELLIPSIS_MS`, `paragraph` →
   `_PARAGRAPH_MS`, `clause` → `_CLAUSE_MS`, `end` → 0. A `settings.pause_ms` given by the client replaces the
   sentence/line pause and makes the question pause `pause_ms + 100`. It stores `settings.pacing = "script"`.
3. In one transaction, the API inserts the generation, N segments (`idx` = 1..N, status `queued`, `rev` = 1,
   ✚ `brk`, `pause_after_ms`), N `generate_segment` jobs (priority 30, `engine` set) and the opening events. It
   returns 201 with the segments.
4. The UI opens `GET /api/generations/{id}/events`. The SSE handler sends a `generation` snapshot event, plus one
   `segment` event per segment with its current status (✚ the segment shape now carries `brk` and
   `pause_after_ms`). It then subscribes to the shared poller from that seq (or from `Last-Event-ID`).
5. The worker claims the next job (ADR-0004). If the job's engine is not the one loaded, it unloads the current
   engine and loads the new one. The `downloading` state shows "Downloading model… this happens once".
6. In one transaction, the worker marks the segment `generating` and appends an event. It then synthesises the
   whole group's text as written, "..." included (Kokoro: voice id + speed; Qwen3-TTS: `ref.wav` + `ref_text`
   from the voice artifacts, ✚ `lang_code` from the voice language, the sampling settings, and
   `seed = voices.seed + take − 1`, so take 1 is reproducible and Regenerate gives a different take), writes
   `<segment>-<take>.wav.tmp` and renames it into place. A voice with no seed (prepared before this change and
   not yet re-prepared) synthesises unseeded, as today.
7. In one transaction, the worker checks that `rev` still matches and that the generation is not cancelled. If
   so, it sets the segment to `done` with its duration, take and blob, updates the generation counts and status,
   and appends the `segment` and `generation` events. On an exception it marks the segment `failed` with the
   error instead. If the check fails, the worker discards the audio.
8. Within about 200 ms the shared poller in the API reads the new events and pushes them to every SSE
   subscriber of that generation. A keep-alive comment goes out every 15 s.
9. The Studio's NarrationPlayer waits each segment's own `pause_after_ms` (legacy: `pause_ms`) before the next.
10. When no job arrives for `VOICELOOM_IDLE_UNLOAD_S`, the worker unloads the model and the heartbeat shows
   `loaded_engine = null`.

Generations created before this change have NULL `brk` on every segment and keep one segment per sentence and the
uniform `pause_ms` (default 300) everywhere. They are never re-split.

### 2. Edit or regenerate one part
1. `PATCH /api/generations/{id}/segments/{sid} {text}` (or `POST …/regenerate`) runs one transaction:
   - updates the text (for an edit; non-empty, at most 300 characters, not re-split) and does `rev += 1`;
   - ✚ for an edit of a script-paced segment whose `brk` is `sentence` or `question`, recomputes `brk` from the
     new text's last character and its `pause_after_ms` from the generation's settings; other kinds keep both;
   - for a regenerate, bumps the take, so the worker seeds with `seed + take − 1`;
   - sets the segment to `queued`;
   - deletes any still-queued job for that segment and enqueues exactly one `generate_segment` job at priority
     20, so an edit jumps ahead of the bulk work;
   - deletes the generation's `exports` rows;
   - appends the event.
2. The worker runs flow 1, steps 5–7, for that one job. The old take stays playable until the new one succeeds.
   If the job fails, the segment shows `failed` with Retry, and the previous take's blob is kept.
3. Inserting (`idx` = the midpoint between neighbours; ✚ `brk` `question` or `sentence` from the text's ending,
   with its pause) and deleting work the same way, and touch only the affected segment. The previous row's pause
   is never changed by an insert or a delete.

### 3. Clone, re-prepare or re-pick a voice
1. `POST /api/voices` (multipart; size is capped while streaming, so anything over `VOICELOOM_MAX_UPLOAD_MB` gets
   413). The API checks `consent=true` (otherwise 422). It probes the file with `ffprobe`, using a container
   allowlist and `-protocol_whitelist file`, and rejects anything else as `not_audio`.
2. The API decodes the sample with ffmpeg to mono float32 at 24 kHz, then:
   - trims leading and trailing silence;
   - checks the length (10–90 s, otherwise `too_short` or `too_long`), silence (`silent`) and clipping
     (`clipped`);
   - loudness-normalises to -20 LUFS with pyloudnorm.

   It stores `sample.wav`, inserts the voice as `preparing` ✚ with a random `seed`, enqueues `prepare_voice`
   `{voice_id}` (priority 10) and returns 202.
3. ✚ **Re-prepare:** `POST /api/voices/{id}/prepare` (cloned voice, `ready` or `failed`, sample present; no sample
   → 409 `no_sample`; `preparing` → 409 `voice_busy`) sets the voice to `preparing` and enqueues
   `prepare_voice {voice_id}` at priority 10 in one transaction, and returns 202 with the voice. It deletes the
   stale `transcript.json` first so the job transcribes again.
   **Re-pick:** `POST /api/voices/{id}/reference {start_sentence}` does the same with
   `prepare_voice {voice_id, start_sentence}`, after checking the index against `transcript.json` (out of range
   → 422).
4. The worker runs `prepare_voice`:
   - ✚ If the payload has `start_sentence` and `transcript.json` exists, it loads no model at all. Otherwise it
     loads Whisper (unloading any TTS model first), transcribes with segment **and word** timestamps, unloads
     Whisper and writes `transcript.json` (the sentence list from `reference.sentences_from_words`). A typed
     transcript is kept only as the voice's `transcript` metadata (T-29).
   - ✚ The Reference Picker chooses the window: whole consecutive sentences, start at
     `first.start − min(0.15 s, gap/2)`, end at `last.end + min(0.20 s, gap/2)`, each boundary in a gap of at least
     120 ms (or the sample's edge); 12–20 s preferred (target 15 s), else the best 3–30 s run; from a given start
     sentence it extends towards 15 s without passing 20 s (one sentence up to 30 s is taken whole). With no words
     or no 3–30 s run it falls back to the segment picker (`method: "segments"`). `ref_text` is exactly the words
     inside the window.
   - It writes `ref.wav` and `ref.json` v2 (atomic temp + rename), sets the seed if it is NULL, checks the clip
     with the adapter's static reference check (no model load), and sets the voice to `ready`, or to `failed`
     with a reason. The voice id, name and old generations are untouched.
5. The UI polls `GET /api/voices` while any voice is `preparing`. Voices are not tied to a generation, so they
   have no SSE stream. ✚ The Reference panel reads `GET /api/voices/{id}/reference` (ref text, range, method,
   sentence list; 409 while not ready, 404 for stock/deleted/unknown) and plays
   `GET /api/voices/{id}/reference/audio` (`ref.wav`, `Cache-Control: no-store` because a re-pick replaces it).

### 4. Export
1. `GET /api/generations/{id}/export/{fmt}`:
   - If any segment is not `done`, the API returns 409 with the list of segments that are not ready.
   - If an `exports` row with the current `segments_hash` exists, the API streams the file.
2. Otherwise the API takes the per-generation lock in a thread-pool worker. ✚ It joins the segment WAVs with one
   pause per joint (the `pause_after_ms` of the segment before it, or the generation's `pause_ms` for a legacy
   segment) and a 5 ms fade at each joint. It then estimates sentence times inside each segment: the segment's
   audio span is split in proportion to each sentence's characters, and each inner cut moves to the quietest
   20 ms frame within ±300 ms, kept inside the span and in order. It writes WAV, timings JSON (one entry per
   segment with `index`, `text`, `start`, `end`, `pause_after_ms`, `sentences: [{text, start, end}]`) and SRT
   (one cue per sentence). Segment start and end measure that segment's own audio. It encodes MP3 with
   `ffmpeg -nostdin -protocol_whitelist file -i narration.wav -codec:a libmp3lame -ar 44100 -b:a 192k` (T-36:
   192 kbps needs MPEG-1, so 44.1 kHz; at the engines' 24 kHz MPEG-2 caps at 160 kbps), records the `exports`
   rows and streams the file. A failed encode logs ffmpeg's stderr and returns a plain 500 `export_failed`.
3. The MCP `export_generation` and `generate_speech(wait=true)` call this endpoint, then return the absolute
   paths from `BlobStore.local_path(key)`. The MCP tools need no change; the new segment fields pass through.

## Quality attributes

| Target (spec) | How the design meets it |
|---|---|
| NFR-1: non-audio endpoints p95 < 200 ms while generating | Models run only in the worker process, which runs at `nice 10`. The API uses short WAL transactions (a reader never blocks behind the worker's writes; `busy_timeout` 5 s). Blocking SQLite and ffmpeg work runs in the thread pool, off the event loop. A CI test asserts that importing `voiceloom.api` imports neither `torch`, `mlx`, `mlx_audio` nor `misaki`. |
| NFR-2: at most one engine loaded; RSS < 600 MB when idle; peak RSS < 8 GB | The Engine Manager holds one model at a time, and Whisper counts as one. Expected peak sizes: Kokoro bf16 about 0.5–1 GB; ✚ Qwen3-TTS 1.7B **bf16** about 4.5–5 GB (8-bit about 3–4.5 GB; spec NFR-2 of this change, confirmed with `scripts/bench.py`); Whisper turbo fp16 about 2 GB. Unload calls `del`, `gc.collect()` and `mx.clear_cache()`. If the bench shows idle RSS above 600 MB after unload, there is a fallback: the worker recycles itself (exits, and `start.sh` restarts it). See ADR-0004. |
| NFR-3: stock RTF ≤ 0.5 | Kokoro-82M on MLX runs far faster than real time on M-series chips (expected RTF about 0.05–0.15 on an M4 Air). This leaves wide headroom for thermal throttling. |
| NFR-3: clone RTF ≤ 1.5 | Qwen3-TTS 1.7B runs at 12.5 frames/s. ✚ bf16 reads about twice the weight bytes of 8-bit per step on a bandwidth-bound M4 Air (about 120 GB/s), so RTF is expected to rise from about 0.7–1.2 towards the limit. Grouped segments (≤ 300 chars) amortise the reference prefill over more audio, which partly offsets that. The short (≤ 20 s) reference window bounds the prefill cost. If `scripts/bench.py` measures RTF > 1.5, set `VOICELOOM_QWEN3_MODEL` to the 8-bit repo (pinned revision resolved automatically, ADR-0008), then the 0.6B Base. |
| NFR-3: first segment ≤ 30 s from cold | Loading weights from the local HF cache takes about 2–8 s. The first stock segment needs well under 1 s of synthesis. |
| NFR-4: atomic claims, orphan re-queue, WAL, atomic files | Claims use `BEGIN IMMEDIATE`, then `UPDATE … WHERE id = (SELECT … LIMIT 1) RETURNING *`. On start the worker re-queues `running` jobs whose `worker_id` is not alive, with `attempts + 1`, and marks a job `failed` once `attempts` reaches `VOICELOOM_JOB_MAX_ATTEMPTS`. Files are written to a temp name and renamed with `os.replace`. |
| FR-9: live per-segment progress | Events are appended in the same transaction as the state change, so they are never lost or duplicated. Visible latency is the poll interval (200 ms) plus the time to send. |
| FR-20: health | The `worker_status` heartbeat is written every 5 s and on every state change. Health counts the worker as alive if seen within 15 s. Queue depth is a count of `queued` jobs, and free disk comes from `shutil.disk_usage`. |
| ✚ Clone quality (intent success measure): 0/63 stray leading "A", ≤ about 7/63 sentences with Whisper differences | The reference window ends on a sentence end in a silence gap and `ref_text` is exactly its words (removes the "A" carry-over, variant B: 0 stray). bf16, temperature 0.6, top_p 0.9 and a per-voice seed (variant C: 7/63). Measured by hand with `scripts/bench.py --compare` and `pytest -m engine` (AC-17). See ADR-0008. |
| ✚ Pacing (variant D): "..." ≈ 0.8 s, paragraph ≈ 0.9 s | The boundary kind and pause are stored per segment at creation, so the Studio player and the export use exactly the same pauses. See ADR-0009. |
| ✚ NFR-5: re-prepare of a 90 s sample ≤ 30 s; re-pick ≤ 3 s | Re-prepare = one Whisper turbo load (about 2–5 s from cache) + transcription of ≤ 90 s with word timestamps + a pure-Python window search (O(n²) over at most about 40 sentences). `prepare_voice` no longer loads Qwen3-TTS: the reference check is static. Re-pick loads no model; it cuts `ref.wav` from `sample.wav` using `transcript.json`. Both are priority 10, so they run next after the segment job in progress (a ≤ 300-char group, which can take up to about 30 s on a cloned voice); the targets measure the job itself. |
| ✚ NFR-3 (this change): existing data keeps working | Additive `ADD COLUMN` only, under a write lock, idempotent, no backfill; NULL `brk` selects legacy behaviour in the API, player and export; a v1 `ref.json` still drives synthesis. Covered by AC-12 and AC-16. |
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
  safetensors only. ✚ For Qwen3-TTS an empty revision resolves, in `config.py`, to the pinned sha of a known repo
  (bf16 `a6eb4f6…`, 8-bit `e7dd058…`). An unknown repo with no revision loads `main` and logs a warning.
- ✚ **New voice endpoints.** They follow the same rules: ULID-validated `{id}`, the Host allowlist, the Origin
  check on the two POSTs, `Content-Type: application/json` on the re-pick body, and pydantic validation of
  `start_sentence` (a non-negative int; range checked against `transcript.json` → 422). `ref.json` and
  `transcript.json` are parsed server-side and only selected fields are returned: no blob keys or file paths ever
  reach the client. The reference audio is served by blob key built from the voice id. The sentence list is the
  owner's own transcript, so it is treated like other transcripts: never logged.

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
| ✚ `VOICELOOM_QWEN3_MODEL` / `_REVISION` | `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` / empty (= the pinned sha for a known repo: bf16 `a6eb4f68e4b056f1215157bb696209bc82a6db48`, 8-bit `e7dd0585652209fa0d7783659aad4e8a324de11c`; unknown repo → `main` + warning) | worker |
| ✚ `VOICELOOM_QWEN3_TEMPERATURE` / `_TOP_P` / `_TOP_K` / `_REPETITION_PENALTY` | `0.6` / `0.9` / `50` / `1.05` | worker (every Qwen3 `generate`) |
| `VOICELOOM_ASR_MODEL` / `_REVISION` | `mlx-community/whisper-large-v3-turbo-asr-fp16` / pinned sha | worker |
| `VOICELOOM_CLONE_REF_S` | `15` (target) | worker |
| ✚ `VOICELOOM_CLONE_REF_MIN_S` / `VOICELOOM_CLONE_REF_MAX_S` | `12` / `20` | worker (preferred window range) |
| `VOICELOOM_IDLE_UNLOAD_S` | `300` | worker |
| `VOICELOOM_WORKER_POLL_MS` | `250` | worker |
| `VOICELOOM_HEARTBEAT_S` / `VOICELOOM_WORKER_ALIVE_S` | `5` / `15` | worker / API |
| `VOICELOOM_WORKER_NICE` | `10` | worker |
| `VOICELOOM_JOB_MAX_ATTEMPTS` | `2` | worker |
| `VOICELOOM_SSE_POLL_MS` / `VOICELOOM_SSE_KEEPALIVE_S` | `200` / `15` | API |
| `VOICELOOM_EVENTS_RETENTION_H` | `24` | worker (pruning) |
| `VOICELOOM_MAX_SCRIPT_CHARS` / `VOICELOOM_SEGMENT_MAX_CHARS` | `20000` / `300` (capped at the engine `max_chars`) | API |
| ✚ `VOICELOOM_PAUSE_SENTENCE_MS` | `350` (also `line`) | API (segment creation and edit) |
| ✚ `VOICELOOM_PAUSE_QUESTION_MS` | `450` | API |
| ✚ `VOICELOOM_PAUSE_ELLIPSIS_MS` | `800` | API |
| ✚ `VOICELOOM_PAUSE_PARAGRAPH_MS` | `900` | API |
| ✚ `VOICELOOM_PAUSE_CLAUSE_MS` | `150` | API |
| `VOICELOOM_MAX_UPLOAD_MB` / `VOICELOOM_SAMPLE_MIN_S` / `_MAX_S` | `20` / `10` / `90` | API |
| `VOICELOOM_TARGET_LUFS` | `-20` | API |
| `VOICELOOM_MP3_BITRATE` | `192k` | Export Builder |
| `VOICELOOM_FFMPEG` / `VOICELOOM_FFPROBE` | `ffmpeg` / `ffprobe` on PATH | API |
| `VOICELOOM_MIN_FREE_GB` | `2` | API health |
| `VOICELOOM_LOG_LEVEL` | `INFO` | all |
| `VOICELOOM_DEV_ORIGINS` | off (the devserver turns it on) | API: also trust the Vite dev server origins (`localhost:5173`) on state-changing requests |
| `VOICELOOM_PYTHON` | `3.12` | start.sh |
| `HF_HOME`, `HF_HUB_OFFLINE`, `HF_HUB_DISABLE_TELEMETRY` | HF defaults, unset, `1` | worker |

Not settings, on purpose (algorithm constants that do not vary per environment, named in code): the reference
boundary pads (0.15 s / 0.20 s), the 120 ms silence-gap minimum and the 3–30 s fallback range
(`voice/reference.py`); the language → `lang_code` map (`engines/qwen3tts.py`); the known-revision map
(`config.py`); the legacy uniform pause of 300 ms (`audio/export.py`, for pre-pacing generations only); the
±300 ms / 20 ms SRT snap (`audio/export.py`). The Studio "Sentence pause" slider shows 350 ms initially and sends
`pause_ms` only when the owner moves it, so the server setting stays authoritative.

## Decisions

- [ADR-0001: TTS models: Kokoro-82M for stock voices, Qwen3-TTS-1.7B-Base for cloning](adr/0001-tts-models.md)
- [ADR-0002: Local ASR for clone samples: Whisper large-v3-turbo via mlx-audio](adr/0002-sample-transcription-asr.md)
- [ADR-0003: Model runtime: mlx-audio on MLX (no PyTorch); engine runtime on Python 3.12](adr/0003-model-runtime-mlx-audio.md)
- [ADR-0004: SQLite job queue and a single-job worker with idle unload](adr/0004-sqlite-job-queue-and-worker.md)
- [ADR-0005: Worker-to-SSE progress through an events table that the API tails](adr/0005-progress-events-table-sse.md)
- [ADR-0006: Exports are built in the API process, not as worker jobs](adr/0006-exports-in-api.md)
- [ADR-0007: MCP server: official Python SDK over stdio, as a REST client](adr/0007-mcp-server.md)
- ✚ [ADR-0008: Clone quality defaults: sentence-bounded reference, bf16 Qwen3-TTS, cooler sampling, per-voice seed](adr/0008-clone-quality-defaults.md) (proposed; supersedes ADR-0001 in part)
- ✚ [ADR-0009: Script-aware pacing: a segment is a sentence group with a stored pause](adr/0009-script-pacing-segment-groups.md) (proposed)

Decisions recorded in this revision without an ADR (small, reversible):
- Additive migration by column check under `BEGIN IMMEDIATE` (Data → Migration), not a migration framework.
- `prepare_voice` stops loading the TTS model; the adapter's reference check is static (needed for NFR-5).
- A re-pick reuses `transcript.json`; a re-prepare deletes it so Whisper runs again.
- `reference_outdated` is derived by reading `ref.json` when voices are listed (a handful of small files for a
  single user), not stored as a column.
- The seed is generated by the API at voice insert and back-filled by the worker on re-prepare (`WHERE seed IS
  NULL`); `voices.seed` is the source of truth and `ref.json.seed` is a copy for inspection.

## Open questions

None needs a decision for this change. Assumptions carried from the spec (recorded, not open):
- [x] Group as Studio row (not per-sentence rows with aligned cuts): decided in spec FR-18, recorded in ADR-0009.
- [x] "..." is sent to the engine as written: kept; a one-line change in `qwen3tts.synthesize` if the owner hears
  a trailing hesitation.
- [x] Names (pronunciation list) → follow-up F-2; checking output against the script → follow-up F-3.

Decided for v1 (2026-12-09, by Kunal Mugalkhod on the board): one uv-managed Python 3.12 venv; exports built in
the API; English-only stock voices; 1.7B Base for cloning (now bf16 by default, see ADR-0008).

## Out of scope

- Authentication, multiple users, remote access. Binding to anything other than localhost only prints a warning.
- Parallel jobs, a remote GPU worker and Postgres or S3 implementations. The interfaces exist; the
  implementations do not.
- CUDA engine adapters. The Dockerfile and `docs/gpu-hosting.md` describe how one would be added (for example
  the PyTorch `kokoro` and `qwen-tts` packages). They are not built or tested in v1.
- Word-level timings and aligned (ASR-measured) sentence timings in exports; sentence times inside a group are
  estimated (ADR-0009). SSML, take history (A/B), an explicit split action, in-browser recording.
- ✚ Re-splitting or re-pacing generations made before this change; the owner generates again from History.
- ✚ A pronunciation list / respellings (F-2) and an automatic Whisper check of each segment against the script
  (F-3). Only the manual `scripts/bench.py --compare` exists.
- ✚ New TTS or ASR engines, fine-tuning.
- Speech-to-speech, dubbing, music and sound effects, even though mlx-audio supports some of them.
- Automatic model updates. Model revisions are pinned and changed by hand.

## Approval note

approved automatically: YOLO mode is on
