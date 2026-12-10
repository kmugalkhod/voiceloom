# Team report: 2026-12-09-voice-studio-v1

Integration branch: `team/2026-12-09-voice-studio-v1` · finished 2026-12-10T03:57:44Z

Tasks done: 37/37 · escalated: 0 · integration verify: PASS

| Task | Title | Developer | QA | QA rounds | Status |
|---|---|---|---|---|---|
| T-1 | Backend skeleton with settings and core interfaces | dev-1 | qa-1 | 0 | Done |
| T-2 | Frontend tooling skeleton | dev-2 | lead | 3 | Done |
| T-3 | API app shell, security middleware and health | dev-1 | qa-1 | 0 | Done |
| T-4 | Shell and shared components match the approved design | dev-2 | qa-1 | 0 | Done |
| T-5 | Shared status, empty-state, banner and confirm components | dev-2 | qa-1 | 0 | Done |
| T-6 | Engine registry, stock voice manifest and fake engine | dev-1 | lead | 0 | Done |
| T-7 | Audio IO and sample validation | dev-1 | lead | 0 | Done |
| T-8 | Voices REST API: list, preview, clone, rename, delete | dev-2 | qa-1 | 1 | Done |
| T-9 | VoiceCard and CloneVoiceDialog | dev-2 | qa-1 | 0 | Done |
| T-10 | Voices page | dev-1 | qa-1 | 1 | Done |
| T-11 | SQLite metadata store and event append | dev-1 | qa-1 | 0 | Done |
| T-12 | SQLite job queue and blob stores | dev-1 | qa-1 | 0 | Done |
| T-13 | Deterministic sentence splitter | dev-1 | qa-1 | 0 | Done |
| T-14 | Worker: engine manager, handlers and runner | dev-1 | qa-1 | 0 | Done |
| T-15 | SSE progress stream | dev-1 | qa-1 | 0 | Done |
| T-16 | Generations REST API: create, get, list/search, cancel, delete | dev-2 | qa-1 | 0 | Done |
| T-17 | Segments REST API: edit, regenerate, insert, delete | dev-2 | qa-1 | 0 | Done |
| T-18 | Frontend API client, types and SSE hook | dev-2 | lead | 0 | Done |
| T-19 | SegmentList and SegmentRow | dev-2 | qa-1 | 0 | Done |
| T-20 | Studio page with ScriptEditor and VoicePicker | dev-1 | qa-1 | 0 | Done |
| T-21 | Export builder | dev-1 | lead | 0 | Done |
| T-22 | Exports REST API | dev-2 | qa-1 | 0 | Done |
| T-23 | NarrationPlayer and ExportMenu | dev-1 | qa-1 | 0 | Done |
| T-24 | History page | dev-2 | qa-1 | 0 | Done |
| T-25 | MCP server (stdio) over the REST API | dev-1 | qa-1 | 0 | Done |
| T-26 | Real MLX engine adapters, engine tests and bench | dev-1 | qa-1 | 0 | Done |
| T-27 | Run and ship: devserver, start.sh, Dockerfile, docs | dev-1 | qa-1 | 0 | Done |
| T-28 | commands.start (sdlc.yaml) runs voiceloom.devserver, which does not exist yet, so QA cannot start the real app; no browser tool (mcp__playwright absent, Python Playwright not installed) either | dev-2 | qa-1 | 0 | Done |
| T-29 | prepare_voice: always cut a short reference window (~VOICELOOM_CLONE_REF_S, default 15 s) for the clone engine, even when the user typed a transcript. Use the Whisper segment timestamps to pick the window and take ref_text from those same Whisper segments. Keep the typed transcript only as stored metadata. Add a test: a 60 s sample with a typed transcript gives ref.wav of at most 15 s plus about 1 s, and a matching ref_text. Record it in plan.md Deviations. | dev-1 | qa-1 | 0 | Done |
| T-30 | The QA app serves no UI: commands.start (voiceloom.devserver) only serves frontend/dist if it already exists, and nothing builds it before start, so GET / and /studio return 404 at :8600 | dev-2 | qa-1 | 0 | Done |
| T-31 | Add 'playwright>=1.56,<2' to the dev extra in pyproject.toml (the human approved this on F-6: A). Chromium 1243 is already cached in ~/Library/Caches/ms-playwright. If the installed playwright version needs a different browser build, add a note to the README instead of downloading in verify. Record it in plan.md under Dependencies, then confirm 'python3 .sdlc/bin/fidelity.py --help' no longer says Playwright is missing. | dev-2 | qa-1 | 0 | Done |
| T-32 | Add scripts/seed.py: create demo data through the REST API for every state the mockup frames show (a done generation, one generating, one partial or failed, cloned voices preparing, ready and failed, and history rows), using the fake engine with VOICELOOM_FAKE_DELAY_S so 'generating' stays visible. Take {url} as its argument. Document the command for sdlc.yaml commands.seed in plan.md; the human sets that setting (F-9). Add a test that runs it against the app fixture. | dev-1 | qa-1 | 1 | Done |
| T-33 | Add GET /api/segments/{sid}/audio (spec Data and interfaces): stream the segment's current take as audio/wav from the blob store, 404 for unknown or deleted segments or no audio yet, 422 for a non-ULID id. Also GET /api/voices/{id}/preview stays as built in T-8. Add tests in tests/test_api_segments.py. | dev-2 | qa-1 | 0 | Done |
| T-34 | pick_reference_window: when one Whisper segment is longer than VOICELOOM_CLONE_REF_S + 1 s, the audio is cut at the limit but its full text is kept as ref_text, so the reference audio and ref_text no longer match (Qwen3-TTS cloning expects a matching transcript; Whisper segments can run up to ~30 s in unbroken speech) | dev-1 | qa-1 | 0 | Done |
| T-35 | After POST /cancel the unstarted segments keep status 'queued' while the generation is 'cancelled' (spec segment statuses have no 'cancelled'). The Studio (T-20) must show those rows as Cancelled (StatusChip has a 'cancelled' state) rather than Queued with a spinner, or the API should mark them cancelled; decide and make it consistent | dev-1 | qa-1 | 0 | Done |
| T-36 | ExportMenu labels MP3 as '192 kbps' (from the mockup), but GET /api/generations/{id}/export/mp3 returns a 160 kbps MPEG-2 layer III file at 24 kHz (160 kbps is the MPEG-2 maximum at that sample rate). Either the copy or the encoder setting should change. | dev-2 | qa-1 | 0 | Done |
| T-37 | No way to choose the light theme. DESIGN.md says the theme is the user's choice (dark default, light via [data-theme=light], optional System), and the mockup has a 'Studio – done, light theme' frame, but nothing in the app sets data-theme and there is no theme setting. The frame scores 0.55-0.68 and passes only on the T-23 placeholder sign-off. | dev-1 | qa-1 | 0 | Done |

| Agent | Role | Runs | Cost (est.) |
|---|---|---|---|
| architect | architect | 1 | $0.80 |
| designer | designer | 0 | $0.00 |
| dev-1 | developer | 0 | $0.00 |
| dev-2 | developer | 0 | $0.00 |
| planner | planner | 2 | $3.31 |
| qa-1 | qa | 0 | $0.00 |
