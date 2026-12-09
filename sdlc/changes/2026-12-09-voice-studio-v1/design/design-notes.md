# Design notes: Voiceloom v1 (D-1)

## Direction

Voiceloom is drawn as a post-production spotting list: every sentence is a numbered cue in a ruled row,
with in/out timecodes, a take and a status, in blue-black ink on cool paper. One chartreuse highlighter,
the "streamer", marks what is playing; everything else is quiet, so the user's script and the worker's
honest state carry the screen.

Tokens, components and rules are in `/DESIGN.md`. Product context is in `/PRODUCT.md`. The mockup is
`design/mockup.html`: 23 desktop frames at 1280 px and 7 mobile frames at 390 px, each tagged with
`data-frame`, `data-route`, `data-state`, `data-task` (and `data-width="390"` on mobile). Inside a frame
the main column scrolls, so the sticky player and the tab bar stay in view.

Process: the impeccable skill (v4.0.4) was used: init (PRODUCT.md), new-work (direction seed `9e94040d`,
which assigned candidate 4 of my list: ADR cue sheet / subtitle spotting list), then shape and build, and
its detector ran clean (`[]`) after Geist Mono was replaced with Red Hat Mono. Because the run was
unattended, no question round, no decision page and no finish-reviewer subagent were possible; those
steps were done in-thread and are listed here.

## Screens (frame → route → state)

| Frame | Route | State | Tasks |
|---|---|---|---|
| Studio – new, empty | /studio | empty | T-4 T-20 |
| Studio – new, filled, voice picker open | /studio | filled | T-20 |
| Studio – over the limit, worker offline | /studio | over-limit | T-20 T-5 |
| Studio – generating, mixed statuses (edit row, failed row, ⋯ menu, export tooltip, model download banner) | /studio/:id | generating | T-19 T-20 T-23 T-5 |
| Studio – done, playing, export open | /studio/:id | done | T-23 T-19 |
| Studio – partial, export refused (409) | /studio/:id | partial | T-23 T-19 |
| Studio – cancelled | /studio/:id | cancelled | T-20 |
| Studio – loading a narration | /studio/:id | loading | T-20 |
| Studio – narration not found | /studio/:id | not-found | T-20 T-5 |
| Voices – populated (ready, preparing, failed; preview playing; menu open) | /voices | populated | T-10 T-9 |
| Voices – no cloned voices | /voices | empty | T-10 T-5 |
| Clone a voice – empty / valid / consent not ticked / too short / 422 | /voices | clone-empty, clone-filled, clone-no-consent, clone-too-short, clone-422 | T-9 |
| Voices – delete confirmation | /voices | confirm-delete | T-9 T-5 |
| History – populated, download menu open | /history | populated | T-24 |
| History – empty / search no results / delete confirmation | /history | empty, no-results, confirm-delete | T-24 T-5 |
| Studio – done, dark theme | /studio/:id | done-dark | T-4 T-23 |
| Shared components and states (chips, worker dot, buttons, banners, rows, reject copy, empty state) | — (sheet) | components | T-4 T-5 T-19 |
| Mobile: Studio new, generating, done; Voices; Clone; History; worker offline | as above | as above | as tagged |

## What each UI task builds

- **T-4 Shell:** `App.tsx` routes `/` → `/studio`, `/studio`, `/studio/:id`, `/voices`, `/history` inside a
  layout made of `Sidebar` (logo mark SVG + "voiceloom" wordmark; nav links with the `studio`, `voices` and
  `history` icons; `aria-current="page"` on the active link, drawn as a raised fill with a 3 px ink tab; at
  the foot the worker status card and "Runs on this Mac") and a top bar with breadcrumbs. At ≤ 640 px the
  sidebar becomes the mobile top bar (logo + dot + label) and a bottom tab bar. The status dot polls
  `/api/health`: alive and idle → "Worker ready" (ok dot); alive with state loading, downloading or
  generating → "Loading model" / "Downloading model" / "Generating" (pulsing run dot; the sub-line is the
  engine and queue depth); not alive → "Worker offline" (hollow red ring). Add the tokens CSS from the
  mockup `:root`, and the icon sprite. Mockup: every frame's shell, the "Worker status" row of the
  components sheet, and the mobile frames.
- **T-5 Shared components:** `StatusChip` (all eight statuses plus the done-with-duration variant, icon +
  word), `EmptyState` (block and inline), `WorkerBanner` (offline: "The worker isn't running. New jobs wait
  in the queue and start when it's back. Stop Voiceloom with Ctrl+C and run ./start.sh again."; downloading:
  "Downloading <model>… this happens once." + meter; low disk: "<n> GB free on this disk…"), and
  `ConfirmDialog` (`role="alertdialog"`, focus trap, initial focus on Cancel, Esc closes, `onConfirm` only
  on the danger button). Mockup: the components sheet, the banners in "Studio – over the limit" and
  "Studio – generating", the confirm frames on Voices and History, and "Mobile – worker offline".
