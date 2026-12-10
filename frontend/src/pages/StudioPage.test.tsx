import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Generation, Health, Voice } from '../api/types'
import { HealthProvider } from '../api/useHealth'
import { StudioPage, formatPause, formatSpeed } from './StudioPage'

// --- fakes ---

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
  open() {
    this.readyState = FakeEventSource.OPEN
    this.onopen?.(new Event('open'))
  }
  emit(type: 'segment' | 'generation', data: object, seq: number) {
    const ev = new MessageEvent(type, { data: JSON.stringify(data), lastEventId: String(seq) })
    for (const fn of this.listeners.get(type) ?? []) fn(ev)
  }
  static latest(): FakeEventSource {
    const es = FakeEventSource.instances.at(-1)
    if (!es) throw new Error('no EventSource opened')
    return es
  }
}

const GEN = '01JF0000000000000000000GEN'

const VOICES: Voice[] = [
  { id: 'kokoro:af_heart', name: 'Heart', kind: 'stock', engine: 'kokoro', engine_voice_id: 'af_heart', language: 'en-us', status: 'ready', licence: 'Apache-2.0' },
  { id: 'kokoro:bf_emma', name: 'Emma', kind: 'stock', engine: 'kokoro', engine_voice_id: 'bf_emma', language: 'en-gb', status: 'ready', licence: 'Apache-2.0' },
  { id: '01JFVOICEPREP', name: 'Kunal – laptop', kind: 'cloned', engine: 'qwen3tts', language: 'en', status: 'preparing' },
]

function health(alive = true): Health {
  return {
    api: 'ok',
    version: '0.1.0',
    worker: { alive, status: alive ? 'online' : 'offline', last_seen: null, state: alive ? 'idle' : null, current_job_id: null },
    loaded_engine: null,
    queue_depth: 0,
    disk_free_gb: 100,
    disk_low: false,
  }
}

