// Keeps a generation's segments in sync with its SSE stream (ADR-0005).
//
// On every (re)connect the server sends a snapshot: one `generation` event, then one `segment` event per
// segment, all tagged with the same seq. Live events follow with increasing seqs. The reducer:
//   - upserts segments by id, so a replayed snapshot never duplicates a row;
//   - ignores events older than the newest seq it has applied;
//   - once a snapshot is complete (it has seen `total` segments), drops segments the server no longer has;
//   - stops the stream when the generation reaches a terminal status (for `cancelled`, once no segment is
//     still generating). `resume()` opens it again, e.g. after
//     an edit or a regenerate.

import { useCallback, useEffect, useReducer, useState } from 'react'
import { generationEventsUrl } from './client'
import { openEventStream, type StreamMessage } from './sse'
import {
  TERMINAL_GENERATION_STATUSES,
  type Generation,
  type GenerationEventPayload,
  type GenerationStatus,
  type GenerationStreamEvent,
  type Segment,
  type SegmentEventPayload,
} from './types'

export interface GenerationSummary {
  status: GenerationStatus
  done_count: number
  failed_count: number
  total: number
}

export interface GenerationEventsState {
  generationId: string | null
  summary: GenerationSummary | null
  /** Sorted by idx. */
  segments: Segment[]
  /** Newest event seq applied; -1 before any event. */
  lastSeq: number
  /** Set by `open` until the snapshot's `generation` event arrives. */
  awaitingSnapshot: boolean
  /** The snapshot being received: its seq, expected segment count and the ids seen so far. */
  snapshot: { seq: number; total: number; seen: string[] } | null
  /** True once the generation is terminal and the snapshot is settled: the stream can close. */
  stopped: boolean
}

export type GenerationEventsAction =
  | { kind: 'reset'; generationId: string | null; initial?: Generation | null }
  | { kind: 'open' }
  | { kind: 'resume' }
  | { kind: 'event'; event: GenerationStreamEvent }

function summarize(gen: Generation): GenerationSummary {
  const segs = gen.segments ?? []
  return {
    status: gen.status,
    done_count: segs.filter((s) => s.status === 'done').length,
    failed_count: segs.filter((s) => s.status === 'failed').length,
    total: segs.length,
  }
}

export function initialEventsState(
  generationId: string | null,
  initial?: Generation | null,
): GenerationEventsState {
  const segments = initial?.id === generationId && initial ? [...(initial.segments ?? [])] : []
  segments.sort((a, b) => a.idx - b.idx)
  return {
    generationId,
    summary: initial && initial.id === generationId ? summarize(initial) : null,
    segments,
    lastSeq: -1,
    awaitingSnapshot: false,
    snapshot: null,
    stopped: false,
  }
}

const isTerminal = (status: GenerationStatus | undefined) =>
  status !== undefined && TERMINAL_GENERATION_STATUSES.includes(status)

function upsertSegment(
  segments: Segment[],
  generationId: string,
  p: SegmentEventPayload,
): Segment[] {
  if (p.status === 'deleted') return segments.filter((s) => s.id !== p.segment_id)
  const i = segments.findIndex((s) => s.id === p.segment_id)
  const prev = i >= 0 ? segments[i] : undefined
  const next: Segment = {
    id: p.segment_id,
    generation_id: prev?.generation_id ?? generationId,
    idx: p.idx,
    text: p.text ?? prev?.text ?? '',
    status: p.status,
    error: p.error ?? null,
    duration_s: p.duration_s ?? null,
    take: p.take,
    updated_at: prev?.updated_at,
    // The boundary and pause are fixed at create: keep what the REST load gave when an event omits them.
    brk: p.brk !== undefined ? p.brk : (prev?.brk ?? null),
    pause_after_ms: p.pause_after_ms !== undefined ? p.pause_after_ms : (prev?.pause_after_ms ?? null),
  }
  const out = i >= 0 ? segments.map((s, j) => (j === i ? next : s)) : [...segments, next]
  if (!prev || prev.idx !== next.idx) out.sort((a, b) => a.idx - b.idx)
  return out
}

function settle(state: GenerationEventsState): GenerationEventsState {
  const settled = !state.awaitingSnapshot && state.snapshot === null
  // A cancel leaves the running segment `generating` until the worker finishes or discards it; keep listening
  // for that last segment event (the server's stream follows the same rule).
  const cancelPending =
    state.summary?.status === 'cancelled' && state.segments.some((s) => s.status === 'generating')
  return settled && !cancelPending && isTerminal(state.summary?.status) ? { ...state, stopped: true } : state
}