- **T-9 VoiceCard + CloneVoiceDialog:** a stock tile (preview toggles to pause + equaliser while playing,
  calling `GET /api/voices/{id}/preview`; a 202 shows a spinner on the button until it's ready) and a
  cloned tile (status chip, "Added …", a ⋯ menu with Rename / Delete voice → ConfirmDialog). The dialog
  follows the clone frames exactly: drop zone → file chip, length meter (reads the duration client-side
  with `HTMLAudioElement`/`AudioContext`; < 10 s or > 90 s is blocked client-side), Name, optional
  transcript, consent (submit disabled until ticked), licence line from the `/api/voices` engine info, and
  the server 422/413 message rendered as the red notice. The reject copy per code is in the components
  sheet.
- **T-10 Voices page:** a page head with "Clone a voice"; a My voices section (or the inline empty state);
  a Stock voices section grouped by language (American English, British English) from `/api/voices`, all
  28 voices, plus the Kokoro licence line. While any voice is `preparing`, poll `/api/voices` (e.g. every
  2 s) and swap the chip to Ready / Failed with no reload. Mockup: "Voices – populated", "Voices – no
  cloned voices", "Mobile – Voices".
- **T-19 SegmentList + SegmentRow:** the five-column ruled row from DESIGN.md. Edit swaps the text for a
  textarea; Save sends `PATCH …/segments/{sid}` for that row only, and Esc restores the original. Regenerate
  sends `POST …/regenerate`. A failed row shows the reason and a Retry button (which calls regenerate). The
  ⋯ menu has "Insert sentence below" (opens an empty edit row below; Save → `POST …/segments` with
  `after_id`) and "Delete sentence" (→ ConfirmDialog). Every action is a real button with an aria-label
  that names the sentence number. Mockup: "Studio – generating" (rows 03 edit, 04 failed, 06 menu) and the
  SegmentRow strip in the components sheet.
- **T-20 Studio page, ScriptEditor, VoicePicker:** the new layout is the doc column (title + ruled script
  editor + counter) beside a 320 px side column (VoicePicker, collapsible Settings with Speed 0.7–1.3× and
  Pause 0–2,000 ms, Generate at 46 px). Generate is disabled for an empty script ("Paste or write a script
  to generate."), no voice ("Pick a voice."), or over the limit ("The script is n characters over the
  20,000 limit…"). Generate → POST → navigate to `/studio/:id` → the header (title, status chip, voice,
  settings, "n / N sentences" + cells, New script, Cancel, Export) and the SegmentList filled live by SSE.
  Cancel → `POST /cancel` → the cancelled chip and notice. Mockup: the first 9 Studio frames and the
  mobile Studio frames.
- **T-23 NarrationPlayer + ExportMenu:** a sticky player bar as in "Studio – done, playing": it plays
  segment audio in order with the pause gap, moves the active block, the playhead, "Sentence n of N" and the
  row streamer, and scrolls the active row into view (respecting reduced motion). The timeline is a
  `role="slider"` with `aria-valuetext`. ExportMenu is disabled with the tooltip until every segment is
  done, then offers WAV, MP3, Timings JSON and SRT as download links to `/api/generations/{id}/export/{fmt}`;
  a 409 renders the "Export needs every sentence done. Not ready: …" notice.
- **T-24 History page:** a page head with search (debounced, sends `q`), then the table as in "History –
  populated": newest first; row actions are play (opens the narration and plays from sentence 1), the
  download menu (only when done), Open (→ `/studio/:id`) and delete (→ ConfirmDialog, then remove the
  row). "Load 50 more" fetches the next page and is disabled when there isn't one. Empty and no-results
  states as drawn. On mobile the rows stack.

## Interactions

- Hover on a row reveals its actions at full opacity. Focus-within does the same, so keyboard users see
  them.
- Esc closes popovers, dialogs and inline edit. Enter in the picker search selects the highlighted voice.
  Arrow keys move through menu items and listbox options.
- Status changes animate only the chip (spinner → check). There are no entrance animations.
- The SSE reconnect is silent. When the stream drops for over 5 s, the header count shows "Reconnecting…"
  in `--ink-3` (not drawn; a text-only change).

## Accessibility

Every icon button has an `aria-label` naming its target ("Play sentence 5"). Status is always icon + word.
The live region announces "Sentence 7 done", "Sentence 4 failed", "Narration complete". The dialogs trap
focus. The timeline is a labelled slider, and the playing row has `aria-current`. Contrast was chosen for AA
in both themes. Streamer highlights always carry dark ink text.

## Assumptions (no human could be asked in this run)

1. Light theme is the default, chosen for the use scene (long writing and listening sessions in ordinary
   indoor light). Dark is provided via `prefers-color-scheme`.
2. No seed data exists for the UI yet. All titles, scripts, voices, dates (7–10 Dec 2026), durations and
   timecodes are synthetic. The timecodes are computed with the spec's rule (pause 300 ms; each segment
   measures its own audio).
3. Stock voice names come from the Kokoro US/UK manifest (Heart, Bella, Nicole, Sarah, Michael, Fenrir,
   Puck, Emma, Isabella, George, Fable, Lewis are shown; the real list is all 28 from `/api/voices`).
   "female/male" is derived from the Kokoro voice id prefix. If the manifest doesn't expose it, drop it.
4. The licence strings shown (Kokoro Apache-2.0; Qwen3-TTS Apache-2.0; Whisper MIT) come from ADR-0001.
   The UI must read them from `/api/voices`, not hardcode them.
5. "Play" in History opens the narration and plays it; there is no separate mini-player on History in v1.
6. The client checks the sample length before upload; the server stays authoritative (422 codes).
7. A preparing cloned voice is visible in the picker but can't be chosen.
8. The low-disk banner uses `VOICELOOM_MIN_FREE_GB` (2 GB) from the health response.
9. The mobile layout (390 px) is a supported but secondary use. The mockup uses container queries so one
   set of CSS draws both widths; the app should use the same breakpoint (640 px) as a media query.
10. The browser preview tool was a headless Chrome screenshot per frame (no interactive browser tool was
    available). Confirm dialogs use `data-initial-focus` rather than `autofocus` in the mockup only, so
    the page doesn't jump on load.

## Open for the reviewer

- Is the spotting-list look (light paper, ink, the single chartreuse streamer) right, or does the owner
  want the dark ElevenLabs-like default? The dark tokens exist either way.
- Row actions at 55% opacity until hover: keep them, or show them at full strength always?
