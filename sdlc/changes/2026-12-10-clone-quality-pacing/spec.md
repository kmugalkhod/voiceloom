# Spec: Clone quality + script-aware pacing

From: intent.md (6d19e4e) · Status: accepted · Record: none
Skills applied: none found for this repo (no project policy skills). REVIEW.md, DESIGN.md, CLAUDE.md conventions and
ADR-0001…0007 apply as constraints.

## Summary
Three things, matching the owner's approved variant D:
1. **Reference selection.** `prepare_voice` uses Whisper word timestamps. The window starts and ends on a sentence
   boundary, in a silence gap, and ref_text is exactly the words inside it. The owner can see the reference, play it,
   pick a different start sentence, and prepare an existing voice again.
2. **Cloning defaults.** Default model Qwen3-TTS 1.7B Base **bf16**, pinned by revision. Temperature 0.6 and top_p 0.9
   (top_k 50, repetition_penalty 1.05), all as settings. A seed stored with each voice. lang_code comes from the voice's
   language. A new ADR-0008 records the measured numbers.
3. **Script-aware pacing.** A segment (the unit the Studio shows, the worker synthesises and the exports time) becomes a
   **group of consecutive sentences from one script line/paragraph**, packed up to 300 characters, and cut at every
   "..."/"…". Each segment stores the pause that follows it: about 350 ms after a sentence, 450 ms after a question,
   800 ms after an ellipsis and 900 ms at a paragraph break. Exports and the Studio player use those pauses. SRT
   subtitles stay one cue per sentence.

## Functional requirements

### Reference selection (worker prepare_voice)
- **FR-1** `WhisperTranscriber.transcribe(..., words=True)` returns word-level timestamps (mlx-audio Whisper
  `word_timestamps=True`). Each `TranscriptSegment` carries an optional `words` list of `(start_s, end_s, text)`.
  Calls without `words=True` behave as today.
- **FR-2** `prepare_voice` builds **sentences** from the words. A sentence ends on a word that ends in `.`, `!`, `?` or
  `…`/`...`, plus any closing quote or bracket. A candidate window is a run of one or more whole consecutive sentences.
  - Its start lies in the silence before its first word: `first.start − min(0.15 s, gap_before / 2)`.
  - Its end lies in the silence after its last word: `last.end + min(0.20 s, gap_after / 2)`.
  - A boundary counts as being "in a silence" only if the gap to the neighbouring word is at least 120 ms, or it is
    the start or end of the sample.
  - `ref_text` is the run's words joined with single spaces. Nothing outside the window is added.
- **FR-3** Window choice: prefer windows of 12–20 s (`VOICELOOM_CLONE_REF_MIN_S` = 12, `VOICELOOM_CLONE_REF_MAX_S` = 20,
  target `VOICELOOM_CLONE_REF_S` = 15).
  - The score rewards closeness to the target and a high speech ratio: the summed word durations divided by the
    window length. It penalises uneven loudness.
  - The window never ends on a partial sentence.
  - If no 12–20 s run exists, take the best whole-sentence run of 3–30 s, preferring the one closest to the range.
  - If no whole-sentence run of 3–30 s exists, or Whisper returned no words, fall back to today's segment-based
    `pick_reference_window`, and record `"method": "segments"` in ref.json.
- **FR-4** `ref.json` stores `ref_text`, `language`, `start_s`, `end_s`, `method` (`"sentences"` or `"segments"`),
  `start_sentence` and `end_sentence` (indexes into the sentence list), and `seed`.
  `voices/{id}/transcript.json` stores the sample's sentence list (`index`, `start_s`, `end_s`, `text`) so the
  reference can be picked again without running Whisper.
- **FR-5** **Re-prepare.** `POST /api/voices/{id}/prepare` queues a `prepare_voice` job for a ready or failed cloned
  voice. The job transcribes the stored sample again with word timestamps and picks the window automatically. The
  voice goes to `preparing`, then to `ready` or `failed`. A voice with no stored sample answers 409 `no_sample`.
