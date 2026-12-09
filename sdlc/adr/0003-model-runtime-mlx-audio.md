# ADR-0003: Model runtime: mlx-audio on MLX (no PyTorch); engine runtime on Python 3.12

Status: accepted
Date: 2026-12-09 · Change: sdlc/changes/2026-12-09-voice-studio-v1

## Context

The worker has to load Kokoro-82M, Qwen3-TTS-1.7B-Base and Whisper large-v3-turbo (ADR-0001 and ADR-0002) on
Apple Silicon, install with pip in a venv, and release memory reliably after an idle period. Library churn on
Apple Silicon is a named risk. The owner wants Python 3.11–3.13 supported. Python 3.13 is the system Python and
uv is available.

Facts checked on PyPI on 2026-12-09:
- `mlx-audio` 0.6.10 (2026-12-07): requires Python ≥ 3.11, MIT licence. Depends on `mlx>=0.32.4`,
  `transformers>=5.14` and `huggingface_hub>=1.0`, but **not torch**.
- `mlx` 0.32.5 ships wheels for cp310–cp315.
- `misaki` 0.9.4 (Kokoro G2P, also `misaki-fork` 0.9.6) declares **`requires_python <3.13`**.
- The `misaki[en]` extra pulls in `spacy-curated-transformers`, which depends on **torch**.
- At runtime, `misaki.en` calls `spacy.cli.download("en_core_web_sm")` if the model is missing. That is a pip
  install at run time.
- The upstream PyTorch packages (`kokoro` 0.9.4 also `<3.13`; `chatterbox-tts`; `qwen-tts`) run on MPS but
  bring in torch, which is about 1 GB, and leave MPS memory behind.

## Options considered

1. **mlx-audio for all three models (MLX).**
   - Pros: one pinned library and native Metal kernels; quantised variants (4/6/8-bit); `mx.clear_cache()`
     frees GPU memory; no torch.
   - Cons: fast-moving (a release every few days), and the ports are community-maintained.
2. **Upstream PyTorch packages on MPS** (`kokoro`, `qwen-tts`, Whisper via `transformers`).
   - Pros: reference implementations, and the same code later runs on CUDA (the Dockerfile).
   - Cons: about 1 GB of torch. MPS memory is not reliably returned (`torch.mps.empty_cache` is partial), which
     puts the idle RSS < 600 MB target at risk. Slower than MLX on M-series. Three packages to pin.
3. **Mixed** (for example MLX for Kokoro, PyTorch for Qwen3).
   - Pros: none that matter here.
   - Cons: both runtimes in one process, the worst of both for memory.

On the Python cap:
- a. Engine runtime on **Python 3.12**. The core package stays 3.11–3.13.
- b. Force misaki onto 3.13 with `--ignore-requires-python`. This bypasses the resolver and can break silently.
- c. Drop Kokoro for Qwen3-TTS-CustomVoice (no cap). This gives fewer voices and a slower stock path.

## Decision

- **Option 1: mlx-audio for every model**, pinned exactly (`mlx-audio==0.6.10`). `mlx` is pinned with a
  compatible range (`mlx>=0.32.4,<0.33`). Model repo ids are pinned to commit revisions.
- **Packaging** (`pyproject.toml`; the plan writes it, this ADR does not):
  - the core dependencies are FastAPI, uvicorn, sse-starlette, pydantic-settings, python-multipart,
    python-ulid, numpy, soundfile, pyloudnorm, httpx and mcp;
  - the `engines` extra (marked `python_version < "3.13"`) contains `mlx-audio==0.6.10`, `mlx`, `misaki==0.9.4`
    **without** the `[en]` extra, and its English needs listed explicitly: `spacy>=3.8,<3.9`, `num2words`,
    `phonemizer-fork`, `espeakng-loader`;
  - `en_core_web_sm` is pinned as a direct-URL wheel (`en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl`).

  This keeps torch out and stops misaki's runtime download.
- **Python:** the engine runtime is **Python 3.12** (option a). `start.sh` uses `python3.12` if it is on PATH,
  otherwise `uv python install 3.12` and `uv venv -p 3.12 .venv`. The core package, the API, the MCP server and
  the whole fake-engine test suite support 3.11–3.13. Note that numpy 2.5 needs Python ≥ 3.12, so on 3.11 the
  resolver picks numpy 2.4.
- **Import discipline:** engine adapters import `mlx` and `mlx_audio` inside `load()`, not at module top.
  `voiceloom.api` never imports `voiceloom.engines.<real adapter>`. The API reads stock voice manifests from
  JSON. A test enforces this (NFR-1).
- **Unload:** `model = None`, `gc.collect()`, `mx.clear_cache()`. The heartbeat reports RSS so the idle target
  can be observed.

## Consequences

- The worker installs about 1.5 GB of Python packages (transformers, spaCy and mlx) instead of about 3 GB with
  torch.
- The project venv must be 3.12 to run real engines. This conflicts with today's `sdlc.yaml` setup command
  (`python3 -m venv`, which is 3.13 here). That is listed as an open question in ARCHITECTURE.md, and the human
  owns that setting.
- mlx-audio changes quickly. Upgrades are deliberate: bump the pin, then run `pytest -m engine` and
  `scripts/bench.py`.
- A CUDA host (Dockerfile) cannot use MLX. It would add PyTorch adapters (`kokoro`, `qwen-tts`) behind the
  same `TTSEngine` protocol, on its own image.

## Revisit when

- `misaki` (or a Kokoro G2P replacement) supports Python 3.13. Then move the runtime to 3.13.
- An mlx-audio release breaks an adapter, or the ports go unmaintained for more than 3 months. Then fall back
  to the upstream PyTorch package for that model, in a separate worker process.
- Idle RSS after `mx.clear_cache()` stays above 600 MB. Then run engines in a child process that exits on
  unload (ADR-0004).
