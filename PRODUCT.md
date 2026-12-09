# Product

<!-- impeccable:product-schema 1 -->

<!-- Written unattended by the designer agent (D-1) from sdlc/changes/2026-12-09-voice-studio-v1/intent.md and spec.md.
     No interview was possible in this run; every inferred fact is marked INFERRED. -->

## Platform

web

## Stack

React 19 + Vite + TypeScript, built to static files and served by the FastAPI backend on 127.0.0.1:7860 (fixed by the architecture, ADR-0001..0007). No component library; tokens come from DESIGN.md.

## Users

- The owner, a single local user on an Apple Silicon MacBook Air, producing narration and voice-overs from their own scripts, sometimes in their own cloned voice.
- Claude (Desktop / Code) as an API client through the MCP server. It never sees the UI, but the generations it creates appear in History.
- INFERRED: sessions are long and focused (writing, listening back, fixing one sentence), often with headphones on, in ordinary indoor light, alongside an editor or a video timeline.

## Product Purpose

Voiceloom is a private, free voice studio that runs on the user's own Mac. Paste a script, pick a stock or cloned voice, and get a narration generated sentence by sentence; fix any one sentence without regenerating the rest; export WAV, MP3, a timings JSON and SRT; keep a history. Success: a stock and a cloned narration made with no paid service, and one bad sentence of a 20+ sentence script fixed in seconds.

## Positioning

The sentence is the unit of work. Hosted studios bill per character and regenerate whole takes; Voiceloom splits the script into sentences, renders each as its own take on local hardware, and lets the user replace exactly one. Nothing leaves the machine: voice samples and audio stay in `~/Library/Application Support/Voiceloom`.

## Operating Context

- Started with `./start.sh`; opens in the default browser. One job at a time in a separate worker; the model unloads when idle and the first use downloads weights once (several GB).
- Worker state is visible and matters: idle, downloading, loading model, generating, offline.
- Generation is slower than real time for cloned voices; the user watches rows fill in live (SSE) and keeps working.
- Exports go to video editors and subtitle tools (SRT, timings JSON).

## Capabilities and Constraints

- Screens: Studio (new script / open generation), Voices (stock + My voices, clone dialog), History.
- Script up to 20,000 characters; speed 0.7-1.3; pause 0-2000 ms (default 300).
- Segment statuses: queued, generating, done, failed. Generation statuses: queued, generating, done, partial, failed, cancelled. Voice statuses: preparing, ready, failed.
- Clone sample: WAV/MP3/M4A/FLAC/OGG/WebM, up to 20 MB, 10-90 s (30-60 s recommended), consent checkbox required. Rejection codes: not_audio, too_short, too_long, silent, clipped, too_large.
- Engines: Kokoro-82M (stock, about 28 English US/UK voices, Apache-2.0), Qwen3-TTS 1.7B Base (cloning, Apache-2.0), Whisper large-v3-turbo (sample transcription, MIT). Licences come from `/api/voices`; the UI never hardcodes them.
- English only in v1. No accounts, no auth, no cloud, no telemetry.

## Brand Commitments

- Name: Voiceloom. No logo exists yet (INFERRED: the designer may draw a wordmark/mark).
- The spec names the ElevenLabs studio as the reference for layout calm: content-first, dark-capable. That is a layout reference, not a visual identity to copy.

## Evidence on Hand

- No real scripts, voices or audio are in the repo. Mockup copy is authored and labelled synthetic; stock voice names follow the Kokoro manifest naming (e.g. Heart, Bella, Michael, Emma, George).
- No benchmarks may be shown in the UI beyond what `/api/health` reports.

## Product Principles

1. The sentence is the unit: every action (play, edit, regenerate, insert, delete) works on one row without touching the others.
2. Show the machine honestly: worker state, queue, model downloads and failures are always visible and in plain words.
3. Private by default: say where things live; never imply a cloud.
4. Listening is the work: playback and the active sentence are always obvious.

## Accessibility & Inclusion

WCAG AA contrast; everything works by keyboard with visible focus; labelled controls; status changes announced through an ARIA live region; playback position and status never conveyed by colour alone (NFR-7).