- **FR-6** **Re-pick.** `POST /api/voices/{id}/reference` with `{"start_sentence": i}` queues a `prepare_voice` job that
  starts the window at sentence i. It extends over whole sentences towards 15 s without going past 20 s; a single
  sentence longer than 20 s is taken whole if it is at most 30 s.
  - The job reuses `transcript.json`. If that file is missing, it transcribes first.
  - An index out of range answers 422.
  - The answer is the voice, with status `preparing`.
- **FR-7** `GET /api/voices/{id}/reference` returns `{ref_text, start_s, end_s, method, start_sentence, end_sentence,
  sentences: [{index, start_s, end_s, text}] | null}`. `GET /api/voices/{id}/reference/audio` returns `ref.wav`
  (audio/wav). Both answer 404 for stock, deleted or unknown voices, and 409 while the voice is not ready.
- **FR-8** Voices page (UI): a ready cloned voice card has a **Reference** panel. It shows the reference text, its
  length and its time range in the sample, and a play button for the reference clip. It has a "Choose start sentence"
  list (the sentences, with timestamps) that calls FR-6, and a **Prepare again** action that calls FR-5. A voice
  whose ref.json has no `method` (prepared before this change) shows a "Prepared with an older version — prepare
  again for better quality" hint.

### Cloning engine defaults
- **FR-9** The default `VOICELOOM_QWEN3_MODEL` is `mlx-community/Qwen3-TTS-12Hz-1.7B-Base-bf16` at revision
  `a6eb4f68e4b056f1215157bb696209bc82a6db48`.
  - `VOICELOOM_QWEN3_REVISION` defaults to empty, meaning "the pinned revision for a known model". Known models are the
    bf16 repo above and the 8-bit repo at `e7dd0585652209fa0d7783659aad4e8a324de11c`.
  - For an unknown model with no revision set, the worker loads `main` and logs a warning.
  - Setting the 8-bit model through `VOICELOOM_QWEN3_MODEL` alone works, without a revision.
- **FR-10** Sampling settings are passed to every Qwen3 `generate` call: `VOICELOOM_QWEN3_TEMPERATURE` = 0.6,
  `VOICELOOM_QWEN3_TOP_P` = 0.9, `VOICELOOM_QWEN3_TOP_K` = 50, `VOICELOOM_QWEN3_REPETITION_PENALTY` = 1.05.
- **FR-11** **Seed.** Every cloned voice has an integer `seed` (0 ≤ seed < 2³¹), stored on the voice row. It is
  generated at clone time, and assigned on re-prepare when it is missing. Before each synthesis the worker seeds
  mx.random with `seed + (take − 1)`, where take is the take being made: take 1 is the voice's own seed, and Regenerate
  gives a different take. Preview uses the seed as is. The `TTSEngine.synthesize` protocol gets an optional
  keyword-only `seed: int | None`; Kokoro and the fake engine accept and ignore it, apart from the fake engine
  recording it for tests.
- **FR-12** `lang_code` comes from the voice language: en→english, zh→chinese, ja→japanese, ko→korean, de→german,
  fr→french, ru→russian, pt→portuguese, es→spanish, it→italian. Anything else falls back to `"auto"`. Region suffixes
  are ignored (`en-GB`→english).
- **FR-13** New ADR `sdlc/adr/0008-clone-quality-defaults.md` (Status: accepted after the architecture gate) records:
  - the measured A/B/C table and variant D
  - the reference-window rule, the model, sampling and seed decisions
  - the 8-bit fallback

  ADR-0001 gets a "Superseded in part by ADR-0008 (cloning checkpoint and sampling)" line. ARCHITECTURE.md's
  Configuration table lists every new setting.

### Script-aware pacing
- **FR-14** New splitter `split_script(text, max_chars) -> list[Piece]`, where `Piece = (text, brk)` and `brk` is one
  of `sentence`, `question`, `ellipsis`, `clause`, `line`, `paragraph` or `end`. `brk` describes the boundary after the
  piece.
  - Sentences are found with the existing rules in `split.py`, unchanged.
  - A blank line (one or more empty lines) is a **paragraph** break.
  - A single line break is a **line** break.
  - An ellipsis (`...` or `…`) followed by whitespace always ends the piece, even before a lowercase word. That
    boundary is `ellipsis`.
  - Consecutive sentences of the same line are packed greedily into one piece while they fit `max_chars`. The boundary
    after a packed piece takes the kind of its last sentence: `question` if it ends in `?`, otherwise `sentence`.
  - A sentence longer than `max_chars` is split as today; the cuts inside it are `clause`.
  - The last piece is `end`.
  - `split_text` stays as it is, for existing callers and tests.
