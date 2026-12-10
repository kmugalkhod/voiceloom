# Plan: Clone quality + script-aware pacing

From: spec.md (17a8212) · Status: accepted · Accepted by: Kunal Mugalkhod (YOLO)

<!-- Status: draft -> accepted (engineer; tech lead for higher-risk) -> implemented.
     Keep this file in sync with the code: a deviation updates plan.md in the same commit. -->

Architecture: `sdlc/ARCHITECTURE.md` (approved for this change), ADR-0008 (clone defaults), ADR-0009 (segment = group).

## Files that change
Backend:
- `voiceloom/config.py` — modified: the new settings (FR-9, FR-10, FR-15, CLONE_REF_MIN_S/MAX_S); `qwen3_revision`
  defaults to "" with a `KNOWN_QWEN3_REVISIONS` map and a `resolved_qwen3_revision` property.
- `voiceloom/store/schema.py` — modified: the new columns in `SCHEMA` (`voices.seed`, `segments.brk` with a CHECK,
  `segments.pause_after_ms`) and `migrate(conn)`: `PRAGMA table_info` + `ALTER TABLE … ADD COLUMN`, idempotent, under
  `BEGIN IMMEDIATE`. It is called from `apply_schema`.
- `voiceloom/store/sqlite.py` — modified: `insert_generation` takes pieces (text, brk, pause_after_ms) as well as plain
  strings; `insert_segment` takes `brk` and `pause_after_ms`; `insert_voice` and `update_voice` accept `seed`.
- `voiceloom/engines/base.py` — modified: `TranscriptWord`, `TranscriptSegment.words: tuple[TranscriptWord, ...] = ()`,
  `TTSEngine.synthesize(..., seed: int | None = None)`.
- `voiceloom/engines/whisper.py` — modified: `transcribe(audio, language, *, words=False)` passes
  `word_timestamps=True` and maps `s["words"]` to `TranscriptWord`.
- `voiceloom/engines/qwen3tts.py` — modified: the revision from settings, sampling kwargs, `mx.random.seed`, the
  `LANG_CODES` map, `seed` kwarg. `prepare_voice` (engine) checks the length with `sf.info` only and never loads.
- `voiceloom/engines/kokoro.py`, `voiceloom/engines/fake.py` — modified: accept `seed`. The fake engine records
  `last_seed`/`seeds`, and the fake transcriber returns synthetic words when asked.
- `voiceloom/voice/__init__.py`, `voiceloom/voice/reference.py` — new: `sentences_from_words`, `pick_window(sentences,
  audio, sr, *, target, min_s, max_s, hard_max)`, `window_from(sentences, start_index, …)` and `Sentence`/`Window`
  dataclasses. Pure numpy, with no model imports.
- `voiceloom/worker/handlers.py` — modified:
  - `prepare_voice`: word transcription, `transcript.json`, `start_sentence` payload, the segment fallback, ref.json
    v2, the seed fill. The engine `prepare_voice` no longer goes through `manager.tts()` (ARCHITECTURE: no TTS load);
    a static length check is used instead.
  - `generate_segment`: `seed + take − 1`.
  - `preview_voice`: the voice seed.
- `voiceloom/text/split.py` — modified: `Piece`, `BOUNDARY_KINDS`, `split_script(text, max_chars)`. `split_text` is
  unchanged.
- `voiceloom/text/pacing.py` — new: `pause_for(brk, settings, pause_ms=None)` and `boundary_of(text)`
  (question/sentence).
- `voiceloom/services/generations.py` — modified: create uses `split_script`, stores `settings.pacing="script"`, and
  computes pauses; `segment_out` adds `brk` and `pause_after_ms`; `clean_settings` keeps `pause_ms` (0–2000).
- `voiceloom/services/segments.py` — modified: the edit and insert boundary rules (FR-18).
- `voiceloom/services/voices.py` — modified:
  - the seed at clone time (`secrets.randbelow(2**31)`)
  - `prepare_again` (409 `voice_busy` while preparing, 409 `no_sample`), which deletes `transcript.json`
  - `get_reference`, `set_reference_start`, `reference_audio_key`
  - `voice_out` adds `ref_text` and `reference_outdated`
- `voiceloom/api/routes_voices.py` — modified: the 4 endpoints. Ids are validated as ULIDs; reference audio is
  served with `Cache-Control: no-store`.
- `voiceloom/audio/export.py` — modified:
  - `concatenate(clips, sr, pauses: int | Sequence[int])`
  - `sentence_spans(audio, span, sentences)` with a quietest-frame snap
  - timings `sentences` + `pause_after_ms`
  - SRT per sentence
  - the hash includes the pauses
  - `EXPORT_FORMAT_VERSION = 3`