function generation(extra: Partial<Generation> = {}): Generation {
  return {
    id: GEN,
    title: 'Skerryvore – episode 1',
    voice_id: 'kokoro:af_heart',
    text: 'One. Two. Three.',
    settings: { speed: 1, pause_ms: 300 },
    status: 'queued',
    created_at: '2026-12-10T10:00:00Z',
    updated_at: '2026-12-10T10:00:00Z',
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
    ...extra,
  }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

interface Api {
  alive?: boolean
  detail?: Response | (() => Response)
}

let calls: { method: string; url: string; body?: unknown }[] = []

function stubApi({ alive = true, detail }: Api = {}) {
  calls = []
  const fn = vi.fn((url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push({ method, url, body: typeof init?.body === 'string' ? JSON.parse(init.body) : undefined })
    if (url === '/api/health') return Promise.resolve(json(health(alive)))
    if (url === '/api/voices') return Promise.resolve(json(VOICES))
    if (url === '/api/generations' && method === 'POST') return Promise.resolve(json(generation(), 202))
    if (url === `/api/generations/${GEN}/segments/S1/regenerate`)
      return Promise.resolve(json({ ...generation().segments?.[0], status: 'queued', take: 2 }))
    if (url === `/api/generations/${GEN}/cancel`) return Promise.resolve(json(generation({ status: 'cancelled' })))
    if (url === `/api/generations/${GEN}`) {
      const r = typeof detail === 'function' ? detail() : (detail ?? json(generation()))
      return Promise.resolve(r)
    }
    return Promise.resolve(json({ error: { code: 'not_found', message: 'Not found.' } }, 404))
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

function LocationProbe() {
  const loc = useLocation()
  return <p data-testid="location">{loc.pathname}</p>
}

function renderStudio(path: string) {
  return render(
    <HealthProvider intervalMs={60_000}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/studio" element={<StudioPage />} />
          <Route path="/studio/:id" element={<StudioPage />} />
        </Routes>
        <LocationProbe />
      </MemoryRouter>
    </HealthProvider>,
  )
}

beforeEach(() => {
  FakeEventSource.instances = []
  vi.stubGlobal('EventSource', FakeEventSource)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

async function pickVoice(name: string) {
  await userEvent.click(await screen.findByRole('button', { name: /Voice Choose a voice/ }))
  await userEvent.click(screen.getByRole('option', { name: new RegExp(`^${name}`) }))
}

function generateButton() {
  return screen.getByRole('button', { name: 'Generate' })
}

// --- /studio ---

describe('StudioPage: new narration', () => {
  it('keeps Generate disabled with the reason until there is a script and a voice', async () => {
    stubApi()
    renderStudio('/studio')
    expect(generateButton()).toBeDisabled()
    expect(generateButton()).toHaveAccessibleDescription('Paste or write a script to generate.')

    await userEvent.type(screen.getByRole('textbox', { name: 'Script' }), 'One. Two. Three.')
    expect(generateButton()).toHaveAccessibleDescription('Pick a voice.')

    await pickVoice('Heart')
    await waitFor(() => expect(generateButton()).toBeEnabled())
    expect(screen.getByRole('button', { name: /Voice Heart Stock · Kokoro · American English/ })).toBeInTheDocument()
  })

  it('lists stock voices by language and the cloned voices, with preparing ones disabled, and filters by search', async () => {
    stubApi()
    renderStudio('/studio')
    await userEvent.click(await screen.findByRole('button', { name: /Voice Choose a voice/ }))
    const list = screen.getByRole('listbox', { name: 'Voices' })
    expect(within(list).getByText('My voices')).toBeInTheDocument()
    expect(within(list).getByText('Stock · American English')).toBeInTheDocument()
    expect(within(list).getByText('Stock · British English')).toBeInTheDocument()
    expect(within(list).getByRole('option', { name: /Kunal – laptop/ })).toHaveAttribute('aria-disabled', 'true')
    expect(within(list).getByRole('button', { name: 'Preview Emma' })).toBeInTheDocument()

    await userEvent.type(screen.getByPlaceholderText('Search 3 voices'), 'emma')
    expect(within(list).queryByRole('option', { name: /Heart/ })).not.toBeInTheDocument()
    await userEvent.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: /Voice Emma/ })).toBeInTheDocument()
  })

  it('disables Generate while the worker is offline', async () => {
    stubApi({ alive: false })
    renderStudio('/studio')
    await userEvent.type(screen.getByRole('textbox', { name: 'Script' }), 'Hello.')
    await pickVoice('Heart')
    await waitFor(() => expect(generateButton()).toHaveAccessibleDescription(/worker isn’t running/))
    expect(generateButton()).toBeDisabled()
  })

  it('posts the script, voice and settings, then navigates to /studio/:id', async () => {
    stubApi()
    renderStudio('/studio')
    await userEvent.type(screen.getByRole('textbox', { name: 'Title' }), 'Skerryvore – episode 1')
    await userEvent.type(screen.getByRole('textbox', { name: 'Script' }), 'One. Two. Three.')
    await pickVoice('Heart')
    await waitFor(() => expect(generateButton()).toBeEnabled())
    await userEvent.click(generateButton())

    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`/studio/${GEN}`))
    const post = calls.find((c) => c.method === 'POST' && c.url === '/api/generations')
    expect(post?.body).toEqual({
      title: 'Skerryvore – episode 1',
      text: 'One. Two. Three.',
      voice_id: 'kokoro:af_heart',
      // the slider was not moved: no pause_ms, so the server's script pauses apply (FR-15)
      settings: { speed: 1 },
    })
    expect(await screen.findByRole('heading', { name: 'Skerryvore – episode 1' })).toBeInTheDocument()
  })

  it('shows "Sentence pause 350 ms" and sends pause_ms only after the slider moves', async () => {
    stubApi()
    const { unmount } = renderStudio('/studio')
    expect(screen.getByText(/Sentence pause 350 ms/)).toBeInTheDocument()
    const slider = screen
      .getAllByRole('slider', { hidden: true })
      .find((el) => el.getAttribute('aria-valuetext')?.endsWith('milliseconds')) as HTMLInputElement
    expect(slider.closest('label')).toHaveTextContent(/^Sentence pause350 ms/)
    expect(slider).toHaveValue('350')
    fireEvent.change(slider, { target: { value: '500' } })
    expect(screen.getByText(/Sentence pause 500 ms/)).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox', { name: 'Script' }), 'One. Two.')
    await pickVoice('Heart')
    await waitFor(() => expect(generateButton()).toBeEnabled())
    await userEvent.click(generateButton())
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.url === '/api/generations')).toBe(true))
    const post = calls.find((c) => c.method === 'POST' && c.url === '/api/generations')
    expect((post?.body as { settings: unknown }).settings).toEqual({ speed: 1, pause_ms: 500 })
    // let the narration view mount (and open its stream), then close it while the fakes are still in place
    expect(await screen.findByRole('heading', { name: 'Skerryvore – episode 1' })).toBeInTheDocument()
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    unmount()
  })
})

