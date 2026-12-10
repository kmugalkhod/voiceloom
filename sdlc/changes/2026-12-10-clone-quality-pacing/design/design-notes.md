# Design notes: Clone quality + script-aware pacing (D-1)

Mockup: `sdlc/changes/2026-12-10-clone-quality-pacing/design/mockup.html` (12 frames: 8 at 1280 px, 4 at 390 px).
Mode: brownfield. The voice-studio-v1 CSS, shell, icons and tokens are reused verbatim (the generator is the same one).
Only the CSS block marked `NEW in 2026-12-10-clone-quality-pacing` at the end of the `<style>` is new, and it uses
existing tokens only. DESIGN.md gained three component entries (PauseMarker, ReferencePanel, outdated hint); no token
changed.

## Direction
The pacing stays visible but quiet. A mono hairline marker between rows shows the silence that follows each part,
and its length is drawn to scale, so the script's rhythm can be read at a glance without competing with the text. The
reference clip becomes something the owner can see, hear and move: the voice card gets a Reference disclosure with the
exact words, where they sit in the sample, and a sentence list for choosing a different start. Everything is in the
existing graphite and ember studio style.

## Screens and frames
| Frame | Route / state | Task |
|---|---|---|
| Studio – script-paced, done, playing | `/studio/:id` · `paced-done` | T-14 |
| Studio – script-paced, generating, editing a part | `/studio/:id` · `paced-generating` | T-14 |
| Studio – legacy narration (before this change) | `/studio/:id` · `legacy-done` | T-14 |
| Voices – reference panel open | `/voices` · `reference-open` | T-16 |
| Voices – choosing a start sentence | `/voices` · `reference-pick` | T-16 |
| Voices – reference collapsed, re-pick preparing | `/voices` · `reference-preparing` | T-16 |
| Voices – reference outdated | `/voices` · `reference-outdated` | T-16 |
| New components and states (sheet) | `/voices` · `components` | T-14 T-16 |
| Mobile – Studio script-paced, playing / generating | `/studio/:id` · `paced-done` / `paced-generating` | T-14 |
| Mobile – Voices, choosing a start sentence / reference outdated | `/voices` · `reference-pick` / `reference-outdated` | T-16 |

## T-14: pause markers and "Part n of N" (SegmentList, SegmentRow)
Build:
- **PauseMarker**, rendered by `SegmentList` after every row whose `pause_after_ms` is non-null and > 0, except the
  last row. Markup: `<li class="seg-pause seg-pause-{brk}" aria-hidden="true"><span class="sp">[<span class="sp-sym">¶</span>]<span class="sp-len">0.9 s</span><span class="sp-line" style="--ms:900"></span></span></li>`.
  - Symbol: `paragraph` gives `¶`, `ellipsis` gives `…`, `question` gives `?`. `sentence`, `line` and `clause` get no
    symbol. `end` and legacy (null) get no marker.
  - Label: `pause_after_ms / 1000`, at most two decimals, trailing zeros removed, then " s": 900 gives "0.9 s", 450
    gives "0.45 s", 350 gives "0.35 s". The visible text is therefore exactly `¶ 0.9 s`, `… 0.8 s`, `? 0.45 s` or `0.35 s`.
  - Line: width `calc(var(--ms) * .08px)`, dashed `--border-strong`; solid for a paragraph. A paragraph marker is
    30 px tall and the others are 14 px, so paragraph breaks read as section breaks.
  - The marker grid matches the row grid (`34px 92px 1fr`), so it starts under the text column. On mobile
    (`@media (max-width: 640px)` in app.css, `@container app` in the mockup) it is one column, 11 px in from the left.
