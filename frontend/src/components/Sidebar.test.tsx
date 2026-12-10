import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../App'
import { HealthProvider } from '../api/useHealth'
import type { Health } from '../api/types'

function health(overrides: Partial<Health['worker']> = {}, rest: Partial<Health> = {}): Health {
  return {
    api: 'ok',
    version: '0.1.0',
    worker: { alive: true, status: 'online', last_seen: '2026-12-10T00:00:00Z', state: 'idle', current_job_id: null, ...overrides },
    loaded_engine: null,
    queue_depth: 0,
    disk_free_gb: 120,
    disk_low: false,
    ...rest,
  }
}

function stubHealth(...responses: (Health | 'down')[]) {
  let i = 0
  const fn = vi.fn((url: string) => {
    // Pages load their own data (e.g. the Studio's voices); only /api/health walks through `responses`.
    if (url !== '/api/health') return Promise.resolve(new Response('[]', { status: 200 }))
    const r = responses[Math.min(i++, responses.length - 1)]
    if (r === 'down') return Promise.reject(new TypeError('Failed to fetch'))
    return Promise.resolve(new Response(JSON.stringify(r), { status: 200 }))
  })
  vi.stubGlobal('fetch', fn)
  return fn
}

function renderApp(path: string, intervalMs = 60_000) {
  return render(
    <HealthProvider intervalMs={intervalMs}>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </HealthProvider>,
  )
}

const sidebar = () => screen.getByRole('complementary', { name: 'Main' })
const workerCard = () => within(sidebar()).getByRole('status')

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('Sidebar navigation', () => {
  it('redirects / to /studio and marks Studio as the current page', async () => {
    stubHealth(health())
    renderApp('/')
    const nav = within(sidebar()).getByRole('navigation', { name: 'Primary' })
    expect(within(nav).getByRole('link', { name: 'Studio' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('heading', { level: 1, name: 'New narration' })).toBeInTheDocument()
    await waitFor(() => expect(workerCard()).toHaveTextContent('Worker ready'))
  })

  it('routes each nav link and moves the active state', async () => {
    stubHealth(health())
    const user = userEvent.setup()
    renderApp('/studio')
    const nav = within(sidebar()).getByRole('navigation', { name: 'Primary' })

    for (const [name, heading] of [
      ['Voices', 'Voices'],
      ['History', 'History'],
      ['Studio', 'New narration'],
    ] as const) {
      await user.click(within(nav).getByRole('link', { name }))
      expect(screen.getByRole('heading', { level: 1, name: heading })).toBeInTheDocument()
      expect(within(nav).getByRole('link', { name })).toHaveAttribute('aria-current', 'page')
      for (const other of within(nav).getAllByRole('link').filter((l) => l.textContent !== name)) {
        expect(other).not.toHaveAttribute('aria-current')
      }
    }
  })

  it('treats /studio/:id as Studio', () => {
    stubHealth(health())
    renderApp('/studio/01JF0000000000000000000000')
    const nav = within(sidebar()).getByRole('navigation', { name: 'Primary' })
    expect(within(nav).getByRole('link', { name: 'Studio' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('navigation', { name: 'Breadcrumb' })).toHaveTextContent('StudioNarration')
  })

  it('is keyboard reachable: Tab moves through the brand link and every nav link, each with a name', async () => {
    stubHealth(health())
    const user = userEvent.setup()
    renderApp('/studio')
    await user.tab()
    expect(screen.getByRole('link', { name: 'Voiceloom, go to Studio' })).toHaveFocus()
    const nav = within(sidebar()).getByRole('navigation', { name: 'Primary' })
    for (const name of ['Studio', 'Voices', 'History']) {
      await user.tab()
      expect(within(nav).getByRole('link', { name })).toHaveFocus()
    }
    await user.keyboard('{Enter}')
    expect(screen.getByRole('heading', { level: 1, name: 'History' })).toBeInTheDocument()
  })
})

describe('Sidebar worker status dot', () => {
  it('shows ready when the worker is alive and idle', async () => {
    stubHealth(health({}, { loaded_engine: null }))
    renderApp('/studio')
    await waitFor(() => expect(workerCard()).toHaveAttribute('data-worker', 'idle'))
    expect(workerCard()).toHaveTextContent('Worker readyNo model loaded')
  })

  it('shows busy with the engine and queue while generating', async () => {
    stubHealth(health({ state: 'generating' }, { loaded_engine: 'kokoro', queue_depth: 9 }))
    renderApp('/studio')
    await waitFor(() => expect(workerCard()).toHaveAttribute('data-worker', 'busy'))
    expect(workerCard()).toHaveTextContent('GeneratingKokoro · 9 jobs queued')
  })

  it('shows busy while a model downloads or loads', async () => {
    stubHealth(health({ state: 'downloading' }, { loaded_engine: 'qwen3tts' }))
    renderApp('/studio')
    await waitFor(() => expect(workerCard()).toHaveTextContent('Downloading modelQwen3-TTS · once'))
    expect(workerCard()).toHaveAttribute('data-worker', 'busy')
  })

  it('shows offline when health says the worker is not alive', async () => {
    stubHealth(health({ alive: false, status: 'offline', state: null }))
    renderApp('/studio')
    await waitFor(() => expect(workerCard()).toHaveAttribute('data-worker', 'offline'))
    expect(workerCard()).toHaveTextContent('Worker offlineJobs wait in the queue')
  })

  it('polls /api/health and turns offline when the worker stops', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchFn = stubHealth(health(), health({ alive: false, status: 'offline', state: null }))
    renderApp('/studio', 5000)
    await waitFor(() => expect(workerCard()).toHaveAttribute('data-worker', 'idle'))
    const healthCalls = () => fetchFn.mock.calls.filter(([url]) => url === '/api/health')
    expect(healthCalls().length).toBeGreaterThan(0)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000)
    })
    await waitFor(() => expect(workerCard()).toHaveAttribute('data-worker', 'offline'))
    expect(healthCalls()).toHaveLength(2)
  })

  it('shows offline when the API itself is unreachable', async () => {
    stubHealth('down')
    renderApp('/studio')
    await waitFor(() => expect(workerCard()).toHaveAttribute('data-worker', 'offline'))
  })
})
