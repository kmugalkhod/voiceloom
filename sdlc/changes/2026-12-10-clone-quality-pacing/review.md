# Review: Clone quality and pacing

Reviewed: 2026-12-10 (re-review after fix) · Against: spec.md, plan.md, REVIEW.md · Diff: 9027e6f..2fd3877 + working tree

## Tally
Important: 0 · Nit: 11 · Pre-existing: 0

## Important
None. The earlier Important finding is fixed in the working tree. It was a re-pick of a short last sentence that overwrote `ref.wav` and failed a ready voice. `voiceloom/worker/handlers.py:408-413` now raises `RepickError` when the clip is shorter than `REF_MIN_S`, before `ref.wav` is written. `_keeps_old_reference` then puts the voice back to `ready` with its old reference. `tests/test_worker.py::test_repick_of_a_short_last_sentence_keeps_a_ready_voice` covers it and asserts that `ref.wav`, `ref.json`, `ref_text` and the status are unchanged. The bugs and security passes and my own re-check all confirm the fix. The upper bound needs no guard, because `window_from` already returns `None` above `REF_MAX_S`. A plan.md Deviations entry records the fix.

## Nits
- [bugs, security] voiceloom/services/voices.py:356 — `prepare_again` deletes `transcript.json` outside the transaction and before `_enqueue_prepare` re-checks idleness. A request that is then rejected as `voice_busy` has already deleted the transcript. That delete can also race a running re-pick that needs the transcript. Fix: drop the delete (the job ignores the transcript when there is no `start_sentence`), or move it after `_require_idle` inside the transaction.
- [bugs] voiceloom/worker/handlers.py:328 — `_keeps_old_reference` covers only `RepickError`. Take a ready voice prepared before this change, so it has no `transcript.json`. A re-pick on it runs Whisper first. An ASR failure or "No speech was found" then marks the voice `failed`, though `ref.wav` and `ref.json` are untouched. Fix: keep the voice ready for any re-pick failure that happens before `ref.wav` is written.
- [bugs] voiceloom/services/segments.py:146 — Inserting after the last row leaves the old `end` row mid-list with a 0 ms pause, so two sentences join with no silence. Deleting the last row leaves a sentence-kind row last. This follows FR-18 as written but sounds wrong. Fix: re-derive the boundary of the row before on insert or delete, and add a note to FR-18.
- [compliance] sdlc/changes/2026-12-10-clone-quality-pacing/plan.md:175 — Deviations still lists only the review fix. These are changed but undeclared (checked against `git diff --stat`):
  - `DESIGN.md`
  - `frontend/index.html` (the icon sprite) and `frontend/src/components/Icon.tsx`
  - `voiceloom/events.py` (the segment shape)
  - `voiceloom/engines/__init__.py`
  - the extra test files: `test_qa_*`, `test_worker_seed.py`, `test_migration.py`, `test_qwen3_args.py`, `test_config.py`, `tests/engines/test_qwen3_bf16.py`
  - the T-17 handling of an out-of-range re-pick with no transcript

  `services/exports.py` did change (plan.md:57 says "modified if it builds pauses"). Fix: add one Deviations line for each, and add an FR-6 note to spec.md for T-17.
- [security] voiceloom/config.py:149-157 — An unknown `VOICELOOM_QWEN3_MODEL` with no revision loads Hugging Face `main`, which is unpinned. ADR-0008 decided this and the code logs a warning, so it is not a policy breach. Consider refusing to load instead.

Six more nits, not listed (unchanged since the first review):
- [bugs] Re-picks build sentences without `gap_after`, so the trailing pad can include a cut-off word.
- [bugs] `voice_out` reads `ref.json` for every voice on each list call.
- [security] Keep transcript text out of re-pick exception messages, which reach the logs.
- [compliance] plan.md:57 says `services/exports.py` "may" change, but it did.
- [compliance] The CLAUDE.md Architecture section is stale (proposed edit below).
- [compliance] The extra QA test files are undeclared (same fix as the Deviations nit).

## Plan conformance
Every task, file and named test in plan.md is present, and every acceptance criterion maps to code and a test. AC-17 is manual, as planned. There are no dependency or manifest changes. `.sdlc/` and `frontend/dist` are untouched, and the API imports no model libraries.

Undeclared deviations, all small and in scope:
- `DESIGN.md`, the icon sprite and `Icon.tsx`
- `events.py`
- `engines/__init__.py`
- the extra test files
- T-17

Declare them in plan.md Deviations. The review fix is declared. The compliance pass had no Bash access this run, so I checked its deviation list against `git diff --stat` myself.

## CLAUDE.md updates
- Stale: the Architecture list omits the new `voiceloom/voice/` package and describes `voiceloom/text/` only as segmenting. Proposed edit: "`voiceloom/text/`, `voiceloom/audio/` segmenting and pacing, upload normalising, export; `voiceloom/voice/` pure clone-reference sentence/window picker (no model imports)".
- No repeated mistakes. The only earlier review (2026-12-09-voice-studio-v1) has no finding of this kind, so no new "Things Claude gets wrong" line is proposed.

## Design fidelity (mockup vs live app)

- T-14: PASS — 20/20 frame shots match, worst score 0.085 (≤ 0.12)
- T-15: PASS — 20/20 frame shots match, worst score 0.085 (≤ 0.12)
- T-16: PASS — 24/24 frame shots match, worst score 0.113 (≤ 0.12)