function applyEvent(state: GenerationEventsState, ev: GenerationStreamEvent): GenerationEventsState {
  const seq = ev.seq
  if (seq < state.lastSeq) return state // older than what we already applied
  const next: GenerationEventsState = { ...state, lastSeq: Math.max(state.lastSeq, seq) }

  if (ev.type === 'generation') {
    const d: GenerationEventPayload = ev.data
    next.summary = {
      status: d.status,
      done_count: d.done_count,
      failed_count: d.failed_count,
      total: d.total,
    }
    if (next.awaitingSnapshot) {
      next.awaitingSnapshot = false
      next.snapshot = { seq, total: d.total, seen: [] }
      if (d.total === 0) {
        next.segments = []
        next.snapshot = null
      }
    }
    return settle(next)
  }

  next.segments = upsertSegment(next.segments, state.generationId ?? '', ev.data)
  const snap = next.snapshot
  if (snap && seq === snap.seq) {
    const seen = snap.seen.includes(ev.data.segment_id) ? snap.seen : [...snap.seen, ev.data.segment_id]
    if (seen.length >= snap.total) {
      const keep = new Set(seen)
      next.segments = next.segments.filter((s) => keep.has(s.id))
      next.snapshot = null
    } else {
      next.snapshot = { ...snap, seen }
    }
  } else if (snap && seq > snap.seq) {
    next.snapshot = null // a live event arrived: the snapshot was cut short, keep what we have
  }
  return settle(next)
}

export function generationEventsReducer(
  state: GenerationEventsState,
  action: GenerationEventsAction,
): GenerationEventsState {
  switch (action.kind) {
    case 'reset':
      return initialEventsState(action.generationId, action.initial)
    case 'open':
      return { ...state, awaitingSnapshot: true, snapshot: null }
    case 'resume':
      return { ...state, stopped: false }
    case 'event':
      return applyEvent(state, action.event)
  }
}

/** Turns a raw stream message into a typed event, or null if it is not one we understand. */
export function toStreamEvent(msg: StreamMessage): GenerationStreamEvent | null {
  if (msg.seq === null || typeof msg.data !== 'object' || msg.data === null) return null
  if (msg.type === 'segment' && 'segment_id' in msg.data) {
    return { type: 'segment', seq: msg.seq, data: msg.data as SegmentEventPayload }
  }
  if (msg.type === 'generation' && 'status' in msg.data) {
    return { type: 'generation', seq: msg.seq, data: msg.data as GenerationEventPayload }
  }
  return null
}

export interface UseGenerationEvents {
  summary: GenerationSummary | null
  segments: Segment[]
  connected: boolean
  /** True when the stream was closed because the generation finished. */
  stopped: boolean
  /** Reopen the stream (after an edit, regenerate, insert or delete). */
  resume: () => void
}

export interface UseGenerationEventsOptions {
  EventSourceImpl?: typeof EventSource
  initialRetryMs?: number
}

export function useGenerationEvents(
  generationId: string | null,
  initial?: Generation | null,
  options: UseGenerationEventsOptions = {},
): UseGenerationEvents {
  const [state, dispatch] = useReducer(generationEventsReducer, null, () =>
    initialEventsState(generationId, initial),
  )
  const [connected, setConnected] = useState(false)
  const { EventSourceImpl, initialRetryMs } = options

  // A different generation (or its first REST load) starts from scratch.
  const lateInitial = !!initial && initial.id === generationId && state.summary === null && state.lastSeq < 0
  if (state.generationId !== generationId || lateInitial) {
    dispatch({ kind: 'reset', generationId, initial })
  }

  const stopped = state.stopped
  useEffect(() => {
    if (!generationId || stopped) return
    const stream = openEventStream(
      generationEventsUrl(generationId),
      {
        onOpen: () => {
          setConnected(true)
          dispatch({ kind: 'open' })
        },
        onDisconnect: () => setConnected(false),
        onMessage: (msg) => {
          const event = toStreamEvent(msg)
          if (event) dispatch({ kind: 'event', event })
        },
      },
      { eventTypes: ['generation', 'segment'], EventSourceImpl, initialRetryMs },
    )
    return () => stream.close()
  }, [generationId, stopped, EventSourceImpl, initialRetryMs])

  const resume = useCallback(() => dispatch({ kind: 'resume' }), [])

  return { summary: state.summary, segments: state.segments, connected, stopped, resume }
}
