# ADR-0008: Clone quality defaults: sentence-bounded reference, bf16 Qwen3-TTS, cooler sampling, per-voice seed

Status: accepted
Date: 2026-12-10 · Change: sdlc/changes/2026-12-10-clone-quality-pacing
Supersedes in part: ADR-0001 (the cloning checkpoint, 8-bit → bf16, and the sampling settings). ADR-0001's choice of
Qwen3-TTS-12Hz-1.7B-Base as the cloning model, and everything about Kokoro, still stand.

## Context

Narrations made with a cloned voice did not sound right. On 2026-12-10 the owner ran Whisper over all 202 sentences
of a real narration made with the cloned voice "Kunal-voice-90s" and compared each one with the script:
- **A stray "A"/"uh" at the start of 30/202 sentences (15%).** `prepare_voice` cut the 15 s reference in the middle
  of a word. The stored `ref_text` ended "...It tries an engine from Egypt. A" (window 70.82–86.44 s; the next word
  "A" starts at 86.16 s). Qwen3-TTS continues from `ref_text`, so every output started with "A".
- **Wrong, doubled or dropped words in about 15 sentences** ("and and", "Ten"→"eight", "arbitration"→"arbitrary",
  "court"→"quote", "Or"/"It" dropped). Sampling ran at the checkpoint defaults (temperature 0.9, top_p 1.0).
- **Names pronounced differently each time** (Dhaka as Taka/Deca/Daha, Farakka as Afraqa, Teesta as "T-star").

The owner then measured variants on the 63 sentences that had errors:

| Variant | What changed | Sentences with errors | Stray "A" |
|---|---|---|---|
| A: current | 8-bit model, checkpoint sampling (0.9 / 1.0), reference cut mid-word | 58/63 | 28 |
| B | A + reference cut at a sentence end (ref 70.30–86.06 s, `ref_text` ends "...from Egypt.") | 11/63 | 0 |
| C | B + **bf16** model + temperature 0.6, top_p 0.9 + a fixed `mx.random` seed per sentence | 7/63 (about 3–4 real; the rest is Whisper number formatting) | 0 |
| D | C + pacing: a paragraph's sentences in one generate call (≤ 300 chars), "..." → 0.8 s silence, 0.9 s between paragraphs | not re-scored (owner listening test: "D opening paced looks good, C also looks good") | not re-scored |

**D is the target.** This ADR covers the reference, model, sampling and seed parts (A→C). The pacing part of D
is ADR-0009.

Constraints: local on Apple Silicon via mlx-audio (ADR-0003); the bf16 weights are already in the local Hugging Face
cache and must be pinned by revision; 8-bit must stay available through `VOICELOOM_QWEN3_MODEL`; the API never loads
a model; tests never load real models; peak RSS < 8 GB on the 16 GB M4 Air.

## Options considered

### Reference window
1. **Whole Whisper segments (today).** Cheap, but Whisper segment ends are not sentence ends, and the trim fallback
   cuts mid-word (variant A). Rejected as the default; kept as the fallback when there are no word timestamps.
2. **Whole sentences from Whisper word timestamps, boundaries in silence gaps (chosen).** The window starts at
   `first.start − min(0.15 s, gap/2)` and ends at `last.end + min(0.20 s, gap/2)`; a boundary counts only in a gap of
   at least 120 ms or at the sample's edge; 12–20 s preferred (target 15 s), else the best 3–30 s run. `ref_text` is
   exactly the words inside. Uses the Whisper model already loaded for `prepare_voice`; no new model. Variant B
   showed this alone removes the stray "A" (28 → 0).
   - Cost: depends on mlx-audio's `word_timestamps` (pinned version, `-m engine` test, fallback picker).
3. **Energy/VAD silence cut, text from segments.** No word alignment, so the text and audio can still disagree at
   the edges, which is the original bug. Rejected.
4. **A forced-alignment model (for example wav2vec2 CTC).** More precise word edges, but a second ASR-class model,
   more memory and a PyTorch dependency against ADR-0003. Rejected; Whisper word times with 120 ms gaps are enough.

### Checkpoint
1. **8-bit (ADR-0001).** About 1.5 GB smaller and somewhat faster on a bandwidth-bound Air; measured worse (part of
   the B → C gain).
2. **bf16 (chosen).** Best measured quality (C), already cached locally, expected peak RSS about 4.5–5 GB (well under
   8 GB). Slower per frame than 8-bit; RTF must still pass ≤ 1.5 on the bench.
3. **6-bit / 4-bit or the 0.6B Base.** Faster and smaller, untested for quality on this voice. Kept as manual
   fallbacks only.