- **Screen readers:** the marker is `aria-hidden` (so the list's item count stays right). The row before it gets
  `<span class="sr">, then a 0.9 s paragraph pause</span>` after its text.
- **"Part n of N"** for script-paced narrations (`settings.pacing === "script"`, or any segment with a non-null
  `brk`):
  - `seg-n`: `<span class="sr">Part </span>05<span class="sr"> of 9</span>`, so each row reads "Part 5 of 9";
  - the playing row's label: "Now playing · Part 5 of 9" (`.now-of` in `--text-2`);
  - action labels: "Play part 5", "Edit part 5", "Regenerate part 5", "More actions for part 5"; menu "Insert part
    below" / "Delete part"; edit hint "Esc cancels · only this part is regenerated"; list `aria-label="Parts"`;
  - header progress "4 / 9 parts", export tooltip "Export unlocks when all 9 parts are done", and the meta
    "Sentence pause 350 ms".
  - Legacy narrations keep "Sentence n of N", "Pause 300 ms", "sentences", and show no markers (frame "Studio – legacy
    narration").
- **Timecodes:** a row's start is the sum of the earlier durations plus each earlier row's own `pause_after_ms`
  (legacy: the uniform `pause_ms`). `segmentStarts` takes a per-segment pause.
- Markers show while rows are still queued, because the pause is fixed when the narration is created.
- The NarrationPlayer's "Part 5 of 9" and per-segment pauses, and the "Sentence pause" slider, belong to the
  NarrationPlayer/slider task. The frames show them so the whole screen is in one place.

## T-16: ReferencePanel in VoiceCard, and the outdated hint
Build `ReferencePanel({ voice })`, hosted by `ClonedVoiceCard` only when `voice.status === 'ready'`. The card gets
the class `has-ref`, which wraps so the panel spans the full card width.
- **Collapsed (default):** `<button class="refp-toggle" aria-expanded="false" aria-controls>` with a file icon,
  "Reference", the mono summary "15.8 s · 1:10.3–1:26.1" (after the first fetch) and a chevron.
- **Open:** fetch `GET /api/voices/{id}/reference` once, on first open.
  - Loading: three skeleton lines with `aria-busy` and an sr "Loading the reference…".
  - Error: `role="alert"` line "Couldn’t load the reference: {message}" plus a ghost "Try again".
  - Loaded: play/stop IconButton ("Play the reference clip" / "Stop the reference clip"; it streams
    `/reference/audio` and stops other previews through the same one-at-a-time rule as `usePreview`). Next to it: the
    quote `“{ref_text}”`, then the mono meta "15.8 s · from 1:10.3 to 1:26.1 · sentences 11–13 of 14". While playing,
    the button is accent and the meta adds the equaliser and "Playing · 0:06.2 / 0:15.8".
  - `method === "segments"`: the meta says "Cut on speech pauses (no sentence timings were found)".
- **Actions:** "Choose start sentence" (secondary, small, `aria-expanded`), shown only when `sentences` is non-null,
  and "Prepare again" (ghost, small) → `POST /prepare`.
- **Sentence picker:** a box with the hint "Pick the sentence the reference starts on. It runs over whole
  sentences, up to 20 s. Shaded rows are in the reference now." and a `role="listbox"` of
  `role="option"` rows (timestamp `m:ss.s`, text, tag).
  - Rows from `start_sentence` to `end_sentence` have the `rs-in` fill; `start_sentence` has the "Current start" tag.
  - Opening scrolls the current start into the middle of the 288 px scroll box.
  - Keyboard: one tab stop (roving tabindex), Up/Down move, Home/End jump, Enter/Space pick, Esc closes the picker
    and returns focus to "Choose start sentence".
  - Picking sets `aria-selected="true"`, adds the "New start" accent tag and shows the confirm bar: "**Use this
    reference?** The voice is prepared again (a few seconds). It will start at 0:24.8." with "Use this reference"
    (primary, gets focus) and "Cancel" (ghost; Esc also cancels).
  - Confirm calls `setReferenceStart(id, i)`. The card then takes the returned voice (`preparing`) and shows the
    existing preparing state until it is ready again. Cancel clears the pick and sends nothing, and focus goes back
    to the option. Picking the current start does nothing.
  - A 409 or 422 on confirm shows the existing `vc-note vc-err` line in the card.
- **Outdated hint:** when `voice.reference_outdated` is true, a `role="note"` box sits above the Reference row: an
  info icon, "**Prepared with an older version.** Prepare again for better quality. It takes about half a minute; your
  sample isn’t uploaded again.", and a secondary small "Prepare again". The panel still opens and plays the old clip,
  but "Choose start sentence" is hidden (there is no sentence list yet).
- **No panel:** stock voices, preparing voices and failed voices.

## Tokens
No new tokens. New classes use only `--surface/-2/-3`, `--bg`, `--hover`, `--border/-strong`, `--text…-4`,
`--accent`, `--accent-soft`, `--accent-line`, `--accent-ink`, `--fail`, `--font-data`, `--fs-xs/s/m`, `--r2/r3`,
`--r-pill`, `--ring` and `--t-fast`. Lift the `NEW` CSS block into `app.css`. Replace `@container app (max-width:
640px)` with the app's `@media (max-width: 640px)`.

## Accessibility
- Markers are decorative copies of a fact that is also in the row's sr text. Colour is never the only signal:
  the reference range has a fill and a "Current start" tag; the pick has a fill, a border and a "New start" tag.
- The disclosure uses `aria-expanded`/`aria-controls`. The picker uses `listbox` with roving focus and the focus ring
  on options. The confirm is a labelled `group` that takes focus. Errors are `role="alert"`.
- Contrast: marker text is `--text-3` (AA) and the symbol is `--text-2`. The dashed line is decorative.
- Reduced motion: the chevron rotation and the equaliser stop.

## Assumptions (no human could be asked)
1. `¶`, `…` and `?` are rendered as mono text, not icons. The spec and the T-14 test require that exact text, and
   DESIGN.md's ban is on glyphs used as icons.
2. Clause and line boundaries show their length with no symbol (the spec only names sentence and line). `end` shows
   nothing.
3. "Rows read Part n of N" is met by the row's accessible text plus the visible "Now playing · Part n of N". The
   visible index number stays as it is.
4. The confirmation for a re-pick is an inline bar in the panel, not a modal. Nothing is destroyed, and a modal on a
   card felt heavier than the spec's "asks".
5. "Prepare again" needs no confirmation (it keeps the voice, name and seed). Failed voices could also be re-prepared
   (FR-5), but that is not designed here; it is a possible follow-up.
6. During a re-pick, the preparing card keeps today's note ("Transcribing the sample on this Mac…"), as the spec
   says "the existing preparing state".
7. Sample transcript and narration copy are synthetic. The seed data should give "Kunal – studio mic" a
   `transcript.json` with the 14 sentences in the mockup (reference = sentences 11–13, 70.3–86.1 s) and a script-paced
   narration "The water between them – part 1" with the 9 parts and boundaries shown. An outdated voice needs a
   ref.json without `method`.
8. Impeccable's detector/critique scripts were not run as separate tools. One bounded visual pass at 1280 and 390 px
   fixed these: a clipped "New start" tag (the tag moved to a right column and the list scrolls the pick into view),
   wrapping of the outdated hint on mobile, sheet heading styles leaking into cards, and the worker sub-line.
