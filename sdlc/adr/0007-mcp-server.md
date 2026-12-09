# ADR-0007: MCP server: official Python SDK over stdio, as a REST client

Status: accepted
Date: 2026-12-09 · Change: sdlc/changes/2026-12-09-voice-studio-v1

## Context

FR-18 requires an MCP server, `voiceloom-mcp`, on stdio, that exposes six tools and calls the REST API at
`VOICELOOM_URL`. It never loads a model. Claude Desktop and Claude Code launch it as a subprocess, often with a
minimal environment and a working directory other than the repo.

## Options considered

1. **The official `mcp` Python SDK** (2.x, FastMCP decorators) plus `httpx`, packaged in the same Python
   distribution with a console script.
   - Pros: same language and venv; typed tool schemas from type hints; the maintained reference
     implementation.
   - Cons: the SDK is still evolving between major versions.
2. **A TypeScript MCP server** (`@modelcontextprotocol/sdk`) in its own package.
   - Pros: a mature SDK.
   - Cons: a second runtime to install and launch for Claude, and the API types would be duplicated.
3. **Expose MCP from inside the FastAPI process** (streamable HTTP transport).
   - Pros: one process.
   - Cons: the spec asks for stdio, it couples the MCP lifecycle to the API's, and Claude Desktop's local
     config expects stdio.

## Decision

**Option 1.**
- `voiceloom.mcp` uses `mcp>=2.3,<3` and `httpx`. The entry point `voiceloom-mcp` is declared in
  `pyproject.toml` (written by the plan).
- The Claude config uses the absolute path `.venv/bin/voiceloom-mcp`. The README shows the snippet.
- The server imports nothing from `voiceloom.api`, `voiceloom.worker` or `voiceloom.engines`. It uses only a
  small typed client (`voiceloom.client`), which tests can also reuse.
- `generate_speech(wait=true)`:
  1. POST the generation.
  2. Follow its SSE stream until a terminal status or `timeout_s`, falling back to polling
     `GET /api/generations/{id}` every 2 s if the stream drops.
  3. On `done`, call the WAV, MP3 and JSON export endpoints.
  4. Return the absolute file paths the API reports. The API includes `path` in export responses to local
     clients, from `BlobStore.local_path`.
- Errors map from the API's error JSON to MCP tool errors with the same `code` and `message`. If the API is
  unreachable, the tool says "Voiceloom is not running; start it with ./start.sh".
- Nothing is written to stdout except protocol frames. Logs go to stderr.

## Consequences

- The MCP server needs the API (and, for generation, the worker) running. It does not start them itself.
- Returning absolute local paths works only because the MCP client and the API share a machine. That holds in
  v1 and is documented.
- The same venv provides both the app and the MCP server, so no second install is needed.

## Revisit when

- Claude clients prefer streamable HTTP for local servers. Then add an HTTP transport alongside stdio.
- Voiceloom is hosted remotely (the GPU Dockerfile). Then return download URLs instead of paths.
- The `mcp` SDK ships a 3.x major version with breaking changes.
