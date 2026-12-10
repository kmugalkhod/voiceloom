import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Generation, GenerationEventPayload, Segment, SegmentEventPayload } from './types'
import {
  generationEventsReducer,
  initialEventsState,
  useGenerationEvents,
  type GenerationEventsState,
} from './useGenerationEvents'

type Listener = (ev: MessageEvent) => void

class FakeEventSource {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSED = 2
  static instances: FakeEventSource[] = []

  readonly url: string
  readyState = FakeEventSource.CONNECTING
  onopen: ((ev: Event) => void) | null = null
  onerror: ((ev: Event) => void) | null = null
  private listeners = new Map<string, Listener[]>()

  constructor(url: string) {
    this.url = url
    FakeEventSource.instances.push(this)
  }

  addEventListener(type: string, fn: Listener) {
    this.listeners.set(type, [...(this.listeners.get(type) ?? []), fn])
  }

  close() {
    this.readyState = FakeEventSource.CLOSED
  }

  // --- test controls ---
  open() {
    this.readyState = FakeEventSource.OPEN
    this.onopen?.(new Event('open'))
  }

  emit(type: 'segment' | 'generation', data: object, seq: number) {
    const ev = new MessageEvent(type, { data: JSON.stringify(data), lastEventId: String(seq) })
    for (const fn of this.listeners.get(type) ?? []) fn(ev)
  }

  drop() {
    this.readyState = FakeEventSource.CLOSED
    this.onerror?.(new Event('error'))
  }

  static latest(): FakeEventSource {
    const es = FakeEventSource.instances.at(-1)
    if (!es) throw new Error('no EventSource opened')
    return es
  }
}

const ES = FakeEventSource as unknown as typeof EventSource
const GEN = '01JF0000000000000000000000'

function seg(n: number, status: SegmentEventPayload['status'], extra: Partial<SegmentEventPayload> = {}) {
  return {
    segment_id: `S${n}`,
    idx: n,
    status,
    take: 1,
    duration_s: status === 'done' ? 1.5 : null,
    error: null,
    ...extra,
  } satisfies SegmentEventPayload
}

function gen(status: GenerationEventPayload['status'], done: number, total: number, failed = 0) {
  return { status, done_count: done, failed_count: failed, total } satisfies GenerationEventPayload
}

function initialGeneration(): Generation {
  return {
    id: GEN,
    title: 'Five',
    voice_id: 'kokoro:af_heart',
    text: 'One. Two. Three.',
    settings: { pause_ms: 300 },
    status: 'queued',
    created_at: '2026-12-10T00:00:00Z',
    updated_at: '2026-12-10T00:00:00Z',
    segments: [1, 2, 3].map((n) => ({
      id: `S${n}`,
      generation_id: GEN,
      idx: n,
      text: ['One.', 'Two.', 'Three.'][n - 1],
      status: 'queued' as const,
      error: null,
      duration_s: null,
      take: 1,
    })),
  }
}

/** Sends a server snapshot: the generation event, then one segment event per segment, all at `seq`. */
function sendSnapshot(es: FakeEventSource, seq: number, g: GenerationEventPayload, segs: SegmentEventPayload[]) {
  es.emit('generation', g, seq)
  for (const s of segs) es.emit('segment', s, seq)
}

