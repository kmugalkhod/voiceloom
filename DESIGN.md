# Voiceloom design standard (revision 2)

This file is the source of truth for every UI task. The reference rendering is
`sdlc/changes/2026-12-09-voice-studio-v1/design/mockup.html`. Its `:root` (dark, the default) and
`[data-theme="light"]` blocks hold these tokens verbatim, so copy them into
`frontend/src/styles/tokens.css` unchanged.

## Direction

**A calm, dark studio where the sentence is the unit.** The look is a polished modern product studio in
the spirit of ElevenLabs Studio, as the owner asked:
- graphite surfaces in three steps, with soft 8–16 px radii and hairline borders;
- one confident ember-coral accent for primary actions, playback and selection;
- a gradient orb for every voice;
- a waveform timeline in the player.

Two things carry the product's mechanism:
- **numbered sentence rows with timecodes**;
- **a live now-playing highlight**, made of an accent wash up to the playhead, a 2 px accent sweep line,
  a "Now playing" label and the accent pause button.

Operate mode: the task, the state and the familiar controls come first. Avoid:
- neon glows and coloured halo shadows;
- gradient text;
- eyebrow labels;
- emoji or unicode glyphs as icons;
- nested cards;
- a coloured side-stripe border on rows.

## Colour (OKLCH)

| Token | Dark (default) | Light | Use |
|---|---|---|---|
| `--bg` | `15.5% 0.008 265` | `98.6% 0.002 265` | app ground, top bar |
| `--surface` | `19% 0.009 265` | `100% 0 0` | sidebar, cards, editor, table, hovered row |
| `--surface-2` | `22.5% 0.011 265` | `97% 0.003 265` | inputs, popovers, dialogs, player, table head |
| `--surface-3` | `26.5% 0.013 265` | `94.5% 0.005 265` | hover on surface-2, active nav, queued chip, tracks |
| `--hover` | `24.5% 0.012 265` | `96% 0.004 265` | ghost hover |
| `--border` | `29% 0.012 265` | `91.5% 0.005 265` | hairlines |
| `--border-strong` | `37% 0.014 265` | `84% 0.008 265` | inputs, secondary buttons, popovers |
| `--text` | `96.5% 0.004 265` | `20% 0.01 265` | primary text |
| `--text-2` | `78% 0.01 265` | `40% 0.012 265` | secondary text |
| `--text-3` | `66% 0.012 265` | `50% 0.012 265` | meta, placeholders (AA) |
| `--text-4` | `48% 0.012 265` | `70% 0.01 265` | decorative only: indices, disabled, waveform bars |
| `--accent` | `72% 0.165 40` | `60% 0.19 38` | primary button, play, selection, now playing, active nav icon |
| `--accent-hover` / `--accent-press` | `77% .15 42` / `66% .17 38` | `55% .19 36` / `50% .18 35` | button states |
| `--accent-ink` | `19% 0.04 35` | `99% 0.005 40` | text on accent |
| `--accent-soft` / `--accent-line` | accent at 14% / 50% | accent at 10% / 55% | washes, focus halo / outlines |
| `--run`, `--ok`, `--fail`, `--warn` (+ `-soft` at about 13%) | `74% .12 250`, `77% .13 158`, `70% .17 22`, `82% .13 85` | `50% .16 255`, `48% .12 158`, `52% .19 25`, `52% .12 70` | generating/busy, done/ready/idle, failed/offline/danger, partial/low disk |
| `--focus` | `80% 0.12 45` | `60% 0.19 38` | focus ring (`--ring`: 2 px bg gap + 2 px focus) |
| `--scrim` | `8% .01 265 / .62` | `20% .01 265 / .35` | behind dialogs (+ 3 px blur) |

The theme follows the user's choice, defaulting to dark: `:root` is dark and `[data-theme="light"]`
switches to light. A "System" option can map `prefers-color-scheme: light` to light. Every status colour is
paired with an icon and a word, so colour is never the only signal (NFR-7).

