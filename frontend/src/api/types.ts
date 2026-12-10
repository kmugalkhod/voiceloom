// Data shapes of the REST API and the SSE stream (spec "Data and interfaces", ADR-0005).

export type Ulid = string

export type VoiceKind = 'stock' | 'cloned'
export type VoiceStatus = 'preparing' | 'ready' | 'failed'

export interface Voice {
  /** Stock voices use the engine manifest id, cloned voices a ULID. */
  id: string
  name: string
  kind: VoiceKind
  engine: string
  engine_voice_id?: string | null
  language: string
  status: VoiceStatus
  transcript?: string | null
  error?: string | null
  licence?: string | null
  created_at?: string | null
  deleted_at?: string | null
  /** The words of the reference clip (cloned voices). */
  ref_text?: string | null
  /** Prepared before sentence-based references: "Prepare again" improves it (FR-8). */
  reference_outdated?: boolean
}

export interface ReferenceSentence {
  index: number
  start_s: number
  end_s: number
  text: string
}

/** `GET /api/voices/{id}/reference` (FR-7). */
export interface Reference {
  ref_text: string
  start_s: number
  end_s: number
  method: 'sentences' | 'segments'
  start_sentence: number | null
  end_sentence: number | null
  /** null when the sample has no sentence list yet (an older voice). */
  sentences: ReferenceSentence[] | null
}

/** The boundary after a segment (FR-14). */
export type BoundaryKind = 'sentence' | 'question' | 'ellipsis' | 'clause' | 'line' | 'paragraph' | 'end'

export type SegmentStatus = 'queued' | 'generating' | 'done' | 'failed'

export interface Segment {
  id: Ulid
  generation_id: Ulid
  idx: number
  text: string
  status: SegmentStatus
  error: string | null
  duration_s: number | null
  take: number
  updated_at?: string
  /** Script-paced segments only; null for narrations made before script pacing. */
  brk?: BoundaryKind | null
  /** Silence after this segment, fixed at create; null for legacy segments (they use settings.pause_ms). */
  pause_after_ms?: number | null
}

export type GenerationStatus = 'queued' | 'generating' | 'done' | 'partial' | 'failed' | 'cancelled'

export const TERMINAL_GENERATION_STATUSES: readonly GenerationStatus[] = [
  'done',
  'partial',
  'failed',
  'cancelled',
]

export interface GenerationSettings {
  /** 0.7 to 1.3, where the engine supports it. */
  speed?: number
  /** Sentence pause, 0 to 2000 ms (FR-15). Legacy narrations use it between every pair of sentences (default 300). */
  pause_ms?: number
  /** Set by the server on narrations created with script-aware pacing. */
  pacing?: 'script'
}

export interface Generation {
  id: Ulid
  title: string
  voice_id: string
  text: string
  settings: GenerationSettings
  status: GenerationStatus
  created_at: string
  updated_at: string
  /** Present on create and on detail. */
  segments?: Segment[]
  /** History rows carry these summaries. */
  voice_name?: string | null
  /** The voice was deleted after this narration was made (FR-5); history still shows its name. */
  voice_deleted?: boolean
  segment_count?: number
  total_duration_s?: number | null
}

export interface Page<T> {
  items: T[]
  page: number
  page_size: number
  total: number
}

export interface CreateGenerationRequest {
  title?: string
  text: string
  voice_id: string
  settings?: GenerationSettings
}

export interface CreateVoiceRequest {
  file: Blob
  name: string
  consent: true
  transcript?: string
  /** File name sent with the upload; defaults to "sample". */
  filename?: string
}

export type ExportFormat = 'wav' | 'mp3' | 'json' | 'srt'

export type WorkerState = 'idle' | 'downloading' | 'loading' | 'generating'

export interface Health {
  api: 'ok'
  version: string
  worker: {
    alive: boolean
    status: 'online' | 'offline'
    last_seen: string | null
    state: WorkerState | null
    current_job_id: string | null
  }
  loaded_engine: string | null
  queue_depth: number
  disk_free_gb: number
  disk_low: boolean
}

/** The one error body every endpoint uses: `{"error": {code, message, details?}}`. */
export interface ErrorBody {
  error: {
    code: string
    message: string
    details?: unknown
  }
}

// --- SSE events (`GET /api/generations/{id}/events`) ---

/** `segment` event payload. `text` is only sent for segments the client may not know yet (insert, edit). */
export interface SegmentEventPayload {
  segment_id: Ulid
  idx: number
  status: SegmentStatus | 'deleted'
  take: number
  duration_s: number | null
  error: string | null
  text?: string
  /** Script pacing (FR-16); null for legacy rows. Older servers omit them. */
  brk?: BoundaryKind | null
  pause_after_ms?: number | null
}

/** `generation` event payload. */
export interface GenerationEventPayload {
  status: GenerationStatus
  done_count: number
  failed_count: number
  total: number
}

export type GenerationStreamEvent =
  | { type: 'segment'; seq: number; data: SegmentEventPayload }
  | { type: 'generation'; seq: number; data: GenerationEventPayload }
