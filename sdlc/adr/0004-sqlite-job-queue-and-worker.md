# ADR-0004: SQLite job queue and a single-job worker with idle unload

Status: accepted
Date: 2026-12-09 · Change: sdlc/changes/2026-12-09-voice-studio-v1

## Context

The owner fixed the shape: a separate worker takes jobs from a SQLite-backed queue, runs one at a time and
unloads the model when idle. The spec requires:
- atomic claims, with two workers never claiming the same job;
- re-queueing a crashed job up to 2 attempts;
- cancellation;
- edits that regenerate only one segment;
- at most one engine loaded.

What remains open is how the queue is implemented, how the worker finds work, and how unloading works.

## Options considered

1. **Jobs table in the metadata SQLite file, claimed with `BEGIN IMMEDIATE` + `UPDATE … RETURNING`, and a
   poll loop (250 ms when idle).**
   - Pros: transactional with metadata (enqueue and segment insert commit together); no new dependency; easy
     to inspect.
   - Cons: polling costs a tiny, constant amount of CPU.
2. **A queue library (huey with the SQLite backend, or `persist-queue`).**
   - Pros: ready-made retries.
   - Cons: a second schema outside our transactions, so enqueueing would not be atomic with the segment rows.
     Priorities and engine affinity would need custom work anyway.
3. **Redis or RQ, Celery.**
   - Pros: proven.
   - Cons: a new daemon to install on the Mac. Overkill for one user and one worker.

On unloading:
- a. Unload in-process (`gc` + `mx.clear_cache()`).
- b. Run the engine in a child process and kill it on unload.

Option b frees memory for certain but costs complexity and a re-import on every load.

## Decision

- **Option 1**, behind the `JobQueue` protocol: `enqueue`, `claim(worker_id, loaded_engine)`, `complete`,
  `fail`, `cancel_for_generation`, `requeue_orphans`, `depth`.
- **Claim order:** `ORDER BY priority ASC, (engine = :loaded_engine) DESC, created_at ASC`. Priorities:
  - 10: `prepare_voice` and `preview_voice`
  - 20: interactive segment edit, regenerate or insert
  - 30: bulk generation segments

  The engine tiebreak avoids flipping between models when stock and clone work are both queued at the same
  priority.
- **Crash recovery:** on start, the worker finds `running` jobs whose `worker_id` heartbeat is stale (or
  absent). If `attempts < VOICELOOM_JOB_MAX_ATTEMPTS` it sets them back to `queued` with `attempts + 1`;
  otherwise it marks them `failed` and fails their segment, with an event. Job `attempts` is incremented at
  claim time.
- **Cancel:** in one transaction the API sets queued jobs for the generation to `cancelled` and sets the
  generation to `cancelled`. Before committing a result, the running job checks the generation status and the
  segment `rev`, and discards the audio if either changed ("finishes or is abandoned").
- **Worker loop:** one thread runs `claim → handle → commit`. A heartbeat thread writes `worker_status` every
  5 s. `os.nice(VOICELOOM_WORKER_NICE)` is set at start. SIGTERM finishes or abandons the current job, unloads
  and exits. `start.sh` restarts the worker if it exits unexpectedly.
- **Unload:** in-process (option a). After `VOICELOOM_IDLE_UNLOAD_S` without claiming a job, and before loading
  a different engine.

## Consequences

- SQLite connections in both processes use WAL, `busy_timeout=5000` and short write transactions. Model
  inference never happens inside a transaction.
- A remote GPU worker later means a new `JobQueue` implementation (for example HTTP claims through the API, or
  Postgres `SELECT … FOR UPDATE SKIP LOCKED`). The handlers stay the same.
- Polling at 250 ms is negligible on an M4. The first job after a POST waits at most about 250 ms.
- AC-13 (two concurrent workers never claim the same job) holds because `BEGIN IMMEDIATE` serialises writers.

## Revisit when

- More than one worker or a remote worker is needed. Then add a Postgres or HTTP `JobQueue`.
- Idle RSS after an in-process unload stays above 600 MB. Then switch to option b (an engine child process).
- Queue latency matters more than 250 ms. Then wake the worker through a local socket or an `fcntl` file
  notification.