- `voiceloom/services/exports.py` — modified if it builds pauses (pass per-segment pauses).
- `scripts/bench.py` — modified: `--compare <script.txt>` with a voice id. It transcribes each segment take with
  Whisper and prints the word differences against the script, plus the count of leading stray "A"/"uh" (NFR-1,
  AC-17). Manual only.

Frontend:
- `frontend/src/api/types.ts`, `client.ts` — modified: segment `brk`/`pause_after_ms`, voice `ref_text`/
  `reference_outdated`, `Reference` type, `prepareVoice`, `getReference`, `setReferenceStart`, `referenceAudioUrl`.
- `frontend/src/components/ReferencePanel.tsx` (+ test) — new: the reference text, length/range, play, the start
  sentence list with a confirm, and Prepare again.
- `frontend/src/components/VoiceCard.tsx` (+ test) — modified: hosts the ReferencePanel and the outdated hint.
- `frontend/src/components/SegmentList.tsx`, `SegmentRow.tsx` (+ test) — modified: the pause marker between rows and
  "Part n of N".
- `frontend/src/components/NarrationPlayer.tsx` (+ test) — modified: per-segment pauses (fallback `pauseMs`).
- `frontend/src/pages/StudioPage.tsx` (+ test) — modified: "Sentence pause" with a 350 default; `pause_ms` is sent only
  when the slider was moved.
- `frontend/src/styles/app.css` — modified: the marker and panel styles with existing tokens only.

Docs:
- `CLAUDE.md` — one line: after upgrading, re-prepare cloned voices (Voices → Reference → Prepare again).
- `sdlc/ARCHITECTURE.md`, ADR-0008/0009 — already written. They are updated only if the build deviates.

Tests (new and extended): `tests/test_reference.py` (new), `tests/test_split_script.py` (new),
`tests/test_pacing.py` (new), `tests/test_migration.py` (new), `tests/test_qwen3_args.py` (new, stubbed mlx),
`tests/test_worker.py`, `tests/test_api_voices.py`, `tests/test_api_generations.py`, `tests/test_api_segments.py`,
`tests/test_export.py`, `tests/test_store.py`, `tests/engines/` (an engine-marked bf16 case), and the frontend tests
above.

## Dependencies
None. mlx-audio is already pinned in `pyproject.toml` (`engines` extra) and has `word_timestamps` and the sampling
kwargs. Its version is checked in step 3; if the pin predates them, bump it (the constraint goes in pyproject.toml,
recorded under Deviations).

## Order of work
Each step leaves `python3 .sdlc/bin/sdlc.py verify` green. Steps 2–5 are independent once step 1 is in.
1. **Foundation** (S-1): settings in `config.py`; schema columns + `migrate()` + `tests/test_migration.py` (AC-16);
   store signatures (`seed`, `brk`, `pause_after_ms`); `TranscriptWord`; `synthesize(seed=)` in the protocol and in
   the fake and Kokoro engines; the fake transcriber's words.
2. **Reference selection** (S-2, backend):
   - `voice/reference.py` + `tests/test_reference.py` (AC-1, AC-2, AC-5 logic)
   - `whisper.py` words
   - `prepare_voice` rewrite (transcript.json, start_sentence, fallback AC-3, seed fill, no TTS load)
   - `tests/test_worker.py` cases
3. **Engine defaults** (S-3): `qwen3tts.py` sampling, seed, lang_code and revision resolution;
   `tests/test_qwen3_args.py` with a stubbed `mlx_audio`/`mx` module (AC-7, AC-8); the worker's `seed + take − 1` and
   the preview seed; the `-m engine` bf16 case.
4. **Pacing core** (S-4, backend):
   - `split_script` + `tests/test_split_script.py` (AC-9, AC-10)
   - `text/pacing.py` + tests
   - generations create with pieces and pauses; segments edit/insert rules (AC-13)
   - the segment shape
5. **Exports** (S-5): per-joint pauses, sentence spans, timings and SRT, hash, version 3 (AC-11, AC-12).
6. **Voice reference API** (S-6, after 2): the services and routes for prepare/reference/audio; `voice_out` fields;
   `tests/test_api_voices.py` (AC-4, AC-5, AC-6, 404/409/422 cases).
7. **Design D-1** (designer): the mockup for the Reference panel, the outdated hint, the Studio pause markers and the
   slider label, following DESIGN.md.
8. **Frontend Voices** (S-7, after 6 + D-1): types/client, ReferencePanel, VoiceCard (AC-15).
9. **Frontend Studio** (S-8, after 4 + D-1): markers, "Part n of N", NarrationPlayer per-segment pauses, slider
   (AC-14).
10. **Tools and docs** (S-9): `scripts/bench.py --compare`, the CLAUDE.md line, the ARCHITECTURE/ADR touch-ups if
    the build deviated.

