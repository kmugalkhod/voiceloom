# Voiceloom design standard

Source of truth for every UI task. The reference rendering is
`sdlc/changes/2026-12-09-voice-studio-v1/design/mockup.html`; its `:root` block holds these tokens verbatim,
so copy them into `frontend/src/styles/tokens.css` as they are.

## Direction

**The spotting list.** Voiceloom looks like a post-production cue sheet, not an AI chat box. Every
sentence is a numbered cue with in/out timecodes, a take and a status, set in ruled rows on cool paper in
blue-black ink. A chartreuse highlighter, the "streamer", marks what is playing, and it is the only accent.

Operate mode: the task, the state and familiar affordances come first. The brand lives in a few details:
ruled rows, tabular timecodes, the 2 px ink rule under page headers, the ink-filled primary button and
the streamer.

Refuse: dark near-black with a purple or neon glow (the category default), soft shadowed cards as the
page structure, gradient text, eyebrow labels, emoji or unicode glyphs as icons.

## Color (OKLCH)

| Token | Light | Dark | Use |
|---|---|---|---|
| `--paper` | `oklch(97.6% 0.006 205)` | `oklch(19.5% 0.014 255)` | app ground |
| `--paper-raised` | `oklch(99.4% 0.003 205)` | `oklch(23% 0.016 255)` | inputs, popovers, dialogs, cards, player |
| `--paper-sunk` | `oklch(94.6% 0.009 210)` | `oklch(16.5% 0.012 255)` | sidebar, disabled fill, empty tracks |
| `--paper-hover` | `oklch(95.6% 0.01 210)` | `oklch(25.5% 0.018 255)` | row and button hover |
| `--rule` | `oklch(89.5% 0.012 215)` | `oklch(30% 0.018 255)` | hairlines between rows |
| `--rule-strong` | `oklch(80% 0.016 225)` | `oklch(40% 0.02 255)` | input borders, queued outline |
| `--ink` | `oklch(23% 0.028 258)` | `oklch(94% 0.008 205)` | text, primary button, header rule |
| `--ink-2` | `oklch(41% 0.024 255)` | `oklch(80% 0.012 215)` | secondary text |
| `--ink-3` | `oklch(51% 0.02 250)` | `oklch(70% 0.014 225)` | meta, placeholders (AA on paper) |
| `--ink-inverse` | `oklch(98% 0.004 205)` | `oklch(19.5% 0.014 255)` | text on ink |
| `--streamer` | `oklch(91% 0.185 118)` | `oklch(88% 0.18 118)` | playing highlight; always with dark ink text |
| `--streamer-soft` | `oklch(96.5% 0.06 118)` | `oklch(33% 0.06 125)` | wash behind the playing row |
| `--streamer-line` | `oklch(52% 0.14 132)` | `oklch(84% 0.17 120)` | sweep line on the playing row |
| `--run` / `--run-soft` | `oklch(48% 0.16 256)` / `oklch(94.5% 0.03 256)` | `74% 0.12 256` / `28% 0.05 256` | generating, preparing, busy worker, download |
| `--ok` / `--ok-soft` | `oklch(46% 0.11 155)` / `oklch(95% 0.035 155)` | `76% 0.11 155` / `27% 0.04 155` | done, ready, worker idle |
| `--fail` / `--fail-soft` | `oklch(50% 0.19 27)` / `oklch(95.5% 0.03 27)` | `72% 0.15 27` / `28% 0.06 27` | failed, offline, destructive |
| `--warn` / `--warn-soft` | `oklch(50% 0.12 70)` / `oklch(95.5% 0.05 85)` | `80% 0.12 80` / `29% 0.05 80` | partial, low disk |
| `--focus` | `oklch(55% 0.2 256)` | `oklch(74% 0.14 256)` | focus ring |
| `--scrim` | `oklch(23% 0.028 258 / .38)` | `oklch(10% 0.01 255 / .6)` | behind dialogs |

Light is the default theme. Dark follows `prefers-color-scheme: dark` through `[data-theme="dark"]` values.
Status colours always come with an icon and a word. Colour is never the only signal (NFR-7).

## Type

