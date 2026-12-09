# ADR-0005: Worker-to-SSE progress through an events table that the API tails

Status: accepted
Date: 2026-12-09 · Change: sdlc/changes/2026-12-09-voice-studio-v1

## Context

Progress must reach browsers and the MCP server over SSE, one event per segment status change, plus a
generation summary (FR-9). Clients that reconnect must get the current state, then only the events after
`Last-Event-ID`. The status changes happen in the worker, a separate process. The SSE connections live in the
API process. Both processes already share the SQLite file.

## Options considered

1. **Events table in SQLite, tailed by the API.** Events are appended in the same transaction as each state
   change (`seq` AUTOINCREMENT). One asyncio task in the API polls `SELECT … WHERE seq > :last ORDER BY seq`
   every 200 ms and fans out to per-generation subscriber queues.
   - Pros: durable; exactly the history `Last-Event-ID` needs; atomic with the state change; no new moving
     parts.
   - Cons: up to 200 ms of latency and a constant cheap query.
2. **Worker pushes to the API** (HTTP POST to an internal endpoint, or a Unix domain socket).
   - Pros: lowest latency.
   - Cons: events are lost if the API is down or restarting. Replay for `Last-Event-ID` would still need
     storage. It adds an internal endpoint that must be protected, and couples the worker to the API's
     liveness.
3. **Watch the SQLite file** (`PRAGMA data_version`, or kqueue on the WAL file) to trigger reads.
   - Pros: fewer idle queries.
   - Cons: platform-specific and fiddly with WAL. It still needs option 1's table.
4. **Redis pub/sub.**
   - Pros: proven.
   - Cons: a new daemon, and not durable.

## Decision

**Option 1.**
- `events(seq INTEGER PRIMARY KEY AUTOINCREMENT, generation_id, type, payload_json, created_at)`, indexed on
  `(generation_id, seq)`.
- The **API** also writes events for its own changes: create, edit (segment goes back to `queued`), insert,
  delete and cancel. This keeps the stream complete.
- **SSE handler:**
  1. Validate the ULID and that the generation exists.
  2. Read the current max `seq`, the generation and its segments in one read transaction.
  3. Send a `generation` snapshot and one `segment` snapshot per segment, all tagged with `id: <max seq>`.
  4. Subscribe from `max(Last-Event-ID, snapshot seq)`. Send live events with `id: <seq>` and a keep-alive
     comment every 15 s.
  5. Close the stream after a terminal generation status, once no events are pending. Clients may reconnect.
- **Event payloads** are small: `{segment_id, idx, status, take, duration_s, error}` or
  `{status, done_count, failed_count, total}`. No script text beyond what the client already has.
- **Pruning:** the worker deletes events older than `VOICELOOM_EVENTS_RETENTION_H` for generations that are no
  longer active. If `Last-Event-ID` is older than the oldest kept event, the snapshot alone is correct.

## Consequences

- Live updates typically arrive within 200–300 ms. That is well within "live" for sentences that take seconds
  to generate.
- One poll query per interval no matter how many clients are connected. It uses the `seq` primary key, so it
  is microseconds on WAL.
- The MCP server's `wait=true` uses the same stream, so there is one mechanism for both clients.
- A remote worker later still works, as long as it writes events through whatever store replaces SQLite (for
  example Postgres `LISTEN/NOTIFY` plus the same table).

## Revisit when

- Latency under 100 ms is needed (for example streaming partial audio). Then add a push hint over a Unix socket
  on top of the table.
- The metadata store moves to Postgres. Then use `LISTEN/NOTIFY` to trigger reads instead of polling.
