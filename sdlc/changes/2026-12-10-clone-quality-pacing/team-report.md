# Team report: 2026-12-10-clone-quality-pacing

Integration branch: `team/2026-12-10-clone-quality-pacing` · finished 2026-12-10T07:48:47Z

Tasks done: 17/17 · escalated: 0 · integration verify: PASS

| Task | Title | Developer | QA | QA rounds | Status |
|---|---|---|---|---|---|
| T-1 | Schema columns, idempotent migrate(), store signatures | dev-1 | qa-1 | 0 | Done |
| T-2 | New settings and Qwen3 revision resolution in config | dev-1 | qa-1 | 0 | Done |
| T-3 | Engine protocol: TranscriptWord, words, seed kwarg; fake and Kokoro | dev-1 | qa-1 | 0 | Done |
| T-4 | Pure sentence/window picker in voiceloom/voice/reference.py | dev-2 | lead | 0 | Done |
| T-5 | Whisper word timestamps and the prepare_voice rewrite | dev-1 | qa-1 | 0 | Done |
| T-6 | Voice reference API: prepare, get/set reference, reference audio | dev-1 | qa-1 | 0 | Done |
| T-7 | Qwen3 engine: revision, sampling kwargs, seed, LANG_CODES | dev-1 | qa-1 | 0 | Done |
| T-8 | Worker passes seed + take − 1 to synthesis, and the seed to preview | dev-1 | qa-1 | 0 | Done |
| T-9 | bench.py --compare and the CLAUDE.md re-prepare note | dev-1 | lead | 0 | Done |
| T-10 | split_script with Piece/BOUNDARY_KINDS, and text/pacing.py | dev-2 | qa-1 | 0 | Done |
| T-11 | Generation create with pieces and pauses; segment edit and insert rules | dev-2 | qa-1 | 0 | Done |
| T-12 | Exports: a pause per joint, sentence spans, SRT per sentence, version 3 | dev-2 | qa-1 | 0 | Done |
| T-13 | Frontend API types and client for the new segment and voice fields | dev-2 | qa-1 | 0 | Done |
| T-14 | Pause markers between Studio rows and the 'Part n of N' label | dev-2 | qa-1 | 1 | Done |
| T-15 | NarrationPlayer per-segment pauses and the 'Sentence pause' slider | dev-2 | qa-1 | 1 | Done |
| T-16 | ReferencePanel component hosted in VoiceCard, with the outdated hint | dev-1 | qa-1 | 0 | Done |
| T-17 | Re-pick with an out-of-range start_sentence on a voice without transcript.json (every voice prepared before this change) answers 202, and the job then marks the previously ready voice 'failed' until Prepare again. FR-6 says out of range answers 422. Either answer 409/422 when there is no transcript yet, or have the job keep the voice ready with its old reference when the index is bad. | dev-1 | qa-1 | 0 | Done |

| Agent | Role | Runs | Cost (est.) |
|---|---|---|---|
| designer | designer | 0 | $0.00 |
| dev-1 | developer | 0 | $0.00 |
| dev-2 | developer | 0 | $0.00 |
| qa-1 | qa | 0 | $0.00 |
