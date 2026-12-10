# ADR-0001: TTS models: Kokoro-82M for stock voices, Qwen3-TTS-1.7B-Base for cloning

Status: accepted
Date: 2026-12-09 · Change: sdlc/changes/2026-12-09-voice-studio-v1

Superseded in part by [ADR-0008](0008-clone-quality-defaults.md) (cloning checkpoint and sampling): the cloning
default is now the bf16 checkpoint at a pinned revision, with temperature 0.6 / top_p 0.9 and a per-voice seed.
The 8-bit checkpoint below remains a supported fallback. Everything else here still stands.

## Context

Voiceloom needs two engines that run well on an Apple M4 MacBook Air (16 GB unified memory, fanless):
- a **stock-voice** engine: many good English voices, fast (RTF ≤ 0.5), small;
- a **zero-shot cloning** engine that works from a 30–60 s sample: high speaker similarity, RTF ≤ 1.5, peak
  RSS < 8 GB.

Spec C-1 allows non-commercial weights for personal use, but prefers Apache/MIT where quality is comparable.
The clone dialog shows the model's licence. The stack must install with pip in a venv. The API never runs a
model.

Research was done on 2026-12-09 against PyPI, the Hugging Face model API and GitHub. Hugging Face downloads are
for the last 30 days.
- mlx-audio 0.6.10 was released on 2026-12-07 and supports over 25 TTS families on MLX.
- Qwen3-TTS (Jan 2026) is the most-downloaded open cloning model this year: 4.3M/month for 1.7B-Base.
- Kokoro-82M is still the most-used small stock TTS: 13.7M/month.

Quality claims below come from vendor reports and community use, not from Voiceloom's own measurements.
`scripts/bench.py` and `pytest -m engine` confirm speed and memory on the target Mac.

## Options considered

### Stock voices

| Candidate | Licence (weights) | Apple Silicon path | Size / speed on 16 GB | Notes |
|---|---|---|---|---|
| **Kokoro-82M** (hexgrad) | Apache-2.0 | mlx-audio (MLX), `mlx-community/Kokoro-82M-bf16` (0.4 GB) | about 0.5–1 GB RSS; far faster than real time | 54 presets, about 28 of them English (US/UK). Top of open TTS arenas for its size. Speed control. Needs `misaki` G2P, which caps Python at < 3.13. |
| Qwen3-TTS-0.6B/1.7B-CustomVoice | Apache-2.0 | mlx-audio | 2.5 GB at bf16; RTF about 0.5–1 | Only 9 preset speakers (2 native English). Emotion via `instruct`. No misaki, so Python 3.13 works. |
| Chatterbox / Chatterbox-Turbo (Resemble) | MIT | mlx-audio (`chatterbox-turbo-8bit`, 0.7 GB) | fast | A cloning model with one default voice. No stock library. |
| KittenTTS 0.8, Soprano-1.1-80M, MeloTTS | Apache / unstated / MIT | mlx-audio | tiny | Fewer voices and lower naturalness than Kokoro. Soprano's card states no licence. |
| Phonon-31M/40M (Gradium) | CC-BY-NC-4.0 | mlx-audio | tiny | New (Oct 2026) and non-commercial. Fewer voices. |
| Voxtral-4B-TTS (Mistral) | CC-BY-NC-4.0 | mlx-audio (bf16, about 8 GB) | heavy | 20 voices and very good, but non-commercial and too heavy for a fast stock path. |

### Cloning (zero-shot, 30–60 s sample)