- **FR-15** Pause per boundary, in ms, as settings:
  - `sentence` and `line`: `VOICELOOM_PAUSE_SENTENCE_MS` = 350
  - `question`: `VOICELOOM_PAUSE_QUESTION_MS` = 450
  - `ellipsis`: `VOICELOOM_PAUSE_ELLIPSIS_MS` = 800
  - `paragraph`: `VOICELOOM_PAUSE_PARAGRAPH_MS` = 900
  - `clause`: `VOICELOOM_PAUSE_CLAUSE_MS` = 150
  - `end`: 0

  When a generation's `settings.pause_ms` is given, it replaces the sentence/line pause, and the question pause
  becomes `pause_ms + 100`. Ellipsis, paragraph and clause pauses keep their settings.
- **FR-16** New generations store `settings.pacing = "script"`. Each segment row stores `brk` and `pause_after_ms`,
  both fixed when the segment is created. Generations created before this change have NULL in both columns and keep
  today's behaviour: one segment per sentence and the uniform `pause_ms` (default 300). They are not re-split.
- **FR-17** One segment = one synthesis unit = one `generate_segment` job (unchanged machinery: rev, take, cancel,
  stale discard). Its text is the whole group and is sent to the engine as written, "..." included.
- **FR-18** **Editing and regenerating a group (Studio).**
  - A Studio row is a segment, that is, a group of up to 300 characters.
  - **Edit** replaces the whole group's text. It is validated as today (non-empty, at most 300 characters) and
    regenerates only that group.
  - After an edit, a `sentence` or `question` boundary is recomputed from the new text's last character, and so is its
    pause. `ellipsis`, `paragraph`, `line`, `clause` and `end` are kept.
  - **Regenerate** makes a new take of the group (seed + take, FR-11).
  - **Insert** adds a new group after a row. Its boundary is derived from its text's ending (`question` or
    `sentence`), and the boundary of the row before it is unchanged.
  - **Delete** removes the group. The pause after the row before it stays as it was.
  - Edited text is not re-split. Typing "..." in the middle of a group does not create a new pause.
- **FR-19** **Exports.** `concatenate` takes one pause per joint: `pause_after_ms` of the segment before it, or the
  generation's `pause_ms` for legacy segments.
  - The timings JSON keeps one entry per segment (`index`, `text`, `start`, `end`) and adds `pause_after_ms` and
    `sentences: [{text, start, end}]`.
  - The SRT has **one cue per sentence**.
  - Sentence times inside a segment are estimated. The segment's audio span is split in proportion to the characters
    in each sentence. Each inner cut is moved to the quietest 20 ms frame within ±300 ms of the estimate, and must
    stay inside the span and in order.
  - `segments_hash` includes each segment's `pause_after_ms`, and `EXPORT_FORMAT_VERSION` becomes 3.
- **FR-20** **Studio.**
  - The NarrationPlayer waits each segment's own `pause_after_ms` (legacy: `pause_ms`) before the next one.
  - The segment list shows a small pause marker between rows, with the length and a symbol: `¶` paragraph, `…`
    ellipsis, `?` question, none for sentence/line.
  - The Settings "Pause" slider is labelled "Sentence pause". It defaults to 350 ms for new generations and sets FR-15's
    `pause_ms`.
  - The API's segment shape adds `brk` and `pause_after_ms`, which are null for legacy segments.
  - The Studio row label "Sentence n of N" becomes "Part n of N" for script-paced generations.
- **FR-21** The MCP server (ADR-0007) needs no new tools. Its generate and get tools pass through the new segment
  fields unchanged.

## Non-functional requirements
- **NFR-1** Tests never load real models (fake engine and synthetic word timestamps). Real-engine checks stay manual:
  a `pytest -m engine` case covers bf16 loading, sampling arguments and the seed. `scripts/bench.py` gains a
  `--compare <script>` option that prints the per-segment Whisper differences, so the owner can repeat the
  measurement.
