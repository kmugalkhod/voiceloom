# Intent: Clone quality + script-aware pacing

Author: Kunal Mugalkhod · Date: 2026-12-10 · Status: accepted · Record: none (follow-up to 2026-12-09-voice-studio-v1, review F-1)

<!-- Status: accepted -> accepted | rejected. Only the product owner changes it. -->

## Problem
Narrations made with a cloned voice don't sound right. The owner measured this on 2026-12-10 with their cloned voice
"Kunal-voice-90s": they ran Whisper over all 202 sentences of a real narration and compared each one with the script.
1. **A stray "A"/"uh" at the start of 30/202 sentences (15%).** Root cause: `prepare_voice` cut the 15 s reference
   window in the middle of a word. The stored ref_text ends in a dangling word ("...It tries an engine from Egypt. A",
   window 70.82–86.44 s, and the next word "A" starts at 86.16 s). Qwen3-TTS carries on from ref_text, so every
   output starts with "A".
2. **Wrong, doubled or dropped words in about 15 sentences** ("and and", "Ten"→"eight", "arbitration"→"arbitrary",
   "court"→"quote", "Or"/"It" dropped). Cause: sampling is too hot (the checkpoint defaults are temperature 0.9 and
   top_p 1.0), and nothing checks the output against the script.
3. **Names are pronounced differently every time** (Dhaka comes out as Taka/Deca/Daha, Farakka as Afraqa, Teesta as
   "T-star").
4. **It sounds like reading, not talking.** Every sentence is synthesised on its own (61 of 202 are 4 words or fewer,
   e.g. "The Ganga.") and joined with one fixed 300 ms pause. The script's "..." pauses are ignored.

The owner has already run the experiment, on the 63 sentences that had errors:

| Variant | Sentences with errors | Stray "A" |
|---|---|---|
| A: current | 58/63 | 28 |
| B: reference cut at a sentence end (ref 70.30–86.06 s, ref_text ends "...from Egypt.") | 11/63 | 0 |
| C: B + bf16 model + temperature 0.6, top_p 0.9, fixed mx.random seed per sentence | 7/63 (about 3–4 real; the rest is Whisper number formatting) | 0 |

D is C plus pacing: the sentences of a script paragraph are grouped into one generate call (at most 300 characters),
"..." becomes a real 0.8 s silence, and paragraphs are separated by 0.9 s of silence. The owner listened and said:
"D opening paced looks good, C also looks good". **D is the target.**

## Proposed outcome
- A cloned voice's reference clip always starts and ends on a sentence boundary, in a silence. Its ref_text is exactly
  the words in the clip. The owner can see that text, play the clip, and pick a different start sentence.
- Existing cloned voices (the owner's in particular) can be prepared again after the upgrade, without uploading the
  sample again.
- Cloning uses the bf16 Qwen3-TTS model, temperature 0.6 / top_p 0.9, a fixed seed per voice and the voice's
  language. All of these are settings, and an ADR records why, with the numbers above.
- Narrations follow the script: sentences in a paragraph are spoken together, "..." becomes a real pause, paragraphs
  get a longer pause, and questions get a slightly longer pause than statements.
- The Studio still lets the owner edit and regenerate parts of a narration, and exports still have usable timings and
  subtitles.

## Affected users and systems
- The owner (single local user) cloning voices and producing long narrations in the Studio.
- Worker: `prepare_voice` (reference selection), `generate_segment` (synthesis unit, sampling, seed).
- Engines: `qwen3tts.py` (model, sampling, seed, lang_code), `whisper.py` (word timestamps).
- Text: `split.py` (paragraphs, "..." pauses, grouping). Export: `export.py` (per-boundary pauses, timings).
- Store: voice metadata (seed, reference window), segment grouping. API + UI: Voices page (reference text, play,
  re-pick, re-prepare) and Studio (groups and pauses).
- Docs: ADR-0001 (or a new ADR), ARCHITECTURE.md configuration table.

## Constraints
- Runs locally on Apple Silicon via mlx-audio (ADR-0003). The bf16 model is already in the local Hugging Face cache and
  must be pinned by revision. The 8-bit model stays available through `VOICELOOM_QWEN3_MODEL`.
- The API never loads models; only the worker does.
- Tests never load real models (fake engine). Real-engine checks stay manual (`pytest -m engine`).
- Existing narrations and voices must keep working after the upgrade (no data loss, schema changes are additive).

## Out of scope
- New TTS or ASR engines, cloud engines, GPU hosting changes.
- Changing the stock (Kokoro) voice path beyond what the shared pacing needs.
- Fine-tuning or training models.

## Success measure
- On the owner's 63-sentence error set, the re-prepared "Kunal-voice-90s" with the new defaults gives no stray "A"
  (0/63) and at most about 7/63 sentences with Whisper differences (variant C's result). Checked by hand with
  `pytest -m engine` or a bench script.
- A re-prepared voice's ref_text ends on a sentence end and matches the clip's words exactly.
- A narration of the owner's script has audible "..." pauses (~0.8 s) and paragraph pauses (~0.9 s), and the owner
  judges its opening as "paced" like variant D.

## Open questions
- ASSUMED: the idea text was cut off after "blank l…" in scope item 3. It is read as "a blank line (paragraph break)
  gives ~900 ms", matching variant D. Any later scope items (4 and on) are not known; the spec treats them as
  follow-ups.
- ASSUMED: spec.md decides how editing and regenerating a sentence inside a group works (the idea asks for this).
- ASSUMED: names (problem 3) are addressed here only as far as the seed and cooler sampling make them consistent. A
  pronunciation list (respellings) is something the spec may include if it is small; otherwise it is a follow-up.
- ASSUMED: "check the output against the script" (problem 2) is a follow-up unless the spec finds it cheap. The owner
  measured C and D with Whisper by hand.