| Candidate | Licence (weights) | Apple Silicon path | Size on 16 GB | Needs transcript | Notes |
|---|---|---|---|---|---|
| **Qwen3-TTS-12Hz-1.7B-Base** (Alibaba) | Apache-2.0 | mlx-audio, `mlx-community/…-1.7B-Base-8bit` (also 4/5/6-bit, bf16) | about 3–4.5 GB peak | yes (`ref_text`) | Reported state of the art on Seed-TTS-eval (similarity and WER) at release. 10 languages. 12.5 Hz codec, so AR decoding is cheap. Streaming. Very active community. |
| Qwen3-TTS-12Hz-0.6B-Base | Apache-2.0 | mlx-audio | about 2 GB | yes | About 2× faster with slightly lower similarity. Kept as the config fallback. |
| Chatterbox / Chatterbox-Turbo (Resemble) | MIT | mlx-audio; also the PyTorch `chatterbox-tts` 0.1.7 on MPS | 0.7–3 GB | **no** | Strong English expressiveness, with emotion exaggeration control. Turbo is 350M and fast. Uses only about 10 s of the reference. Speaker similarity is generally below Qwen3-TTS and VoxCPM2 in published evals. |
| VoxCPM2 (OpenBMB, Apr 2026) | Apache-2.0 | mlx-audio (`VoxCPM2-8bit`, about 3 GB) | about 4–5 GB | optional | 2B, 48 kHz, tokenizer-free diffusion AR. Very high quality. Slower per second of audio than Qwen3 on a bandwidth-limited Air. Newer MLX port. |
| OmniVoice (k2-fsa, Mar 2026) | Apache-2.0 (repo) | mlx-audio (`OmniVoice-bf16`) | about 2 GB | yes | 646 languages, non-AR masked generation. Needs a `duration_s` estimate per sentence, which adds pacing risk. The HF card has no licence field (the repo is Apache-2.0). |
| Higgs Audio v2/v3 (Boson) | Boson community licence (Llama-derived) | mlx-audio (q6/q8) | 3–4B, 3–5 GB | yes | Expressive, but heavier and under a custom licence. Gated. |
| F5-TTS / F5-TTS-MLX | CC-BY-NC-4.0 (code MIT) | `f5-tts-mlx` 0.2.6 (last release Mar 2025) | about 1.5 GB | yes | Good quality, but non-commercial and the MLX port is unmaintained. |
| XTTS-v2 (Coqui) | Coqui Public Model License (non-commercial) | `coqui-tts` 0.28 (PyTorch; MPS is partial) | about 2 GB | no | Its owner company is defunct, and its quality has been overtaken. |
| Sesame CSM-1B / MisoTTS | Apache-2.0 | mlx-audio | about 2–4 GB | yes (context turns) | Built for conversation. Long-form narration drifts. |
| Orpheus-3B | Apache-2.0 (Llama-based) | community MLX ports | 3B | n/a | Mostly fixed voices, weak zero-shot. Heavy. |
| Dia-1.6B | Apache-2.0 | mlx-audio | about 3 GB | yes | Dialogue-oriented. Voice is inconsistent across separate calls, which is bad for per-sentence generation. |
| Spark-TTS-0.5B | CC-BY-NC-SA-4.0 | mlx-audio | about 1 GB | yes | Non-commercial (share-alike). Overtaken. |
| CosyVoice 3 (Fun-CosyVoice3-0.5B) | Apache-2.0 | PyTorch only (no maintained MLX port) | about 2 GB | yes | Good quality, but the install is heavy (conda-oriented, many pins). |
| Zonos v0.1 / ZONOS3-Mini | Apache-2.0 | ZONOS3-Mini in mlx-audio (Nov 2026) | about 1.5 GB | no | ZONOS3-Mini is very new (a few thousand downloads). Worth watching. |
| Fish-Speech / OpenAudio S1-mini | CC-BY-NC-SA-4.0 | PyTorch (MPS) | about 1–2 GB | yes | Non-commercial and gated. |
| IndexTTS-2 (bilibili) | custom bilibili licence (commercial use needs a request) | PyTorch (MPS) | about 3 GB | no | Strong duration control. Custom licence and no MLX. |
| VibeVoice-1.5B (Microsoft) | MIT | community ports | about 3 GB | no | Microsoft pulled the original repo and code in 2025 over misuse concerns, so its status is uncertain. |
| Reverb-TTS (Software Mansion, Oct 2026) | CC-BY-NC-4.0 | mlx-audio | 297M | no | New and non-commercial. |
| Voxtral-4B-TTS | CC-BY-NC-4.0 | mlx-audio | about 8 GB at bf16 | — | Over the memory budget and non-commercial. |

## Decision

- **Stock engine: Kokoro-82M** (`mlx-community/Kokoro-82M-bf16`), loaded through `mlx-audio==0.6.10` with
  `misaki` G2P. It is the best quality per byte, has the largest English voice set and needs about 1 GB.
  The RTF target of 0.5 is met with headroom for a throttling fanless Air. Apache-2.0.