- **NFR-2** Peak RSS with bf16 on a 16 GB M4 Air is expected to be about 4.5–5 GB (the bf16 weights are about 1.5 GB more than 8-bit). The owner confirms it with
  `scripts/bench.py` (AC-17). The worker
  still runs one model at a time.
- **NFR-3** Schema changes are additive: `voices.seed INTEGER`, `segments.brk TEXT` and `segments.pause_after_ms
  INTEGER`, added with `ALTER TABLE … ADD COLUMN` when missing, at startup and idempotently. Existing databases open
  and keep working, with no data loss.
- **NFR-4** Paths in ref.json and transcript.json are never sent to the client. The new endpoints follow the existing
  loopback, Origin and validation rules (ADR/Security section). Voice ids are validated as ULIDs.
- **NFR-5** A re-prepare of a 90 s sample takes at most 30 s on the target Mac (Whisper turbo plus the cut). A re-pick
  without Whisper takes at most 3 s.

## Design
### Components and changes
- `engines/whisper.py`: a `words` option; `TranscriptSegment.words` (`engines/base.py`, a new `TranscriptWord`
  dataclass).
- `voice/reference.py` (new, pure and testable): sentences from words, candidate windows, scoring, the pick from a
  given start sentence. `worker/handlers.py` calls it. The old `pick_reference_window` stays as the fallback.
- `worker/handlers.py`:
  - `prepare_voice` handles payload `{voice_id, start_sentence?}`, writes `transcript.json`, and sets the seed.
  - `generate_segment` passes `seed` to `synthesize`. `preview_voice` passes the seed too.
- `engines/qwen3tts.py`: sampling kwargs from settings, `mx.random.seed(seed)` before generate, lang_code mapping.
  Revision resolution lives in `config.py`.
- `text/split.py`: `split_script`, `Piece`, `BOUNDARY_KINDS`.
- `services/generations.py`: create uses `split_script` and pause settings, and stores `brk` and `pause_after_ms`.
- `services/segments.py`: edit and insert boundary rules (FR-18).
- `services/voices.py` and `api/routes_voices.py`: prepare, reference (get and set), reference audio.
- `store/schema.py` and the sqlite store: the new columns, an additive migration, and a seed at voice insert.
- `audio/export.py`: per-joint pauses, sentence sub-timings, SRT per sentence, version 3.
- Frontend: `api/types.ts` and `client.ts`, `VoiceCard` (Reference panel), a new `ReferencePanel` component,
  `SegmentList` and `SegmentRow` (pause marker, "Part"), `NarrationPlayer` (per-segment pause), and `StudioPage`
  (slider label and default).
- Docs: ADR-0008, the ADR-0001 note, ARCHITECTURE.md (configuration, data, the flows for cloning and generating), and
  the CLAUDE.md line on re-preparing voices.

### Data and interfaces
- `voices.seed INTEGER NULL`. `segments.brk TEXT NULL`, with a CHECK in the new schema only (existing DBs get the
  column without a CHECK). `segments.pause_after_ms INTEGER NULL`.
- `ref.json`:
  `{"ref_text", "language", "start_s", "end_s", "method", "start_sentence", "end_sentence", "seed", "version": 2}`.
- `transcript.json`: `{"sentences": [{"index", "start_s", "end_s", "text"}], "language"}`.
- New REST endpoints:
  - `POST /api/voices/{id}/prepare` → 202 voice
  - `GET /api/voices/{id}/reference` → 200 (FR-7)
  - `POST /api/voices/{id}/reference` with body `{"start_sentence": int}` → 202 voice
  - `GET /api/voices/{id}/reference/audio` → audio/wav
- The segment shape adds `brk` and `pause_after_ms`. The generation `settings` may hold `pacing` and `pause_ms`. The
  voice shape adds `ref_text` (already stored on the row) and `reference_outdated: bool` (true when ref.json has no
  `method`).
- Job payload `prepare_voice`: `{voice_id, start_sentence?: int}`.
- SSE: segment events already carry the segment shape, so the new fields go through.