- UI and script: **Schibsted Grotesk** 400/500/600/700 (Google Fonts), falling back to `ui-sans-serif, system-ui`.
- Data (timecodes, counters, durations, file sizes, kbd): **Red Hat Mono** 400/500 with tabular numerals.
  Use mono only for measurements, never for decoration.
- Scale: `--fs-xs 12`, `--fs-s 13`, `--fs-m 14` (UI body), `--fs-l 16` (segment text), `--fs-xl 20`
  (dialog and empty titles), `--fs-2xl 26` (page titles, tracking -0.02em), `--fs-script 17` (script editor,
  line-height 1.62).
- Line heights: `--lh-tight 1.25`, `--lh-ui 1.45`, `--lh-read 1.62`. Segment text max 72ch.

## Space, radius, shadow, motion

- Spacing (4 px base): `--s1 4`, `--s2 8`, `--s3 12`, `--s4 16`, `--s5 24`, `--s6 32`, `--s7 48`, `--s8 64`.
  Content padding is 28/32 px on desktop and 18/16 px on mobile.
- Radius: `--r1 3px` (chips inside text, kbd, tooltips), `--r2 6px` (buttons, inputs, rows, banners),
  `--r3 10px` (popovers, dialogs), `--r-pill` (status chips).
- Shadows only on floating layers: `--shadow-pop` (menus, picker, tooltip), `--shadow-dialog`, and
  `--shadow-bar` (the sticky player). Rows and cards are flat and separated by rules.
- Motion: `--ease-out cubic-bezier(.16,1,.3,1)`, `--t-fast 120ms`, `--t-med 220ms`. The only continuous
  motion is status: the spinner, the pulsing busy dot, the blinking generating cell and the preview
  equaliser. `prefers-reduced-motion` stops all of them.

## Layout

- **Shell:** a 232 px sidebar (`--paper-sunk`) holding the logo and wordmark, the nav (Studio, Voices,
  History, each with its own icon), and at its foot the worker status card plus "Runs on this Mac". The main
  column has a 56 px top bar with breadcrumbs, then an optional WorkerBanner, then the content.
- **≤ 640 px:** the sidebar is hidden. The top bar shows the logo, the worker dot with its label, and the
  breadcrumbs. A bottom tab bar holds the three nav items. The player sits above the tab bar.
- Page header: an H1 at 26 px, a one-line lede in `--ink-2`, primary action on the right, then a 2 px ink
  rule under section heads and the segment-list header.

## Components (what each must look like)

- **Button:** 36 px tall; `primary` is an ink fill with inverse text, `secondary` is raised paper with a
  strong rule, `ghost` is text only, `danger` is a fail fill. `btn-l` is 46 px (Generate) and `btn-s` 30 px.
  When disabled it uses the sunk fill with `--ink-3` text, and the reason is shown next to it in text.
- **IconButton:** 32 px square with a transparent background; hover adds the hover fill and a rule. It
  always has an `aria-label`.
- **Icons:** the authored 20 px set in the mockup sprite (1.6 stroke, round caps): studio, voices, history,
  play, pause, prev, next, edit, regen, more, download, search, plus, trash, close, check, chev, alert,
  upload, open, cloud-off, sliders, rename, lock, file. Lift the SVG paths. Don't swap in emoji or glyphs.
- **StatusChip:** a pill of icon and word. queued is a hollow ring with an outline; generating and
  preparing are a spinner on run-soft; done and ready are a check on ok-soft, and done can append its
  duration in mono; failed is an alert on fail-soft; partial is an alert on warn-soft; cancelled is a
  cross on sunk.