## Tests that prove it
| AC | Test |
|---|---|
| AC-1 | `test_reference.py::test_dangling_word_excluded` (the Egypt/“A” fixture with synthetic word times) |
| AC-2 | `test_reference.py::test_window_on_sentence_boundaries_in_gaps`, `::test_prefers_12_to_20s` |
| AC-3 | `test_worker.py::test_prepare_voice_falls_back_without_words` |
| AC-4 | `test_api_voices.py::test_prepare_again_legacy_voice` (ref.json without `method` → re-prepared, seed set, generations intact) |
| AC-5 | `test_api_voices.py::test_set_reference_start_reuses_transcript` (the fake transcriber call count is unchanged) |
| AC-6 | `test_api_voices.py::test_reference_audio_length`, `::test_reference_stock_404`, `::test_reference_not_ready_409` |
| AC-7 | `test_qwen3_args.py::test_default_bf16_revision`, `::test_8bit_model_gets_its_pin` |
| AC-8 | `test_qwen3_args.py::test_sampling_lang_and_seed`, `test_worker.py::test_seed_plus_take` |
| AC-9, AC-10 | `test_split_script.py` |
| AC-11 | `test_export.py::test_script_paced_export_pauses_and_srt_cues` |
| AC-12 | `test_export.py::test_legacy_generation_uniform_pause` (same audio as before) |
| AC-13 | `test_api_segments.py::test_edit_recomputes_question_pause`, `::test_edit_keeps_paragraph_pause` |
| AC-14 | `StudioPage.test.tsx`, `SegmentList`/`SegmentRow` tests, `NarrationPlayer.test.tsx` (per-segment pause) |
| AC-15 | `ReferencePanel.test.tsx`, `VoiceCard.test.tsx` (outdated hint) |
| AC-16 | `test_migration.py` (the v1 DDL fixture, migrate twice, rows intact) |
| AC-17 | manual: `pytest -m engine` and `scripts/bench.py --compare` on the owner's Mac |

## Risks
- **Riskiest step: the migration on the owner's real library (step 1).** Mitigation:
  - additive `ADD COLUMN` only, behind `PRAGMA table_info`
  - a test against the exact v1 DDL
  - no backfill or rewrite of rows
  - CHECK constraints only in the fresh DDL
- **Behaviour change for exports and the player** of old generations. Mitigation: NULL `pause_after_ms` means legacy;
  AC-12 compares the audio.
- **The mlx-audio word-timestamp output shape** (`s["words"]` items with `word`/`start`/`end`). Mitigation: a
  defensive mapping, the fallback picker (AC-3), and the engine-marked test.
- **SRT sub-timing estimates.** Mitigation: the ordering and containment tests; the timings JSON keeps exact segment
  spans.
- **Frontend legacy rendering.** Mitigation: null `brk` renders exactly as today (existing tests stay green).
- **What else could break:**
  - the MCP tools that read segment shapes, which only gain fields
  - `scripts/seed.py`, which inserts segments as plain strings; that must keep working, because the store accepts
    both
  - the `test_qa_s3_reference_window.py` expectations for the old picker, which stays as the fallback

## Alternatives considered
- **Per-sentence rows with group synthesis and Whisper alignment** — rejected (ADR-0009): it loads a second model
  during generation and adds a failure mode.
- **Re-splitting old generations on upgrade** — rejected: it rewrites user data, and History can regenerate.
- **Storing the sentence list in SQLite** — rejected: it is per-voice blob data that only the worker and one endpoint
  read, so a blob (`transcript.json`) matches ref.json.
- **One fixed seed for every take** — rejected: Regenerate would return identical audio.
- **A second ADR-0001 edit instead of ADR-0008** — rejected: the measured evidence deserves its own record.

## Verification target
- `python3 .sdlc/bin/sdlc.py verify` green (setup, build, pytest, vitest, ruff, eslint).
- `GET /api/voices/{id}/reference` returns the FR-7 shape. `POST /api/voices/{id}/prepare` returns 202 with status
  `preparing`.
- A script-paced export of the AC-9 script has joints of 350/900/800 ms (±1 sample) and 6 SRT cues.
- The Studio and Voices pages match the approved D-1 mockup at 1280 px and 390 px.
- Manual on the owner's Mac (AC-17): `pytest -m engine` passes; bench `--compare` shows 0 stray "A".

## Deviations
<!-- Appended during build: date — what changed vs the plan — why. -->
- 2026-12-10 — Review fix (Important, bugs): a re-pick whose window is shorter than `REF_MIN_S` (a short last sentence the window cannot extend past) now raises `RepickError` in `prepare_voice` before `ref.wav` is written, so a ready voice keeps its old reference and stays ready (FR-6 intent). Test: `tests/test_worker.py::test_repick_of_a_short_last_sentence_keeps_a_ready_voice`.