### UX
- Voices page, cloned voice card: a "Reference" disclosure holds:
  - a short quote of `ref_text`, and "15.8 s · from 1:10.3 to 1:26.1"
  - a play/stop button for the reference audio
  - "Choose start sentence" (a scrollable list of the sample's sentences, each with a timestamp, with the current one
    marked; choosing one asks "Use this reference? The voice is prepared again (a few seconds)")
  - "Prepare again"

  While the voice is preparing, the card shows the existing `preparing` state. When `reference_outdated` is set, it
  shows an info line with a "Prepare again" button.
- Studio:
  - Rows are groups. Between rows there is a quiet marker (e.g. `¶ 0.9 s`) in the muted text style from DESIGN.md.
  - The Settings slider reads "Sentence pause 350 ms".
  - Legacy generations look as they do today.
- The design follows the existing DESIGN.md (brownfield). The designer task produces the mockup for the Reference
  panel and the pause markers.

## Acceptance criteria
- **AC-1 (FR-1, FR-2, FR-4)** Given synthetic words where the 15 s point falls in the middle of the word "A" of a new
  sentence ("…from Egypt." ends at 86.06 s, "A" starts at 86.16 s), when the reference is picked, then the window ends
  between 86.06 and 86.16 s, ref_text ends with "from Egypt.", and no word outside the window is in ref_text.
