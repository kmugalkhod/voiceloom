# ADR-0002: Local ASR for clone samples: Whisper large-v3-turbo via mlx-audio

Status: accepted
Date: 2026-12-09 · Change: sdlc/changes/2026-12-09-voice-studio-v1

## Context

The cloning engine (Qwen3-TTS Base, ADR-0001) needs `ref_text`, the exact words spoken in the reference clip.
Spec C-2 says the worker transcribes the sample locally when the user leaves the transcript empty. We also cut
a reference window of about 15 s from a 30–60 s sample. That needs timestamps so the window starts and ends on
phrase boundaries, and so the window's text matches its audio.

The ASR runs only inside `prepare_voice`. It counts as the one loaded model (NFR-2), and it must be free,
offline after the first download, and good at English, with other languages as a bonus.

## Options considered

| Option | Licence | Size | Timestamps | Languages | Trade-offs |
|---|---|---|---|---|---|
| **Whisper large-v3-turbo** via mlx-audio STT (`mlx-community/whisper-large-v3-turbo-asr-fp16`) | MIT | 1.6 GB | segment-level (word-level available) | 99 | Robust, and its language detection sets the voice's `language`. Same library as the TTS engines. Transcribes 60 s in a few seconds on M-series. |
| Parakeet-TDT-0.6B-v2/v3 via mlx-audio or `parakeet-mlx` 0.8 | CC-BY-4.0 | 2.5 GB | word-level | EN (v2) / 25 EU (v3) | Excellent English WER and very fast. Attribution licence. No Chinese or Japanese for Qwen3's other languages. |
| Qwen3-ASR-0.6B-8bit via mlx-audio | Apache-2.0 | 1.0 GB | needs Qwen3-ForcedAligner (a second model) | 30+ | Strong WER and smallest. Getting timestamps means loading and unloading two models. |
| `mlx-whisper` 0.4.3 (separate package) | MIT | same | word-level | 99 | An extra dependency for the same model. Last release Aug 2025. |
| No ASR: transcript required in the form | — | — | — | — | Simplest, but worse UX, and it contradicts C-2. A wrong transcript also hurts clone quality. |

## Decision

Use **Whisper large-v3-turbo through mlx-audio's STT API** (`mlx_audio.stt`), pinned by revision, behind a small
`Transcriber` protocol (`transcribe(wav, sr) -> [(start, end, text)], language`). `FakeTranscriber` serves tests.

`prepare_voice` works like this:
1. If the user gave a transcript, the worker keeps it and still runs ASR to align the window, unless the sample
   is already ≤ `VOICELOOM_CLONE_REF_S`, in which case it uses the full text.
2. Otherwise it unloads any TTS model, loads Whisper, transcribes and unloads Whisper. It then picks the window
   and stores `ref_text`, and saves the full transcript in `voices.transcript` so the UI can show and edit it.

## Consequences

- No new library: the ASR shares mlx-audio and MLX with the engines.
- Preparing a voice costs one model swap, about 1.6 GB on top of the first download, and a few seconds.
- Whisper can hallucinate on silence. The API trims silence and rejects `silent` samples before this step.
  Windows are cut only on segment boundaries with a high speech ratio.
- The user-typed transcript is still honoured, as FR-3 requires. The window text is then taken from ASR
  segments, so it is the text that matches the clipped audio.

## Revisit when

- Clone quality suffers from transcript errors on the owner's samples. Then switch to Parakeet v2 (English) or
  Qwen3-ASR with its aligner.
- A cloning engine that needs no transcript (for example Chatterbox) becomes the default. The ASR then becomes
  optional and is used only for window selection.
- mlx-audio drops or regresses Whisper support.