**Voice orbs:** each voice gets a deterministic gradient orb. Derive two hues and an angle from a hash of the
voice id (`h1 = hash % 360`, `h2 = h1 + 40…120`, angle from the high bits). Paint the orb as a
`conic-gradient` across both hues at L 52% / C 0.19, add a neutral white `linear-gradient` highlight at the
top-left, and give it a 1 px inner ring. Sizes: 20 (table), 32 (lists and picker), 44 (cloned voice
cards). The function is `orb()` in the mockup.

## Type

- UI and script: **Schibsted Grotesk** 400/500/600/700, falling back to `ui-sans-serif, system-ui`.
- Data (timecodes, counters, durations, sizes, kbd): **Red Hat Mono** 400/500, with tabular numerals.
- Scale:

  | Token | Size | Use |
  |---|---|---|
  | `--fs-xs` | 12 | |
  | `--fs-s` | 13 | |
  | `--fs-m` | 14 | UI body |
  | `--fs-l` | 16 | sentence text, line-height 1.55 |
  | `--fs-xl` | 20 | dialogs, empty states, mobile titles |
  | `--fs-2xl` | 28 | page titles, tracking -0.025em |
  | `--fs-script` | 17 | editor, line-height 1.65 |

## Space, radius, elevation, motion

- **Spacing:** a 4 px base (`--s1`…`--s8`: 4, 8, 12, 16, 24, 32, 48, 64). Content padding is 32/36 px on
  desktop and 20/16 px on mobile.
- **Radius:**

  | Token | Size | Use |
  |---|---|---|
  | `--r1` | 4 | kbd, small tags |
  | `--r2` | 8 | buttons, inputs, menu items |
  | `--r3` | 12 | rows, cards, popovers, banners |
  | `--r4` | 16 | editor, side panel, table, player, dialogs |
  | `--r-pill` | pill | chips, counts |

- **Elevation:** neutral shadows only.
  - `--shadow-1`: primary button.
  - `--shadow-pop`: menus, picker, tooltip, hovered voice card.
  - `--shadow-dialog`: dialogs.
  - `--shadow-bar`: the floating player.
  - Never use coloured glows.
- **Motion:**
  - Timing: `--ease-out cubic-bezier(.16,1,.3,1)`, `--t-fast 140ms`, `--t-med 240ms`.
  - Hover and focus transitions apply to background, border, colour and shadow.
  - Buttons press down 1 px. A voice card lifts 1 px on hover. The play button scales to 1.04.
  - Continuous motion is limited to status: spinner, busy-dot pulse, generating cell, preview equaliser.
  - `prefers-reduced-motion` turns all of these off.

## Layout

- **Shell:** a 240 px sidebar (`--surface`) holds the logo mark and the "voiceloom" wordmark, and the nav:
  Studio, Voices and History, each with its own icon. The active item gets a `--surface-3` fill and an
  accent icon. The worker status card and "Runs on this Mac" sit at the foot. The main column has a
  sticky 56 px top bar with breadcrumbs, an optional WorkerBanner (an inset rounded strip), then the
  content.
- **≤ 640 px:**
  - the top bar shows the logo, the worker dot with its label, and the breadcrumbs;
  - a bottom tab bar holds the three nav items, with the active one filled and its icon in accent;
  - the player floats above the tab bar.
- **Studio (new):** the doc column (borderless 28 px title, then the editor card) sits beside a 340 px
  side panel card (Voice, Settings, Generate).
- **Studio (open):** a header block (title, status chip, meta; progress; New script, Cancel, Export), then
  the sentence list (rows with 4 px gaps), then the floating player inset 20 px from the edges.

## Components