// --- /studio/:id ---

describe('StudioPage: a narration', () => {
  it('fills the segments in live from the event stream', async () => {
    stubApi()
    renderStudio(`/studio/${GEN}`)
    expect(screen.getByRole('status')).toHaveTextContent('Loading narration…')
    expect(await screen.findByRole('heading', { name: 'Skerryvore – episode 1' })).toBeInTheDocument()
    // The voice line comes from /api/voices, which can arrive after the narration.
    expect(await screen.findByText('Heart · Kokoro')).toBeInTheDocument()

    const es = FakeEventSource.latest()
    expect(es.url).toBe(`/api/generations/${GEN}/events`)
    act(() => {
      es.open()
      es.emit('generation', { status: 'generating', done_count: 0, failed_count: 0, total: 3 }, 1)
      es.emit('segment', { segment_id: 'S1', idx: 1, status: 'generating', take: 1, duration_s: null, error: null }, 1)
      es.emit('segment', { segment_id: 'S2', idx: 2, status: 'queued', take: 1, duration_s: null, error: null }, 1)
      es.emit('segment', { segment_id: 'S3', idx: 3, status: 'queued', take: 1, duration_s: null, error: null }, 1)
    })
    const count = document.querySelector('.gen-count') as HTMLElement
    expect(count).toHaveTextContent('0 / 3 sentences')

    act(() => {
      es.emit('segment', { segment_id: 'S1', idx: 1, status: 'done', take: 1, duration_s: 1.2, error: null }, 2)
      es.emit('segment', { segment_id: 'S2', idx: 2, status: 'done', take: 1, duration_s: 1.1, error: null }, 3)
    })
    expect(count).toHaveTextContent('2 / 3 sentences')
    expect(screen.getByRole('progressbar', { name: 'Sentences done' })).toHaveAttribute('aria-valuenow', '2')
    const rows = screen.getAllByRole('listitem').filter((li) => li.hasAttribute('data-segment-id'))
    expect(rows.map((r) => r.getAttribute('data-segment-id'))).toEqual(['S1', 'S2', 'S3'])
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()

    act(() => {
      es.emit('segment', { segment_id: 'S3', idx: 3, status: 'done', take: 1, duration_s: 1.4, error: null }, 4)
      es.emit('generation', { status: 'done', done_count: 3, failed_count: 0, total: 3 }, 5)
    })
    expect(count).toHaveTextContent('3 / 3 sentences')
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Narration player' })).toBeInTheDocument()
  })

  it('cancels: posts /cancel, shows the cancelled chip and notice, and the unstarted rows read Cancelled', async () => {
    stubApi()
    renderStudio(`/studio/${GEN}`)
    await screen.findByRole('heading', { name: 'Skerryvore – episode 1' })
    const es = FakeEventSource.latest()
    act(() => {
      es.open()
      es.emit('generation', { status: 'generating', done_count: 1, failed_count: 0, total: 3 }, 1)
      es.emit('segment', { segment_id: 'S1', idx: 1, status: 'done', take: 1, duration_s: 1.2, error: null }, 1)
      es.emit('segment', { segment_id: 'S2', idx: 2, status: 'generating', take: 1, duration_s: null, error: null }, 1)
      es.emit('segment', { segment_id: 'S3', idx: 3, status: 'queued', take: 1, duration_s: null, error: null }, 1)
    })

    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(calls.some((c) => c.method === 'POST' && c.url === `/api/generations/${GEN}/cancel`)).toBe(true)

    act(() => {
      es.emit('segment', { segment_id: 'S2', idx: 2, status: 'queued', take: 1, duration_s: null, error: null }, 2)
      es.emit('generation', { status: 'cancelled', done_count: 1, failed_count: 0, total: 3 }, 3)
    })
    const notice = await screen.findByText('Generation cancelled.')
    expect(notice.closest('.notice')).toHaveTextContent('1 sentence is done; the other 2 were dropped from the queue.')
    expect(screen.queryByRole('button', { name: 'Cancel' })).not.toBeInTheDocument()
    const s3 = document.querySelector('[data-segment-id="S3"]') as HTMLElement
    expect(within(s3).getByText('Cancelled')).toBeInTheDocument()
    expect(within(document.querySelector('.gen-meta') as HTMLElement).getByText('Cancelled')).toBeInTheDocument()
  })

  it('shows the cancelled state as soon as /cancel succeeds, even before the stream says so', async () => {
    stubApi()
    renderStudio(`/studio/${GEN}`)
    await screen.findByRole('heading', { name: 'Skerryvore – episode 1' })
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(await screen.findByText('Generation cancelled.')).toBeInTheDocument()
  })

  it('regenerating after a cancel resumes the run: the chip leaves Cancelled and Cancel comes back', async () => {
    stubApi()
    renderStudio(`/studio/${GEN}`)
    await screen.findByRole('heading', { name: 'Skerryvore – episode 1' })
    const es = FakeEventSource.latest()
    act(() => {
      es.open()
      es.emit('generation', { status: 'generating', done_count: 1, failed_count: 0, total: 3 }, 1)
      es.emit('segment', { segment_id: 'S1', idx: 1, status: 'done', take: 1, duration_s: 1.2, error: null }, 1)
    })
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    act(() => es.emit('generation', { status: 'cancelled', done_count: 1, failed_count: 0, total: 3 }, 2))
    expect(await screen.findByText('Generation cancelled.')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Regenerate sentence 1' }))
    const resumed = FakeEventSource.latest()
    act(() => {
      resumed.open()
      resumed.emit('generation', { status: 'generating', done_count: 0, failed_count: 0, total: 3 }, 3)
    })
    expect(await screen.findByRole('button', { name: 'Cancel' })).toBeInTheDocument()
    expect(screen.queryByText('Generation cancelled.')).not.toBeInTheDocument()
  })

  it('clears the local cancelled state on a regenerate even before the stream reported the cancel', async () => {
    stubApi()
    renderStudio(`/studio/${GEN}`)
    await screen.findByRole('heading', { name: 'Skerryvore – episode 1' })
    const es = FakeEventSource.latest()
    act(() => {
      es.open()
      es.emit('generation', { status: 'generating', done_count: 1, failed_count: 0, total: 3 }, 1)
      es.emit('segment', { segment_id: 'S1', idx: 1, status: 'done', take: 1, duration_s: 1.2, error: null }, 1)
    })
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(await screen.findByText('Generation cancelled.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Regenerate sentence 1' }))
    expect(await screen.findByRole('button', { name: 'Cancel' })).toBeInTheDocument()
  })

  it('shows the not-found state for an unknown narration', async () => {
    stubApi({ detail: () => json({ error: { code: 'not_found', message: 'No such generation.' } }, 404) })
    renderStudio(`/studio/${GEN}`)
    expect(await screen.findByRole('heading', { name: 'This narration doesn’t exist' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Back to Studio' }))
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/studio$/)
  })
})

describe('StudioPage: a malformed narration id', () => {
  it('shows the not-found state for a 422, not a retry that cannot succeed', async () => {
    stubApi({ detail: () => json({ error: { code: 'validation_error', message: 'The request is not valid.' } }, 422) })
    renderStudio(`/studio/${GEN}`)
    expect(await screen.findByRole('heading', { name: 'This narration doesn’t exist' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  })
})

describe('formatting', () => {
  it('formats speed and pause like the mockup', () => {
    expect(formatSpeed(1)).toBe('1.0×')
    expect(formatSpeed(1.05)).toBe('1.05×')
    expect(formatSpeed(0.7)).toBe('0.7×')
    expect(formatPause(2000)).toBe('2,000 ms')
  })
})

describe('StudioPage: a script-paced narration', () => {
  const pieces: [string, 'line' | 'paragraph' | 'ellipsis' | 'end', number][] = [
    ['The Ganga. It flows east.', 'line', 350],
    ['Why?', 'paragraph', 900],
    ['It waits...', 'ellipsis', 800],
    ['and then it floods. Done.', 'end', 0],
  ]
  const paced = () =>
    generation({
      settings: { speed: 1, pacing: 'script' },
      segments: pieces.map(([text, brk, pause], i) => ({
        id: `S${i + 1}`,
        generation_id: GEN,
        idx: i + 1,
        text,
        status: 'queued' as const,
        error: null,
        duration_s: null,
        take: 1,
        brk,
        pause_after_ms: pause,
      })),
    })

  it('shows parts, the sentence pause and the pause markers', async () => {
    stubApi({ detail: () => json(paced()) })
    const { container, unmount } = renderStudio(`/studio/${GEN}`)
    expect(await screen.findByRole('list', { name: 'Parts' })).toBeInTheDocument()
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    expect(screen.getByText('Sentence pause 350 ms')).toBeInTheDocument()
    expect(screen.getByText(/\/ 4 parts/)).toBeInTheDocument()
    expect(Array.from(container.querySelectorAll('.seg-pause')).map((m) => m.textContent)).toEqual([
      '0.35 s',
      '¶0.9 s',
      '…0.8 s',
    ])
    unmount()
  })

  it('keeps the markers and per-row timecodes after the event stream replays its snapshot', async () => {
    const done = paced()
    done.status = 'done'
    const durations = [2.0, 0.6, 0.9, 1.5]
    done.segments = done.segments?.map((x, i) => ({ ...x, status: 'done' as const, duration_s: durations[i] }))
    stubApi({ detail: () => json(done) })
    const { container, unmount } = renderStudio(`/studio/${GEN}`)
    expect(await screen.findByRole('list', { name: 'Parts' })).toBeInTheDocument()
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    const es = FakeEventSource.latest()
    act(() => {
      es.open()
      es.emit('generation', { status: 'done', done_count: 4, failed_count: 0, total: 4 }, 7)
      // the snapshot's segment events carry no brk / pause_after_ms (older server)
      durations.forEach((d, i) =>
        es.emit('segment', { segment_id: `S${i + 1}`, idx: i + 1, status: 'done', take: 1, duration_s: d, error: null }, 7),
      )
    })
    expect(Array.from(container.querySelectorAll('.seg-pause')).map((m) => m.textContent)).toEqual([
      '0.35 s',
      '¶0.9 s',
      '…0.8 s',
    ])
    // row 3 starts after 2.0 + 0.35 + 0.6 + 0.9 = 3.85 s; the player total is 5.0 s audio + 2.05 s pauses
    const row3 = document.querySelector('[data-segment-id="S3"]') as HTMLElement
    expect(within(row3).getByText('0:03.850')).toBeInTheDocument()
    expect(screen.getByRole('slider', { name: 'Narration position' })).toHaveAttribute(
      'aria-valuetext',
      'Part 1 of 4, 0:00 of 0:07',
    )
    expect(document.querySelector('.tl-time')).toHaveTextContent('0:00.000 / 0:07.050')
    unmount()
  })

  it('a legacy narration keeps "Pause 300 ms", sentences and no markers', async () => {
    stubApi()
    const { container, unmount } = renderStudio(`/studio/${GEN}`)
    expect(await screen.findByRole('list', { name: 'Sentences' })).toBeInTheDocument()
    expect(screen.getByText('Pause 300 ms')).toBeInTheDocument()
    expect(container.querySelectorAll('.seg-pause')).toHaveLength(0)
    await waitFor(() => expect(FakeEventSource.instances.length).toBeGreaterThan(0))
    unmount()
  })
})