- **Cloning engine: Qwen3-TTS-12Hz-1.7B-Base, 8-bit MLX** (`mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit`),
  loaded through `mlx-audio==0.6.10`.
  - It has the best published zero-shot similarity and intelligibility among models that fit 16 GB.
  - It uses the same library as the stock engine and is Apache-2.0, so v1 needs **no non-commercial
    weights**.
  - `VOICELOOM_QWEN3_MODEL` can switch it to the 0.6B Base, or to 4- or 6-bit quantisations, if the bench
    misses the RTF target.
- **Runner-up for cloning: Chatterbox-Turbo (MIT)** through mlx-audio. It needs no transcript and is lighter
  and faster, but its speaker similarity is lower. It is the first swap if Qwen3-TTS fails the bench or its
  MLX port regresses. VoxCPM2 is the quality-first alternative once the M4 Air bench confirms its speed.
- **Runner-up for stock: Qwen3-TTS-0.6B-CustomVoice**. It has fewer voices but no Python 3.13 cap.
- **Reference handling.** Qwen3-TTS conditions every sentence on the reference audio and its text. So
  `prepare_voice` picks a clean window of about 15 s (`VOICELOOM_CLONE_REF_S`) from the normalised sample, and
  stores `ref.wav` and `ref_text`. This keeps the prefill cost per sentence bounded. The full sample is kept so
  the voice can be re-prepared.

### Licence table (shown in the UI)

| Model | Role | Weights licence | Commercial use | Shown in |
|---|---|---|---|---|
| Kokoro-82M (`mlx-community/Kokoro-82M-bf16`) | stock TTS | Apache-2.0 | yes | Voices page footer, `/api/voices` engine info |
| Qwen3-TTS-12Hz-1.7B-Base (`mlx-community/…-8bit`) | cloning TTS | Apache-2.0 | yes | Clone dialog licence note |
| Whisper large-v3-turbo (`mlx-community/whisper-large-v3-turbo-asr-fp16`) | sample ASR | MIT (OpenAI weights) | yes | Clone dialog licence note |
| mlx-audio | runtime library | MIT | yes | README |
| misaki / spaCy `en_core_web_sm` | G2P | Apache-2.0 / MIT | yes | README |

Each `TTSEngine` adapter exposes `license` (an SPDX id plus a URL). `/api/voices` returns it, so the UI never
hardcodes it. Using your own voice is still subject to the consent checkbox (FR-3).

## Consequences

- Both engines and the ASR share one runtime (mlx-audio on MLX, see ADR-0003). There is one dependency to pin
  and one cache to clear, and no PyTorch in the worker.
- All weights are permissive, so the C-1 non-commercial allowance is not used in v1. Swapping in an NC model
  later (for example Voxtral or Reverb) only changes the licence string the dialog shows.
- Qwen3-TTS needs a transcript of the reference, which brings in an ASR model (ADR-0002). A user-typed
  transcript skips it.
- Kokoro pins the engine runtime to Python ≤ 3.12 (ADR-0003).
- Both engines output 24 kHz. Exports and timings assume each generation's engine rate, so a 48 kHz engine
  (VoxCPM2) would need nothing more than its own `sample_rate`.
- First-run download: Kokoro about 0.4 GB, Qwen3 1.7B 8-bit about 2.5 GB, Whisper turbo about 1.6 GB, so
  about 4.5 GB in total. The UI and README show this.
- Speed: Kokoro supports `speed`. Qwen3-TTS Base does not, so the adapter sets `supports_speed = False` and
  the UI disables the slider for cloned voices.

## Revisit when

- `scripts/bench.py` on the M4 Air measures clone RTF > 1.5, or peak RSS > 8 GB. Then try the 0.6B Base or
  6-bit first, then Chatterbox-Turbo.
- Listening tests show Qwen3 clones drifting across sentences of a long script. Then evaluate VoxCPM2 and
  Chatterbox on the same sample.
- `misaki` ships Python 3.13 support, or Kokoro is replaced, which lifts the Python cap.
- A newer permissively licensed model gets an mlx-audio port with clearly better published similarity and RTF
  ≤ 1.5 on M-series Air hardware (for example ZONOS3-Mini or OmniVoice as they mature).
- Commercial use becomes a goal. Today's picks already allow it, but each future swap must be checked again.
