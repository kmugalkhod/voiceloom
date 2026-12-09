# Intent: Voiceloom v1 — local voice studio

Author: Kunal Mugalkhod · Date: 2026-12-09 · Status: accepted · Record: none

<!-- Status: draft -> accepted | rejected. Only the product owner changes it. -->

## Problem
Good narration and voice cloning today means paying for a hosted service like ElevenLabs: per-character
billing, uploading your own voice to someone else's cloud, and an internet dependency. Free open-source TTS
and cloning models now run on Apple Silicon, but they come as research scripts — no studio UI, no way to fix
one bad sentence in a long script without regenerating everything, no history, no API that tools like Claude
can call. The owner wants an ElevenLabs-style studio that runs free and private on their own MacBook Air.

## Proposed outcome
One command (`./start.sh`) on the Mac starts Voiceloom and opens a clean studio in the browser where the user can:
1. Paste a script, pick a stock voice, and generate speech.
2. Upload a 30–60 s sample of their own voice, save it as a named voice, and use it for any script.
3. Work on long scripts sentence by sentence: the script is split into sentences, each is generated on its
   own and shown in a list where any sentence can be played, edited and regenerated without redoing the rest,
   with live per-sentence progress.
4. Export the full narration as WAV and MP3, plus a timings file with start/end per sentence.
5. Browse a history of past generations and replay or download any of them.
6. Do all of the above through a local REST API, and from Claude through an MCP server.

The Mac stays responsive: models run in a separate worker, one job at a time, and are unloaded after idle time.

## Affected users and systems
- The owner, as a single local user (narration, voice-overs, personal voice clone).
- Claude (desktop / Claude Code) as an API client through the MCP server.
- Systems: new repo — React/Vite/TS frontend, FastAPI backend, Python worker, SQLite, local audio folder,
  open-source TTS models (MPS or MLX).

## Constraints
- Free: no paid APIs, no cloud calls at generation time (model weights may be downloaded once).
- Runs natively on macOS Apple Silicon (MacBook Air, fanless, ~16 GB unified memory); no Docker for local use.
- Architecture fixed by the owner: frontend built to static files served by FastAPI (single origin);
  the API never runs a model; a separate worker takes jobs from a SQLite-backed queue, one at a time, and
  unloads the model after idle; progress via Server-Sent Events per sentence; SQLite metadata + local audio folder.
- Storage, queue and engines behind interfaces so Postgres, S3, a remote GPU worker and other models can
  replace them later. One engine adapter per model.
- The architect picks the best current free open-source models for Apple Silicon — one for stock voices,
  one for cloning — and records why.
- A Dockerfile is added only for later GPU hosting.
- Voice samples and generated audio stay on the machine.

## Out of scope
- User accounts, authentication, billing.
- Cloud hosting / deployment (beyond the future-facing Dockerfile).
- Multi-user concurrency, parallel jobs, speech-to-speech, dubbing, sound effects, music.

## Success measure
- From a fresh clone, `./start.sh` brings up API + worker and opens the UI; the user generates a stock-voice
  narration and a cloned-voice narration with no paid service involved.
- Editing and regenerating one sentence of a 20+ sentence script regenerates only that sentence.
- Exported WAV/MP3 play back correctly and the timings file matches the sentence boundaries.
- Claude can list voices and generate a narration through the MCP server.
- While idle the worker releases model memory; the UI stays responsive during generation.

## Open questions
- ASSUMED: Single local user, bound to 127.0.0.1 only — no auth needed in v1.
- ASSUMED: English is the primary language for v1; other languages only if the chosen models support them for free.
- ASSUMED: The machine reports an Apple M4 with 16 GB RAM (owner said M5); models must fit comfortably in 16 GB.
- ASSUMED: One-time download of model weights from Hugging Face on first use is acceptable ("free", not "offline-from-day-one").
- ASSUMED: The owner only clones voices they have the right to use (their own); the app shows a short consent note on upload.
- ASSUMED: ffmpeg (already installed via Homebrew) may be used for MP3 encoding.
- ASSUMED: Generation speed target is "usable on a MacBook Air" rather than real-time; exact numbers are set in the spec.
