// Typed fetch wrappers for every REST endpoint. Non-2xx responses throw ApiError.

import type {
  CreateGenerationRequest,
  CreateVoiceRequest,
  ErrorBody,
  ExportFormat,
  Generation,
  Health,
  Page,
  Reference,
  Segment,
  Voice,
} from './types'

export const API_BASE = '/api'

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly details?: unknown

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

export function isApiError(value: unknown): value is ApiError {
  return value instanceof ApiError
}

function isErrorBody(value: unknown): value is ErrorBody {
  if (typeof value !== 'object' || value === null || !('error' in value)) return false
  const err = (value as { error: unknown }).error
  return (
    typeof err === 'object' &&
    err !== null &&
    typeof (err as { code?: unknown }).code === 'string' &&
    typeof (err as { message?: unknown }).message === 'string'
  )
}

async function toApiError(res: Response): Promise<ApiError> {
  let body: unknown = null
  try {
    body = await res.json()
  } catch {
    // Not JSON (a proxy error page, an empty body): fall back to the HTTP status.
  }
  if (isErrorBody(body)) {
    return new ApiError(res.status, body.error.code, body.error.message, body.error.details)
  }
  const text = res.statusText || `HTTP ${res.status}`
  return new ApiError(res.status, 'http_error', text)
}

type Method = 'GET' | 'POST' | 'PATCH' | 'DELETE'

interface RequestOptions {
  json?: unknown
  form?: FormData
  signal?: AbortSignal
}

async function send(method: Method, path: string, opts: RequestOptions = {}): Promise<Response> {
  const init: RequestInit = { method, signal: opts.signal, headers: { Accept: 'application/json' } }
  if (opts.json !== undefined) {
    init.headers = { ...init.headers, 'Content-Type': 'application/json' }
    init.body = JSON.stringify(opts.json)
  } else if (opts.form) {
    init.body = opts.form // the browser sets the multipart boundary
  }
  let res: Response
  try {
    res = await fetch(`${API_BASE}${path}`, init)
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') throw err
    throw new ApiError(0, 'network_error', 'Voiceloom is not reachable. Is it running?')
  }
  if (!res.ok) throw await toApiError(res)
  return res
}

async function request<T>(method: Method, path: string, opts?: RequestOptions): Promise<T> {
  const res = await send(method, path, opts)
  if (res.status === 204) return undefined as T
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

const enc = encodeURIComponent

// --- Voices ---

export function listVoices(signal?: AbortSignal): Promise<Voice[]> {
  return request('GET', '/voices', { signal })
}

/** Clone a voice: 202 with the voice in `preparing`. */
export function createVoice(req: CreateVoiceRequest): Promise<Voice> {
  const form = new FormData()
  form.append('file', req.file, req.filename ?? 'sample')
  form.append('name', req.name)
  form.append('consent', 'true')
  if (req.transcript) form.append('transcript', req.transcript)
  return request('POST', '/voices', { form })
}

export function renameVoice(id: string, name: string): Promise<Voice> {
  return request('PATCH', `/voices/${enc(id)}`, { json: { name } })
}

export function deleteVoice(id: string): Promise<void> {
  return request('DELETE', `/voices/${enc(id)}`)
}

export function voicePreviewUrl(id: string): string {
  return `${API_BASE}/voices/${enc(id)}/preview`
}

/** `ready` with the WAV blob, or `pending` while the worker renders it (202). */
export async function fetchVoicePreview(
  id: string,
  signal?: AbortSignal,
): Promise<{ state: 'ready'; blob: Blob } | { state: 'pending' }> {
  const res = await send('GET', `/voices/${enc(id)}/preview`, { signal })
  if (res.status === 202) return { state: 'pending' }
  return { state: 'ready', blob: await res.blob() }
}

/** Prepare a cloned voice again from its stored sample (FR-5): 202 with the voice in `preparing`. */
export function prepareVoice(id: string): Promise<Voice> {
  return request('POST', `/voices/${enc(id)}/prepare`)
}

export function getReference(id: string, signal?: AbortSignal): Promise<Reference> {
  return request('GET', `/voices/${enc(id)}/reference`, { signal })
}

/** Pick the reference again starting at sentence `startSentence` (FR-6): the voice in `preparing`. */
export function setReferenceStart(id: string, startSentence: number): Promise<Voice> {
  return request('POST', `/voices/${enc(id)}/reference`, { json: { start_sentence: startSentence } })
}

export function referenceAudioUrl(id: string): string {
  return `${API_BASE}/voices/${enc(id)}/reference/audio`
}

// --- Generations ---

export function createGeneration(req: CreateGenerationRequest): Promise<Generation> {
  return request('POST', '/generations', { json: req })
}

export function listGenerations(
  params: { page?: number; q?: string } = {},
  signal?: AbortSignal,
): Promise<Page<Generation>> {
  const qs = new URLSearchParams()
  if (params.page !== undefined) qs.set('page', String(params.page))
  if (params.q) qs.set('q', params.q)
  const suffix = qs.toString() ? `?${qs}` : ''
  return request('GET', `/generations${suffix}`, { signal })
}

export function getGeneration(id: string, signal?: AbortSignal): Promise<Generation> {
  return request('GET', `/generations/${enc(id)}`, { signal })
}

export function deleteGeneration(id: string): Promise<void> {
  return request('DELETE', `/generations/${enc(id)}`)
}

export function cancelGeneration(id: string): Promise<Generation> {
  return request('POST', `/generations/${enc(id)}/cancel`)
}

export function generationEventsUrl(id: string): string {
  return `${API_BASE}/generations/${enc(id)}/events`
}

// --- Segments ---

export function editSegment(generationId: string, segmentId: string, text: string): Promise<Segment> {
  return request('PATCH', `/generations/${enc(generationId)}/segments/${enc(segmentId)}`, {
    json: { text },
  })
}

export function regenerateSegment(generationId: string, segmentId: string): Promise<Segment> {
  return request('POST', `/generations/${enc(generationId)}/segments/${enc(segmentId)}/regenerate`)
}

export function insertSegment(
  generationId: string,
  text: string,
  afterId?: string | null,
): Promise<Segment> {
  const body: { text: string; after_id?: string } = { text }
  if (afterId) body.after_id = afterId
  return request('POST', `/generations/${enc(generationId)}/segments`, { json: body })
}

export function deleteSegment(generationId: string, segmentId: string): Promise<void> {
  return request('DELETE', `/generations/${enc(generationId)}/segments/${enc(segmentId)}`)
}

/** `take` busts the browser cache after a regenerate. */
export function segmentAudioUrl(segmentId: string, take?: number): string {
  const base = `${API_BASE}/segments/${enc(segmentId)}/audio`
  return take === undefined ? base : `${base}?take=${take}`
}

// --- Exports ---

export function exportUrl(generationId: string, format: ExportFormat): string {
  return `${API_BASE}/generations/${enc(generationId)}/export/${format}`
}

/** Fetch an export file. A 409 (segments not ready) throws ApiError with the not-ready list in `details`. */
export async function fetchExport(
  generationId: string,
  format: ExportFormat,
  signal?: AbortSignal,
): Promise<Blob> {
  const res = await send('GET', `/generations/${enc(generationId)}/export/${format}`, { signal })
  return res.blob()
}

// --- Health ---

export function getHealth(signal?: AbortSignal): Promise<Health> {
  return request('GET', '/health', { signal })
}