describe('useGenerationEvents', () => {
  beforeEach(() => {
    FakeEventSource.instances = []
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('applies the snapshot, then live events, to the segment statuses', () => {
    const { result } = renderHook(() =>
      useGenerationEvents(GEN, initialGeneration(), { EventSourceImpl: ES, initialRetryMs: 10 }),
    )
    const es = FakeEventSource.latest()
    expect(es.url).toBe(`/api/generations/${GEN}/events`)

    act(() => {
      es.open()
      sendSnapshot(es, 4, gen('generating', 1, 3), [seg(1, 'done'), seg(2, 'generating'), seg(3, 'queued')])
    })
    expect(result.current.connected).toBe(true)
    expect(result.current.segments.map((s) => s.status)).toEqual(['done', 'generating', 'queued'])
    expect(result.current.segments.map((s) => s.text)).toEqual(['One.', 'Two.', 'Three.'])

    act(() => {
      es.emit('segment', seg(2, 'done'), 5)
      es.emit('generation', gen('generating', 2, 3), 6)
      es.emit('segment', seg(3, 'generating'), 7)
    })
    expect(result.current.segments.map((s) => s.status)).toEqual(['done', 'done', 'generating'])
    expect(result.current.segments[1].duration_s).toBe(1.5)
    expect(result.current.summary).toEqual(gen('generating', 2, 3))
    expect(result.current.stopped).toBe(false)
  })

  it('does not duplicate segments when it reconnects and gets the snapshot again', () => {
    const { result } = renderHook(() =>
      useGenerationEvents(GEN, initialGeneration(), { EventSourceImpl: ES, initialRetryMs: 10 }),
    )
    const first = FakeEventSource.latest()
    act(() => {
      first.open()
      sendSnapshot(first, 2, gen('generating', 0, 3), [seg(1, 'generating'), seg(2, 'queued'), seg(3, 'queued')])
      first.emit('segment', seg(1, 'done'), 3)
    })

    act(() => {
      first.drop()
    })
    expect(result.current.connected).toBe(false)
    act(() => {
      vi.advanceTimersByTime(10)
    })
    expect(FakeEventSource.instances).toHaveLength(2)
    const second = FakeEventSource.latest()
    expect(second).not.toBe(first)

    act(() => {
      second.open()
      sendSnapshot(second, 5, gen('generating', 2, 3), [seg(1, 'done'), seg(2, 'done'), seg(3, 'generating')])
    })
    expect(result.current.segments.map((s) => s.id)).toEqual(['S1', 'S2', 'S3'])
    expect(result.current.segments.map((s) => s.status)).toEqual(['done', 'done', 'generating'])

    // A stale event from the old connection is ignored.
    act(() => {
      second.emit('segment', seg(2, 'queued'), 3)
    })
    expect(result.current.segments[1].status).toBe('done')
  })

  it('stops the stream once the generation is terminal, and resume() reopens it', () => {
    const { result } = renderHook(() =>
      useGenerationEvents(GEN, initialGeneration(), { EventSourceImpl: ES, initialRetryMs: 10 }),
    )
    const es = FakeEventSource.latest()
    act(() => {
      es.open()
      sendSnapshot(es, 6, gen('done', 3, 3), [seg(1, 'done'), seg(2, 'done'), seg(3, 'done')])
    })
    expect(result.current.stopped).toBe(true)
    expect(es.readyState).toBe(FakeEventSource.CLOSED)
    expect(FakeEventSource.instances).toHaveLength(1)

    act(() => result.current.resume())
    expect(FakeEventSource.instances).toHaveLength(2)
    const again = FakeEventSource.latest()
    act(() => {
      again.open()
      sendSnapshot(again, 8, gen('generating', 2, 3), [
        seg(1, 'done'),
        seg(2, 'queued', { take: 1, text: 'Two, edited.' }),
        seg(3, 'done'),
      ])
    })
    expect(result.current.stopped).toBe(false)
    expect(result.current.segments[1]).toMatchObject({ status: 'queued', text: 'Two, edited.' })
  })
})

describe('useGenerationEvents: cancel', () => {
  beforeEach(() => {
    FakeEventSource.instances = []
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('keeps the stream open after a cancel until the generating segment settles, then stops', () => {
    const { result } = renderHook(() =>
      useGenerationEvents(GEN, initialGeneration(), { EventSourceImpl: ES, initialRetryMs: 10 }),
    )
    const es = FakeEventSource.latest()
    act(() => {
      es.open()
      sendSnapshot(es, 4, gen('generating', 1, 3), [seg(1, 'done'), seg(2, 'generating'), seg(3, 'queued')])
      es.emit('generation', gen('cancelled', 1, 3), 5)
    })
    expect(result.current.summary?.status).toBe('cancelled')
    expect(result.current.stopped).toBe(false)
    expect(es.readyState).not.toBe(FakeEventSource.CLOSED)

    act(() => {
      es.emit('segment', seg(2, 'queued'), 6) // the worker discards the cancelled take
    })
    expect(result.current.segments.map((s) => s.status)).toEqual(['done', 'queued', 'queued'])
    expect(result.current.stopped).toBe(true)
    expect(es.readyState).toBe(FakeEventSource.CLOSED)
  })
})

describe('generationEventsReducer', () => {
  function withSnapshot(state: GenerationEventsState, seq: number, segs: SegmentEventPayload[]) {
    let s = generationEventsReducer(state, { kind: 'open' })
    s = generationEventsReducer(s, {
      kind: 'event',
      event: { type: 'generation', seq, data: gen('generating', 0, segs.length) },
    })
    for (const data of segs) s = generationEventsReducer(s, { kind: 'event', event: { type: 'segment', seq, data } })
    return s
  }

  it('drops segments a completed snapshot no longer lists (deleted while disconnected)', () => {
    const start = initialEventsState(GEN, initialGeneration())
    const s = withSnapshot(start, 9, [seg(1, 'done'), seg(3, 'queued')])
    expect(s.segments.map((x) => x.id)).toEqual(['S1', 'S3'])
  })

  it('inserts a new segment in idx order and removes a deleted one', () => {
    let s = withSnapshot(initialEventsState(GEN, initialGeneration()), 3, [
      seg(1, 'done'),
      seg(2, 'done'),
      seg(3, 'done'),
    ])
    s = generationEventsReducer(s, {
      kind: 'event',
      event: { type: 'segment', seq: 4, data: { ...seg(9, 'queued', { text: 'Inserted.' }), idx: 1.5 } },
    })
    expect(s.segments.map((x) => x.id)).toEqual(['S1', 'S9', 'S2', 'S3'])
    expect(s.segments[1].text).toBe('Inserted.')
    s = generationEventsReducer(s, { kind: 'event', event: { type: 'segment', seq: 5, data: seg(2, 'deleted') } })
    expect(s.segments.map((x) => x.id)).toEqual(['S1', 'S9', 'S3'])
  })

  it('keeps brk and pause_after_ms from the REST load through the snapshot replay (FR-20)', () => {
    const paced = initialGeneration()
    const pauses: [NonNullable<Segment['brk']>, number][] = [
      ['paragraph', 900],
      ['ellipsis', 800],
      ['end', 0],
    ]
    paced.segments = paced.segments?.map((x, i) => ({ ...x, brk: pauses[i][0], pause_after_ms: pauses[i][1] }))
    // an older server sends segment events without brk / pause_after_ms
    const s = withSnapshot(initialEventsState(GEN, paced), 4, [seg(1, 'done'), seg(2, 'done'), seg(3, 'queued')])
    expect(s.segments.map((x) => [x.brk, x.pause_after_ms])).toEqual([
      ['paragraph', 900],
      ['ellipsis', 800],
      ['end', 0],
    ])
  })

  it('takes brk and pause_after_ms from the event for a live-inserted row, null for legacy rows', () => {
    let s = withSnapshot(initialEventsState(GEN, initialGeneration()), 3, [seg(1, 'done'), seg(2, 'done')])
    expect(s.segments.map((x) => [x.brk, x.pause_after_ms])).toEqual([
      [null, null],
      [null, null],
    ])
    s = generationEventsReducer(s, {
      kind: 'event',
      event: {
        type: 'segment',
        seq: 4,
        data: { ...seg(9, 'queued', { text: 'Is it new?', brk: 'question', pause_after_ms: 450 }), idx: 1.5 },
      },
    })
    expect(s.segments[1]).toMatchObject({ id: 'S9', brk: 'question', pause_after_ms: 450 })
  })
})