- **Button:**
  - Sizes: 36 px tall; `btn-l` is 48 px (Generate, r3) and `btn-s` 30 px.
  - Variants: `primary` (accent fill, accent-ink text), `secondary` (surface-2 with a strong border),
    `ghost`, `danger` (fail fill).
  - Disabled: a surface-2 fill with text-4, and the reason shown as text beside it.
- **IconButton:** 32 px, with an `aria-label`; hover gives a surface-3 fill. In its "on" state (preview
  playing, row paused) it gets an accent fill.
- **Icons:** the authored 20 px sprite in the mockup (1.6 stroke, round caps). Lift the paths.
- **StatusChip:** a pill of icon and word.

  | Status | Look |
  |---|---|
  | queued | dashed ring on surface-3 |
  | generating, preparing | spinner on run-soft |
  | done, ready | check on ok-soft, with the duration in mono for done |
  | failed | alert on fail-soft |
  | partial | alert on warn-soft |
  | cancelled | cross with an outline |

- **Worker status:** a dot, a label and a sub-line. Idle is an ok dot ("Worker ready"). Busy is a
  pulsing run dot ("Loading model", "Downloading model", "Generating", with the engine and queue). Offline
  is a hollow fail ring ("Worker offline · Jobs wait in the queue").
- **WorkerBanner:** an inset r3 strip with a tinted fill and a tinted border. Variants: offline (fail),
  model download (run, with a meter) and low disk (warn).
- **SegmentRow:**
  - **Layout:** a five-column grid (№ | in/out timecodes | text | status (+ take n) | actions). The row
    is transparent at rest; on hover or focus-within it gets a surface fill and a border.
  - **Actions:** play, edit, regenerate and more sit at 35% opacity, and reach 100% on hover or focus,
    and always on failed, playing and menu-open rows.
  - **Failed:** a fail-soft card with the reason, and Retry in place of regenerate.
  - **Editing:** a focus-border card with a soft accent halo, a textarea, "Save and regenerate",
    Cancel, and the hint "Esc cancels · only this sentence is regenerated".
  - **Playing:** an accent wash up to the playhead, the sweep line, an accent-line border, the
    "Now playing" label, an accent index, the accent pause button, and `aria-current="true"`.
- **Progress:** the text "5 / 14 sentences" plus 6 px rounded cells: done is text-2, generating is run
  (blinking), failed is fail, queued is surface-3, cancelled is outlined.
- **NarrationPlayer:** a floating r4 bar on surface-2. It holds prev, a 46 px accent round play/pause
  and next, then "Sentence 5 of 14" and the time in mono. The **waveform timeline** has one group per
  segment (flex-grow = duration + pause) made of 2 px bars: played bars are text-2, the active group is
  accent on an accent-soft fill, and upcoming bars are text-4. The playhead is a text-coloured line with
  a knob. The timeline is a `role="slider"` with `aria-valuetext`. Use the real peaks per segment when
  they are available (the worker can store about 32 peaks per segment); otherwise use deterministic
  placeholder heights.
- **ExportMenu:** a secondary button with a chevron. It stays disabled until every sentence is done,
  with the tooltip "Export unlocks when all N sentences are done" (shown inline on mobile). The menu has
  WAV, MP3, Timings JSON and SRT, each with a sub-line. A 409 shows an inline error notice listing the
  sentences that aren't ready.
- **VoicePicker:** a 60 px r3 button with the orb, the name and "Stock · Kokoro · American English". Its
  popover has search, groups (My voices / Stock · American English / Stock · British English), an orb and
  a preview on every option, the selected option marked with an accent-soft fill and a "Selected" tag,
  and a preparing voice listed but disabled.
- **ScriptEditor:** a borderless title input (accent underline on focus) and an r4 editor card with a
  focus halo; it turns red with a halo when over the limit. Its foot holds the hint and the mono counter
  "n / 20,000".
- **VoiceCard:** stock voices are r3 cards in a 250 px auto-fill grid (orb, name, language · gender,
  preview). The playing card gets an accent-soft fill, an accent border, an equaliser and the accent
  pause button. Cloned voices use wider cards with a 44 px orb, the meta, "Added date", a status chip and
  a ⋯ menu (Rename, Delete voice), plus a note while preparing or failed.
