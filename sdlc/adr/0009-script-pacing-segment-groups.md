# ADR-0009: Script-aware pacing: a segment is a sentence group with a stored pause

Status: accepted
Date: 2026-12-10 · Change: sdlc/changes/2026-12-10-clone-quality-pacing

## Context

v1 synthesised every sentence on its own and joined them with one fixed pause (`pause_ms`, default 300 ms). On the
owner's 202-sentence script, 61 sentences are 4 words or fewer ("The Ganga."), the script's "..." pauses were
ignored, and the result sounded read, not spoken. The owner's variant D (see ADR-0008's table) grouped a paragraph's
sentences into one generate call of at most 300 characters, turned "..." into 0.8 s of silence and put 0.9 s between
paragraphs; the owner judged its opening "paced". D is the target.

A segment in v1 is the unit the Studio shows and edits, the worker synthesises (one `generate_segment` job with
`rev`, take, cancel and stale-discard), and the exports time. The Studio must still edit and regenerate parts, and
exports must still have usable timings and per-sentence subtitles. The API never loads a model.

## Options considered

1. **Segment = group of sentences (chosen).** A segment is consecutive sentences of one line, packed up to
   300 characters and cut at every "...", line break and paragraph. Each segment stores its boundary kind (`brk`)
   and the pause after it (`pause_after_ms`), fixed at creation.
   - Pros: all the job machinery (rev, take, cancel, stale discard, priority) is reused unchanged; no extra model;
     the player and the export read the same stored pause.
   - Cons: the Studio row is a group, not a sentence, so an edit replaces the whole group's text; SRT cues inside a
     group must be estimated.
2. **Rows stay sentences; synthesise groups; cut the group audio per sentence by alignment.**
   - Pros: the Studio looks as before; exact per-sentence timings.
   - Cons: needs Whisper (or another aligner) during generation, so a second model load per group on a 16 GB Air
     (or the API loading a model, against ADR-0003/NFR-1); regenerating one sentence would still re-synthesise and
     re-cut its whole group; a new failure mode when alignment disagrees.
3. **Keep per-sentence synthesis; only vary the pause per boundary.**
   - Pros: smallest change.
   - Cons: does not fix the main complaint (short sentences synthesised alone sound read); D's measured gain was the
     grouping.
4. **Pauses computed at export time from the text** instead of stored.
   - Pros: no schema change.
   - Cons: the player and the export could disagree; a settings change would silently re-time old narrations; edits
     need the boundary anyway.

## Decision

Option 1.
- `split_script(text, max_chars) -> list[Piece(text, brk)]` in `voiceloom/text/split.py`, reusing the existing
  sentence rules; `split_text` stays for existing callers.
- `brk` ∈ {`sentence`, `question`, `ellipsis`, `clause`, `line`, `paragraph`, `end`}; the pause comes from settings
  (`VOICELOOM_PAUSE_*_MS`: 350 / 450 / 800 / 150 / 350 / 900 / 0), with a client `pause_ms` overriding the
  sentence/line pause (question = `pause_ms + 100`). Both are stored on the segment row (new nullable columns).
- Edits never re-split. An edit recomputes only a `sentence`/`question` boundary from the text's last character;
  insert derives `question`/`sentence`; delete leaves the previous row's pause alone.
- The Export Builder joins with each joint's stored pause and estimates sentence times inside a group by
  character share, snapping each inner cut to the quietest 20 ms frame within ±300 ms. SRT is one cue per sentence.
  `segments_hash` includes `pause_after_ms`; `EXPORT_FORMAT_VERSION` = 3.
- NULL `brk` marks a legacy generation, which keeps one segment per sentence and the uniform `pause_ms` everywhere.
  Old generations are not re-split. Kokoro stock voices get the same pacing.

## Consequences

- About 3× fewer segments, jobs and events per narration (about 70–100 instead of about 250 for 20k characters).
- Each job is longer (up to about 20–30 s of audio for a cloned voice), so an edit can wait longer behind the job in
  progress, and a dropped sentence inside a group is fixed by regenerating the whole group.
- Subtitle times inside a group can be off by a few hundred ms; the snap and the ordering/containment checks
  (AC-11) bound the error.
- Scripts written one sentence per line are not grouped (each line break ends a piece), which respects the writer's
  layout.
- Two code paths (script-paced and legacy) exist in the API, player and export until legacy generations are gone.

## Revisit when

- The owner finds SRT cues inside groups noticeably off → add Whisper alignment as an optional export step in the
  worker (a new job kind), not in the API.
- Long groups drift or drop words often → lower the group limit (a setting change via `VOICELOOM_SEGMENT_MAX_CHARS`)
  or add the follow-up F-3 check.
- The owner wants to edit single sentences inside a group → consider a "split part" action before option 2.
- No legacy generations remain → remove the legacy path.