### Sampling
1. **Checkpoint defaults (temperature 0.9, top_p 1.0).** Measured: doubled, swapped and dropped words.
2. **Temperature 0.6, top_p 0.9, top_k 50, repetition_penalty 1.05 (chosen).** The setting measured in C. All four
   are settings, so they can be tuned without a release.
3. **Greedy (temperature 0).** Most deterministic, but autoregressive codec models tend to loop or go flat when
   greedy. Not measured; rejected.

### Seed
1. **Unseeded.** Each call varies, including names (problem 3), and a bad take cannot be reproduced.
2. **One global fixed seed.** Reproducible, but every voice and every Regenerate gives the same draw for the same
   text, so Regenerate would return identical audio.
3. **A seed per voice, offset by take (chosen).** `voices.seed` is random in [0, 2³¹) at clone time (back-filled on
   re-prepare). The worker seeds `mx.random` with `seed + take − 1`: take 1 is reproducible per voice and text,
   Regenerate yields a different take, previews use the seed as is. Consistent sampling helps names come out the
   same way more often; a pronunciation list is a follow-up (F-2).

### lang_code
`lang_code` comes from the voice language (en→english, zh→chinese, ja→japanese, ko→korean, de→german, fr→french,
ru→russian, pt→portuguese, es→spanish, it→italian, region suffix ignored), else `"auto"`. Passing `"auto"` always was
the alternative; an explicit language removes one source of accent and number-reading drift at no cost.

## Decision

- **Reference:** option 2, in the new pure module `voiceloom/voice/reference.py`, with the old segment picker as the
  fallback (`method: "segments"`). `ref.json` v2 records the window, method, sentence indexes and seed;
  `transcript.json` stores the sentence list so the owner can re-pick a start sentence without running Whisper.
  Existing voices are fixed by **re-preparing** (`POST /api/voices/{id}/prepare`) from the stored `sample.wav`;
  no re-upload.
- **Checkpoint:** `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` at revision
  `a6eb4f68e4b056f1215157bb696209bc82a6db48`. `VOICELOOM_QWEN3_REVISION` empty means "the pinned revision for a
  known repo".
- **8-bit fallback:** setting only `VOICELOOM_QWEN3_MODEL=mlx-community/Qwen3-TTS-12Hz-1.7B-Base-8bit` loads it at
  its pinned revision `e7dd0585652209fa0d7783659aad4e8a324de11c`. An unknown repo with no revision loads `main` and
  logs a warning.
- **Sampling:** `VOICELOOM_QWEN3_TEMPERATURE` 0.6, `_TOP_P` 0.9, `_TOP_K` 50, `_REPETITION_PENALTY` 1.05, passed to
  every Qwen3 `generate` call.
- **Seed:** option 3. `TTSEngine.synthesize` gets an optional keyword-only `seed`; Kokoro and the fake engine accept
  it (the fake records it for tests).
- **lang_code** from the voice language as above.

## Consequences

- The stray "A" is removed at its cause, for new voices and for any voice the owner re-prepares. Voices not yet
  re-prepared keep working (v1 `ref.json`, no seed → unseeded) and the UI shows a "prepare again" hint.
- Peak worker RSS rises by about 1.5 GB (to about 4.5–5 GB with Qwen3 loaded). One model at a time still holds.
- Clone RTF rises; the bench (`scripts/bench.py`) must confirm ≤ 1.5 on the M4 Air. The switch back is one env var.
- Take 1 of the same text with the same voice and settings is reproducible, which makes A/B listening and bug
  reports meaningful. Changing any sampling setting changes the audio for the same seed.
- `prepare_voice` no longer loads Qwen3-TTS (the reference check is static), so re-prepare and re-pick are fast.
- First-run download for a fresh machine grows by about 1.5 GB (bf16 instead of 8-bit).
- The quality numbers are the owner's measurements on one voice and one script; AC-17 repeats them with
  `scripts/bench.py --compare` after re-preparing "Kunal-voice-90s".

## Revisit when

- The bench measures clone RTF > 1.5 or peak RSS > 8 GB with bf16 → default to 8-bit, keeping the new reference
  rule and sampling, and re-measure the 63-sentence set.
- AC-17 shows more than about 7/63 sentences with differences, or stray leading words return → re-check the window
  rule (gap threshold, pads) and the sampling values before changing models.
- mlx-audio changes `word_timestamps` or the sampling keyword names → update the adapter; the fallback picker covers
  a transcript with no words meanwhile.
- Names remain inconsistent after seeding → do follow-up F-2 (pronunciation list).
- A newer Qwen3-TTS checkpoint or another cloning model is adopted → re-run the A/B/C comparison on the same set.