- **CloneVoiceDialog:** a 540 px r4 dialog on surface-2. It holds:
  - a drop zone (accent icon; its hover turns accent-soft) or a file chip once a file is chosen;
  - a length meter on a 0–100 s scale showing the accepted band (10–90), the recommended band (30–60,
    ok-coloured), a marker, its value tag and a live message;
  - Name, "Words spoken in the sample (optional)", and the consent checkbox (accent when ticked);
  - the licence line, then Cancel and Clone voice.

  Clone voice stays disabled until consent is given and the file is valid.
- **ConfirmDialog:** an `alertdialog` 440 px wide with the question as its title, a consequence sentence,
  Cancel (initial focus) and a danger action named for what it does.
- **EmptyState:** an r4 icon tile with an accent icon, a title, one sentence and one action. The inline
  variant is a dashed card.
- **PauseMarker** (2026-12-10-clone-quality-pacing): a non-interactive `aria-hidden` line between two Studio rows
  of a script-paced narration, aligned to the text column. Red Hat Mono `--fs-xs` in `--text-3`: an optional symbol in
  `--text-2` (`¶` paragraph, `…` ellipsis, `?` question; none for sentence, line or clause), the length ("0.9 s",
  "0.45 s") and a hairline whose width is 0.08 px per ms (dashed `--border-strong`; solid for a paragraph, which also
  gets 30 px of height instead of 14). No marker after the last row or for legacy narrations. The row before it carries
  the same fact for screen readers (", then a 0.9 s paragraph pause"). These symbols are typographic text, not icons.
- **ReferencePanel** (2026-12-10-clone-quality-pacing): a full-width disclosure at the foot of a ready cloned
  VoiceCard, above a hairline. The toggle reads "Reference" plus the mono summary "15.8 s · 1:10.3–1:26.1". Open, it
  holds a play/stop IconButton on `--surface-3` (accent when playing, with the equaliser), the reference text as a
  quote, a mono meta line, then "Choose start sentence" (secondary, small) and "Prepare again" (ghost, small). The
  sentence picker is an r3 box on `--bg` with a `listbox` of options (mono timestamp, text, tag). Options in the
  current reference have a `--surface-2` fill; the first has a "Current start" tag; the picked one has an
  accent-soft fill, an accent-line border and an accent "New start" tag. An inline confirm bar on `--surface-2`
  follows. Loading uses skeleton lines; a load error is a fail-coloured line with "Try again".
- **Outdated reference hint:** a full-width r3 note on `--surface-2` with a strong border, an info icon, the text
  "Prepared with an older version. Prepare again for better quality." and a small secondary "Prepare again".
- **HistoryTable:**
  - An r4 bordered table with a surface-2 header.
  - Columns: Title (link, accent on hover), Voice (a 20 px orb and the name), Created (mono), Sentences,
    Length, Status, then the actions (play, download menu, Open, delete).
  - At ≤ 640 px the rows become stacked cards.

## States every screen handles

Every screen must handle these states:
- default, filled, empty;
- loading (skeleton rows);
- generating, failed segment, partial, cancelled, not found;
- worker offline, model downloading, low disk;
- export not ready;
- upload rejected (not_audio, too_short, too_long, silent, clipped, too_large).

Every control must have hover, focus-visible and disabled states.

## Accessibility

- The focus ring (`--ring`) appears on every interactive element.
- One polite live region announces segment and generation status. The progress count and the worker
  status are live too.
- Contrast: body text ≥ 7:1 on both themes; `--text-3` ≥ 4.5:1; `--text-4` only for decorative or
  disabled elements.
- The playback position is conveyed by the "Now playing" label, `aria-current`, the slider value text and
  the highlight, never by colour alone.
