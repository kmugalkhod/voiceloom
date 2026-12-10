# Running Voiceloom on a GPU host

Voiceloom v1 is built for a Mac: `./start.sh` runs the API and the worker locally with the MLX engines
(Kokoro, Qwen3-TTS, Whisper). The `Dockerfile` is for people who want to run it on a Linux machine with an
NVIDIA GPU instead. It is not used by `start.sh` and it is not built in CI.

## What the image contains

- The API and the worker (`voiceloom` package), ffmpeg and the built UI.
- `VOICELOOM_ENGINES=fake` by default, because the MLX engines only run on Apple Silicon. v1 has no CUDA
  engine adapter yet (see "Adding a CUDA engine" below).
- Data lives in the `/data` volume (`VOICELOOM_DATA=/data`): the SQLite database and the audio files.

## Build and run

```bash
docker build -t voiceloom .
docker volume create voiceloom-data

# API (serves the UI on port 7860)
docker run -d --name voiceloom-api -p 127.0.0.1:7860:7860 -v voiceloom-data:/data voiceloom

# Worker (same image, different command; shares the data volume)
docker run -d --name voiceloom-worker --gpus all --no-healthcheck -v voiceloom-data:/data \
  voiceloom python -m voiceloom.worker
```

The API and the worker talk only through the SQLite database and the blob folder, so they must share the
same `/data` volume on the same host. SQLite over a network filesystem is not supported.

Inside the container the API listens on `0.0.0.0` so Docker can forward the port, and it logs a warning
because the host is not loopback. Voiceloom has no login: publish the port on `127.0.0.1` as above, or put it
behind an authenticating reverse proxy, and add that proxy's host name to `VOICELOOM_ALLOWED_HOSTS`.

## Adding a CUDA engine

1. Build on a CUDA base image and install the PyTorch engine packages:

   ```bash
   docker build -t voiceloom-cuda \
     --build-arg BASE_IMAGE=nvidia/cuda:12.8.1-cudnn-runtime-ubuntu24.04 \
     --build-arg EXTRA_PIP="torch kokoro qwen-tts" .
   ```

   The CUDA base image has no Python 3.12 by default. Add it (for example with `uv python install 3.12`)
   before the `pip install` step.
2. Write an adapter in `voiceloom/engines/` that implements the `TTSEngine` interface (as the MLX adapters
   do) on top of the PyTorch `kokoro` or `qwen-tts` package, and register it under a new engine name.
3. Run the worker with `VOICELOOM_ENGINES=<your engine names>` and point `VOICELOOM_STOCK_ENGINE` /
   `VOICELOOM_CLONE_ENGINE` at them. Only the worker needs the GPU; the API never loads a model.

Check each model's weights licence before you use it commercially (see the README).