- **Worker status:** a dot plus a label and a sub-line. idle is a solid ok dot ("Worker ready · No model
  loaded" or the loaded engine). busy (loading, downloading, generating) is a pulsing run dot. offline is
  a hollow fail ring ("Worker offline · Jobs wait in the queue").
- **WorkerBanner:** a full-width strip under the top bar. offline uses fail-soft, the model download uses
  run-soft with a progress meter, and low disk uses warn-soft.
- **SegmentRow:** a five-column grid: № (mono) | in/out timecodes (mono, two lines) | text (16 px) |
  status chip (+ "take n") | actions (play, edit, regenerate, more). The actions sit at 55% opacity and
  reach full opacity on hover or focus-within, and always on failed, playing and menu-open rows. A failed
  row has a fail-soft wash from the left, a reason line, and a Retry button in place of regenerate. In
  edit mode the textarea gets a focus ring, with "Save and regenerate", Cancel and the hint "Esc cancels ·
  only this sentence is regenerated". The playing row gets the streamer: a `--streamer-soft` wash up to
  the playhead, a 2 px `--streamer-line` sweep with a caret, the text on a `--streamer` highlight, a
  "Now playing" label and `aria-current="true"`.
- **Progress:** "5 / 14 sentences" in text, plus one cell per sentence: done is ink, generating is run
  (blinking), failed is a red hatch, queued is hollow and cancelled is pale.
- **NarrationPlayer:** a sticky bottom bar with prev, a 44 px round ink play/pause and next. The timeline
  has one block per segment, its width proportional to duration plus pause. Past blocks are filled, the
  active block is streamer with an ink outline, and the playhead is an ink line with a knob. Above it sit
  "Sentence 5 of 14" and the time in mono.
- **ExportMenu:** a secondary button with a chevron. While the narration isn't complete it is disabled
  and the tooltip reads "Export unlocks when all N sentences are done" (inline text on mobile). The menu
  lists WAV (16-bit, 24 kHz), MP3 (192 kbps), Timings JSON and SRT subtitles, each with a sub-line. A 409
  shows as an inline error notice that lists the sentences that aren't ready.
- **VoicePicker:** a 56 px button showing an avatar initial, the name, and "Stock · Kokoro · American
  English". Its popover has a search field, the groups My voices / Stock · American English / Stock ·
  British English, a preview button on every option, and a preparing voice listed but disabled.
- **ScriptEditor:** a title input with no border except a bottom rule, then a ruled-paper textarea
  (rule lines at the line height). Its foot has the hint and the mono counter "n / 20,000", which turns
  fail-coloured past the limit with the reason under Generate.
- **VoiceCard:** stock voices sit in a hairline grid of tiles (avatar, name, language · gender, preview).
  The playing tile gets streamer-soft and an equaliser. Cloned voices are wider tiles with an ink avatar,
  the meta, "Added date", a status chip and a menu (Rename, Delete voice), plus a note for
  preparing/failed.
- **CloneVoiceDialog:** 520 px. It holds a drop zone (or a file chip once a file is chosen), a length
  meter on a 0–100 s scale with the accepted band (10–90) and the recommended band (30–60), the marker and
  a live message, then Name, Words spoken in the sample (optional), the consent checkbox, the licence line,
  and Cancel / Clone voice. Clone voice is disabled until consent is ticked and the file is valid.
- **ConfirmDialog:** an `alertdialog` 420 px wide, with the title as a question, a consequence sentence,
  and Cancel (initial focus) and a danger action named for what it does.
- **EmptyState:** a dashed-ring icon, a title, one sentence and one action. An inline variant is used
  inside a page section.
- **HistoryTable:** a real `<table>` with a 2 px ink rule under the head. Its columns are Title (link),
  Voice, Created (mono), Sentences, Length, Status and actions (play, download menu, Open, delete). At
  ≤ 640 px each row becomes a stacked card-row.

## States every screen handles

default, filled, empty, loading (skeleton rows), generating, failed segment, partial, cancelled, not found,
worker offline, model downloading, low disk, export not ready, and upload rejected (not_audio, too_short,
too_long, silent, clipped, too_large) — with hover, focus-visible and disabled on every control.

## Accessibility

- Focus ring: a 2 px `--focus` outline, offset 2 px, on every interactive element.
- One `aria-live="polite"` region announces segment and generation status changes. The progress count
  and the worker status are live too.
- Contrast: body text is ≥ 7:1 on paper; `--ink-3` meta is ≥ 4.5:1; streamer text always uses dark ink.
- Playback position is shown by the "Now playing" label, `aria-current`, the timeline slider's
  `aria-valuetext` and the highlight, so colour is never the only cue.
