import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Voice } from '../api/types'
import { CLONE_LICENCE, VOICES_POLL_MS, VoicesPage, stockLicenceLine } from './VoicesPage'

function stockVoice(id: string, name: string, language: string): Voice {
  return {
    id: `kokoro:${id}`,
    name,
    kind: 'stock',
    engine: 'kokoro',
    engine_voice_id: id,
    language,
    status: 'ready',
    licence: 'Apache-2.0',
  }
}

const STOCK: Voice[] = [
  stockVoice('af_heart', 'Heart', 'en-us'),
  stockVoice('am_michael', 'Michael', 'en-us'),
  stockVoice('bf_emma', 'Emma', 'en-gb'),
]

function clonedVoice(status: Voice['status'], extra: Partial<Voice> = {}): Voice {
  return {
    id: '01JF00000000000000000VOICE',
    name: 'Kunal – laptop',
    kind: 'cloned',
    engine: 'qwen3tts',
    language: 'en',
    status,
    licence: null,
    created_at: '2026-12-10T09:00:00Z',
    ...extra,
  }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

let fetchMock: ReturnType<typeof vi.fn>

beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

function voicesCalls() {
  return fetchMock.mock.calls.filter(([url, init]) => String(url).endsWith('/voices') && (init?.method ?? 'GET') === 'GET')
}

describe('VoicesPage', () => {
  it('shows the stock voices from /api/voices grouped by language, with the licence line', async () => {
    fetchMock.mockResolvedValue(json(STOCK))
    render(<VoicesPage />)

    const stock = await screen.findByRole('region', { name: 'Stock voices' })
    expect(within(stock).getByText('3')).toBeInTheDocument()
    expect(within(stock).getByRole('heading', { name: 'American English' })).toBeInTheDocument()
    expect(within(stock).getByRole('heading', { name: 'British English' })).toBeInTheDocument()
    const us = within(stock).getByRole('list', { name: 'American English stock voices' })
    expect(within(us).getAllByRole('listitem')).toHaveLength(2)
    expect(within(stock).getByRole('button', { name: 'Preview Emma' })).toBeInTheDocument()
    expect(within(stock).getByText('Stock voices: Kokoro-82M, Apache-2.0. Previews are made once and kept.')).toBeInTheDocument()
    expect(screen.getByText(/3 stock voices and the voices you’ve cloned/)).toBeInTheDocument()
    expect(voicesCalls()[0][0]).toBe('/api/voices')
  })

  it('shows the cloned-voice empty state when there are none, and its action opens the clone dialog', async () => {
    fetchMock.mockResolvedValue(json(STOCK))
    render(<VoicesPage />)

    const mine = await screen.findByRole('region', { name: 'My voices' })
    expect(within(mine).getByRole('heading', { name: 'No voices of your own yet' })).toBeInTheDocument()
    expect(within(mine).getByText('0')).toBeInTheDocument()

    await userEvent.click(within(mine).getByRole('button', { name: 'Clone a voice' }))
    expect(screen.getByRole('dialog', { name: 'Clone a voice' })).toBeInTheDocument()
    expect(screen.getByText(CLONE_LICENCE)).toBeInTheDocument()
  })

  it('shows a loading state until the voices arrive', async () => {
    let resolve: (r: Response) => void = () => {}
    fetchMock.mockReturnValue(new Promise<Response>((r) => (resolve = r)))
    render(<VoicesPage />)

    expect(screen.getByRole('status')).toHaveTextContent('Loading voices…')
    expect(screen.queryByRole('region', { name: 'Stock voices' })).not.toBeInTheDocument()

    resolve(json(STOCK))
    expect(await screen.findByRole('region', { name: 'Stock voices' })).toBeInTheDocument()
    expect(screen.queryByText('Loading voices…')).not.toBeInTheDocument()
  })

  it('lists cloned voices in My voices', async () => {
    fetchMock.mockResolvedValue(json([...STOCK, clonedVoice('ready')]))
    render(<VoicesPage />)

    const mine = await screen.findByRole('region', { name: 'My voices' })
    expect(within(mine).getByRole('heading', { name: 'Kunal – laptop' })).toBeInTheDocument()
    expect(within(mine).getByText('Ready')).toBeInTheDocument()
    expect(within(mine).queryByText('No voices of your own yet')).not.toBeInTheDocument()
  })

  it('updates a preparing voice to ready without a page reload', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    fetchMock
      .mockResolvedValueOnce(json([...STOCK, clonedVoice('preparing')]))
      .mockResolvedValueOnce(json([...STOCK, clonedVoice('preparing')]))
      .mockResolvedValue(json([...STOCK, clonedVoice('ready')]))
    render(<VoicesPage />)

    const mine = await screen.findByRole('region', { name: 'My voices' })
    expect(within(mine).getByText('Preparing')).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(VOICES_POLL_MS)
    })
    expect(within(mine).getByText('Preparing')).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(VOICES_POLL_MS)
    })
    await waitFor(() => expect(within(mine).getByText('Ready')).toBeInTheDocument())
    expect(within(mine).queryByText('Preparing')).not.toBeInTheDocument()
    const calls = voicesCalls().length
    expect(calls).toBe(3)

    // Nothing is preparing any more, so polling stops.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(VOICES_POLL_MS * 3)
    })
    expect(voicesCalls().length).toBe(calls)
  })

  it('does not poll when no voice is preparing', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    fetchMock.mockResolvedValue(json([...STOCK, clonedVoice('ready')]))
    render(<VoicesPage />)
    await screen.findByRole('region', { name: 'My voices' })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(VOICES_POLL_MS * 3)
    })
    expect(voicesCalls()).toHaveLength(1)
  })

  it('shows an error with Try again when the voices cannot be loaded', async () => {
    fetchMock
      .mockResolvedValueOnce(json({ error: { code: 'internal', message: 'Store unavailable.' } }, 500))
      .mockResolvedValue(json(STOCK))
    render(<VoicesPage />)

    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Couldn’t load the voices.')
    await userEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('region', { name: 'Stock voices' })).toBeInTheDocument()
  })

  it('treats a response that is not a list as a load error instead of crashing', async () => {
    fetchMock.mockResolvedValue(json({ api: 'ok' }))
    render(<VoicesPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('The API sent an unexpected response.')
    expect(screen.getByRole('heading', { name: 'Voices' })).toBeInTheDocument()
  })

  it('removes a deleted voice from My voices', async () => {
    fetchMock.mockImplementation((_url: string, init?: RequestInit) =>
      Promise.resolve(
        init?.method === 'DELETE' ? new Response(null, { status: 204 }) : json([...STOCK, clonedVoice('ready')]),
      ),
    )
    render(<VoicesPage />)
    const mine = await screen.findByRole('region', { name: 'My voices' })

    await userEvent.click(within(mine).getByRole('button', { name: 'More actions for Kunal – laptop' }))
    await userEvent.click(screen.getByRole('menuitem', { name: 'Delete voice' }))
    await userEvent.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete voice' }))

    await waitFor(() => expect(within(mine).getByText('No voices of your own yet')).toBeInTheDocument())
  })
})

describe('stockLicenceLine', () => {
  it('builds the line from the API licence and is empty without one', () => {
    expect(stockLicenceLine(STOCK)).toBe('Stock voices: Kokoro-82M, Apache-2.0. Previews are made once and kept.')
    expect(stockLicenceLine(STOCK.map((v) => ({ ...v, licence: null })))).toBeNull()
  })
})
