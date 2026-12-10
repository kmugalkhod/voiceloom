# Voiceloom

A local voice studio for your Mac: turn a script into speech with stock voices, or clone a voice from a short
sample. Everything runs on your machine (Apple Silicon, MLX). There is no account, no cloud and no telemetry.

## Quick start

Requirements: macOS on Apple Silicon, [Homebrew](https://brew.sh), and then:

```bash
brew install uv node ffmpeg   # uv fetches Python 3.12 for you
./start.sh
```

`start.sh` checks these tools (and prints the fix for anything missing), creates `.venv`, builds the UI when
it is missing or out of date, starts the API and the worker, waits for `/api/health` and opens
<http://127.0.0.1:7860>. Press Ctrl+C to stop both processes. Running `./start.sh` again while Voiceloom is
up just opens the browser.

Download size: the first run installs about 1 GB of Python and Node packages. Models download on first use and
are cached by Hugging Face in `~/.cache/huggingface`:

| Model | Used for | Download (approximate) |
|---|---|---|
| Kokoro-82M (bf16) | stock voices | about 0.4 GB |
| Qwen3-TTS-12Hz-1.7B-Base (8-bit) | voice cloning | about 2.5 GB |
| Whisper large-v3-turbo (fp16) | transcribing a clone sample with no transcript | about 1.6 GB |

Your data (database, samples and audio) lives in `~/Library/Application Support/Voiceloom`. Every setting is
a `VOICELOOM_*` environment variable (see `voiceloom/config.py`); you can also put them in
`~/Library/Application Support/Voiceloom/voiceloom.env`. For example, `VOICELOOM_PORT=7861 ./start.sh`.

Voiceloom listens on `127.0.0.1` only. It has no login, so if you set `VOICELOOM_HOST` to anything else it
logs a warning: anyone who can reach that address can use it.

## API

The REST API is served by the same process as the UI. Interactive docs (OpenAPI) are at
<http://127.0.0.1:7860/docs>, and the schema at <http://127.0.0.1:7860/openapi.json>.

## Use it from AI agents (MCP)

`voiceloom-mcp` is a stdio MCP server with six tools: `list_voices`, `generate_speech`, `get_generation`,
`regenerate_segment`, `export_generation` and `list_history`. It calls the running app's REST API and never
loads a model, so start Voiceloom first with `./start.sh`.

Claude Desktop (`~/Library/Application Support/Claude/claude_desktop_config.json`), with the absolute path to
this folder:

```json
{
  "mcpServers": {
    "voiceloom": {
      "command": "/path/to/voiceloom/.venv/bin/voiceloom-mcp",
      "env": { "VOICELOOM_URL": "http://127.0.0.1:7860" }
    }
  }
}
```

Claude Code:

```bash
claude mcp add voiceloom --env VOICELOOM_URL=http://127.0.0.1:7860 -- /path/to/voiceloom/.venv/bin/voiceloom-mcp
```

## Development

```bash
uv venv --allow-existing -p 3.12 .venv && uv pip install -p .venv -e ".[dev,engines]" && npm --prefix frontend install
.venv/bin/pytest -q && npm --prefix frontend run test      # tests use a fake engine, never real models
python -m voiceloom.devserver                               # API + worker with the fake engine
```

Demo data for every state the design shows (done, generating, partial, failed, cancelled and queued narrations;
ready, preparing and failed cloned voices): `.venv/bin/python scripts/seed.py http://127.0.0.1:7860 --data data`.
It writes into `--data` (else `VOICELOOM_DATA`, else the repo's `./data`, which the dev server serves), never into
your real library unless you pass `--i-really-mean-the-user-library`. The URL is only a health check, and it is safe
to run again. With a fake-engine worker and `VOICELOOM_FAKE_DELAY_S=2`, the in-progress items stay visibly in
progress. The board's `commands.seed` setting in `sdlc.yaml` is `.venv/bin/python scripts/seed.py {url} --data data`.

Running on Linux with an NVIDIA GPU: see [docs/gpu-hosting.md](docs/gpu-hosting.md) and the `Dockerfile`.

## Browser checks (QA and design fidelity)

The `dev` extra includes Python Playwright (`playwright>=1.56,<2`), which QA and `.sdlc/bin/fidelity.py` use to
drive the real UI. `verify` never downloads browsers. Each Playwright release expects its own Chromium build: the
installed 1.65.3 wants build 1255, while this Mac's cache (`~/Library/Caches/ms-playwright`) holds 1243. Fetch the
matching build once, by hand:

    .venv/bin/python -m playwright install chromium

## Licences

Voiceloom only uses models whose weights allow commercial use. Cloning someone's voice still needs their
consent: the clone dialog asks you to confirm it.

| Component | Role | Licence |
|---|---|---|
| [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M) | stock TTS | Apache-2.0 |
| [Qwen3-TTS-12Hz-1.7B-Base](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base) | voice cloning | Apache-2.0 |
| [Whisper large-v3-turbo](https://huggingface.co/openai/whisper-large-v3-turbo) | sample transcription | MIT |
| [mlx-audio](https://github.com/Blaizzy/mlx-audio) | model runtime | MIT |
| [misaki](https://github.com/hexgrad/misaki) / spaCy `en_core_web_sm` | grapheme-to-phoneme | Apache-2.0 / MIT |
