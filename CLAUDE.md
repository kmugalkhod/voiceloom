# Voiceloom

<!-- Keep this under a page. When Claude makes the same mistake twice, the correction goes here. -->

## Commands
- Setup (install deps): `uv venv --allow-existing -p 3.12 .venv && uv pip install -p .venv -e ".[dev,engines]" && npm --prefix frontend install` (Python 3.12: the MLX engines need ≤ 3.12)
- Build: `npm --prefix frontend run build` (static files served by the FastAPI backend)
- Test: `.venv/bin/pytest -q && npm --prefix frontend run test`
- Lint: `.venv/bin/ruff check . && npm --prefix frontend run lint`
- Real-engine tests: `.venv/bin/pytest -m engine` (manual)

## Verifying your work
- Run `python .sdlc/bin/sdlc.py verify` (setup → build → test → lint) before reporting any task complete, and paste the output.
- New dependency: add it to the manifest (requirements.txt / pyproject.toml / package.json) with a version constraint, then run verify — the setup step installs it. Never pip/npm install ad hoc.
- If a test fails, fix the code, not the test. Never skip, delete or loosen a failing test.
- For bug fixes: reproduce the bug as a failing test first (`/sdlc:bugfix`).

## Conventions
- Python 3.12 venv (uv), FastAPI backend, separate worker process; React + Vite + TypeScript frontend in `frontend/`.
- Tests never load real TTS models: use the fake engine adapter.
- Run locally with `./start.sh` (API + worker, opens the UI). No Docker for local use.
- After upgrading, re-prepare cloned voices (Voices → Reference → Prepare again) so they get whole-sentence references and a seed; check clone quality with `scripts/bench.py --compare script.txt --voice <id>` (manual).
<!-- Language/framework versions, patterns that matter, naming. -->

## Architecture
- `sdlc/ARCHITECTURE.md` (approved) + `sdlc/adr/`: API never loads models; worker runs one job at a time via mlx-audio (Kokoro stock, Qwen3-TTS cloning, Whisper ASR).
<!-- Top-level folders and what lives where. Generated code you must never edit. -->
- `voiceloom/api/` REST API + UI static serving (never imports model libraries); `voiceloom/worker/` job runner; `voiceloom/engines/` TTS/ASR adapters (MLX + fake); `voiceloom/store/`, `voiceloom/queue/` SQLite metadata, blobs, jobs; `voiceloom/text/`, `voiceloom/audio/` segmenting, upload normalising, export; `voiceloom/services/` use cases (voices, generations, segments, exports) shared by the API routes; `voiceloom/mcp/` stdio MCP server over REST; `voiceloom/devserver.py` API + worker for dev/QA.
- `frontend/` React + Vite UI (`frontend/dist/` is build output, never edit); `tests/` pytest (fake engine); `scripts/` dev tools (`seed.py` demo data for a dev data folder); `start.sh` macOS launcher; `Dockerfile` + `docs/gpu-hosting.md` optional GPU hosting; `sdlc/` change artifacts, ARCHITECTURE.md, ADRs.

## How work flows here (AI-native SDLC)
- Every change lives in `sdlc/changes/<date>-<slug>/`: intent.md -> spec.md -> plan.md -> code + tests -> review.md.
- Nothing is implemented without an accepted plan.md. When the implementation departs from the plan, update plan.md in the same commit.
- Governance files (`.sdlc/config.json`, `.sdlc/state/`, `.sdlc/bin/`) are human-owned; hooks block edits to them.
- The agent never pushes to a protected branch and never runs a production action without a release authorization.
- Settings live in `sdlc.yaml` (YOLO, model per phase, team size, ports, commands). When the user asks to change a setting, edit that file and tell them what changed; never change it on your own initiative.

## Things Claude gets wrong
<!-- One line per repeated mistake. -->