- **AC-2 (FR-2, FR-3)** Given a sample whose sentences make 12–20 s runs possible, then the chosen window is 12–20 s,
  starts at a sentence start, ends at a sentence end, and both boundaries are in gaps of at least 120 ms (or at the
  sample's edges).
- **AC-3 (FR-3)** Given a transcript with no words (fallback), then prepare_voice still succeeds with the
  segment-based picker and ref.json has `method: "segments"`.
- **AC-4 (FR-5)** Given a ready cloned voice prepared before this change, when the owner calls prepare, then it goes
  `preparing` → `ready`, ref.json gains `method`, `transcript.json` exists and the voice has a seed. The same voice id
  and name are kept, and the old generations still open.
- **AC-5 (FR-6, FR-7)** Given a prepared voice, when the owner picks start sentence 3, then the new window starts at
  sentence 3, is at most 20 s (or one sentence of at most 30 s), Whisper is not called again, and GET reference shows
  start_sentence 3.
- **AC-6 (FR-7)** GET reference/audio returns a WAV whose length equals end_s − start_s (±1 frame). Stock voice ids
  get 404.
- **AC-7 (FR-9)** With no env set, the Qwen3 engine loads `…-1.7B-Base-bf16` at revision `a6eb4f6…`. With
  `VOICELOOM_QWEN3_MODEL=…-Base-8bit` and no revision, it loads 8-bit at `e7dd058…`.
- **AC-8 (FR-10, FR-11, FR-12)** Given a stubbed mlx-audio model, a synthesize call passes temperature 0.6, top_p 0.9,
  top_k 50, repetition_penalty 1.05 and lang_code "english" for an `en` voice, and seeds mx.random with the voice's
  seed for take 1 and with seed+1 for take 2.
- **AC-9 (FR-14)** Given the script "The Ganga. It flows east.\nWhy?\n\nIt waits... and then it floods. Done.", then the
  pieces are:
  1. "The Ganga. It flows east." (line)
  2. "Why?" (paragraph)
  3. "It waits..." (ellipsis)
  4. "and then it floods. Done." (end)
- **AC-10 (FR-14)** A paragraph of short sentences totalling more than 300 characters gives several pieces, each at most
  300 characters, with no sentence split across them unless the sentence alone is longer than 300 characters.
- **AC-11 (FR-15, FR-16, FR-19)** Given a script-paced generation of AC-9 with every segment done, when exported, then
  the WAV joints carry 350, 900 and 800 ms of silence, the timings JSON has 4 entries with `pause_after_ms`, and the
  SRT has one cue per sentence (6 cues) in time order, each inside its segment's span.
- **AC-12 (FR-16)** Given a generation created before this change (NULL `brk`), then export and the Studio player use
  the uniform `pause_ms` exactly as before. Its WAV and timings match a build made with version 2, apart from the hash.
- **AC-13 (FR-18)** Editing a group that ended in "." to end in "?" changes its pause to the question pause. Editing a
  group whose boundary is `paragraph` keeps 900 ms. Regenerate bumps the take and seeds with seed+take−1.
- **AC-14 (FR-20)** In the Studio, a script-paced generation shows pause markers between rows (`¶ 0.9 s` after a
  paragraph) and plays with per-row pauses. The slider is labelled "Sentence pause".
- **AC-15 (FR-8)** On the Voices page, a ready cloned voice shows its reference text, plays its reference clip, lists
  its sentences, and choosing one triggers a re-pick. An old voice shows the "Prepare again" hint.
- **AC-16 (NFR-3)** A database created with the voice-studio-v1 schema opens with the new code: the columns are added,
  existing rows are intact, and running the migration twice is harmless.
- **AC-17 (NFR-1, manual)** On the owner's Mac, after re-preparing "Kunal-voice-90s", `scripts/bench.py --compare` on
  the 63-sentence set shows 0 stray leading "A" and about 7/63 or fewer sentences with differences.

## Open questions carried from intent.md
- Truncated idea text ("blank l…") → read as "a blank line gives a paragraph pause of ~900 ms" (FR-14, FR-15). Any
  further scope items the owner had in mind are follow-ups (owner: Kunal).
- Editing a group → decided in FR-18.
- Names (problem 3) → the seed and cooler sampling only. A pronunciation list (respellings applied before synthesis)
  is follow-up **F-2** (owner: Kunal).
- Checking the output against the script (problem 2) → follow-up **F-3**: an optional Whisper check after each segment
  that flags mismatches (owner: Kunal). This change gives the owner the bench `--compare` tool to measure by hand.

## Flagged concerns
- [~] ASSUMED: a Studio row becomes a group (up to 300 characters), not a sentence. Keeping per-sentence rows while
  synthesising groups would need alignment (Whisper) to cut the group audio per sentence. That would load a second
  model during generation and add a failure mode. With the group as the row, edit, regenerate, cancel and take all
  keep their proven machinery. Per-sentence subtitles survive through estimated sentence timings (FR-19).
- [~] ASSUMED: a single line break is a group boundary with the sentence pause, and only a blank line is a paragraph
  (900 ms). This respects the writer's line breaks; scripts written one sentence per line will not be grouped.
- [~] ASSUMED: text is sent to the engine as written, "..." included. Variant D was approved with this split. Whether
  D kept the dots is not recorded; it is easy to change in `qwen3tts.synthesize` if the owner hears a trailing
  hesitation.
- [~] ASSUMED: regenerating uses seed + take − 1, so a new take differs. A fixed seed per voice with the same text
  would otherwise make Regenerate return the same audio.
- [~] ASSUMED: re-prepare and re-pick make the voice `preparing` for a few seconds, and generations queued in that time
  fail with "not ready" as they do today. The owner runs this once after the upgrade.
- [~] ASSUMED: generations from before the upgrade are not re-split or re-paced (FR-16). To get the new pacing, the
  owner generates again from the same script, which History allows.
- [~] ASSUMED: Kokoro stock voices get the same script pacing. Grouping helps their prosody too, and they ignore the
  seed.

## Risks
- **Sentence sub-timing estimates** may be off by a few hundred ms for SRT cues inside a group. Mitigation: the
  quietest-frame snap and AC-11's ordering and containment checks. Whisper alignment is a later option.
- **bf16 memory** is about 1.5 GB more than 8-bit. Mitigation: 8-bit stays one env var away (FR-9), and the worker
  still unloads models when idle.
- **Schema migration** on the owner's real library. Mitigation: additive `ADD COLUMN` only, a test on a v1-schema DB
  (AC-16), and no backfill.
- **mlx-audio API drift** (`word_timestamps`, the sampling kwargs). Mitigation: pinned mlx-audio version and a
  `-m engine` test. The fallback picker handles a transcript with no words.
- **Longer synthesis units** risk drift, or a dropped sentence inside a group of up to 300 characters. Mitigation:
  `max_chars` 300 is what the owner tested in D, and Regenerate on the group.
