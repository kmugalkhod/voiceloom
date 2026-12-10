import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useParams } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import * as client from '../api/client'
import type { Generation, Page, Segment } from '../api/types'
import { HistoryPage, SEARCH_DEBOUNCE_MS } from './HistoryPage'

function gen(n: number, over: Partial<Generation> = {}): Generation {
  return {
    id: `G${n}`,
    title: `Narration ${n}`,
    voice_id: 'kokoro:af_heart',
    voice_name: 'Heart',
    text: 'Hello there.',
    settings: {},
    status: 'done',
    created_at: '2026-12-10T14:32:00',
    updated_at: '2026-12-10T14:40:00',
    segment_count: 14,
    total_duration_s: 65,
    ...over,
  }
}

function page(items: Generation[], n: number, total: number): Page<Generation> {
  return { items, page: n, page_size: 50, total }
}

function StudioProbe() {
  const { id } = useParams()
  return <p>{id ? `studio ${id}` : 'new studio'}</p>
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/history']}>
      <Routes>
        <Route path="/history" element={<HistoryPage />} />
        <Route path="/studio" element={<StudioProbe />} />
        <Route path="/studio/:id" element={<StudioProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  // jsdom has no media playback.
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
})
afterEach(() => vi.restoreAllMocks())

describe('HistoryPage', () => {
  it('lists newest first as the API returns them, and Load 50 more fetches the next page', async () => {
    const first = Array.from({ length: 50 }, (_, i) => gen(60 - i))
    const second = Array.from({ length: 10 }, (_, i) => gen(10 - i))
    const list = vi
      .spyOn(client, 'listGenerations')
      .mockResolvedValueOnce(page(first, 1, 60))
      .mockResolvedValueOnce(page(second, 2, 60))
    renderPage()
    expect(await screen.findByText('Showing 1–50 of 60')).toBeInTheDocument()
    expect(list).toHaveBeenCalledWith({ page: 1, q: undefined }, expect.any(AbortSignal))
    const rows = screen.getAllByRole('row').slice(1)
    expect(within(rows[0]).getByRole('link', { name: 'Narration 60' })).toBeInTheDocument()
    const more = screen.getByRole('button', { name: 'Load 50 more' })
    await userEvent.click(more)
    expect(list).toHaveBeenLastCalledWith({ page: 2, q: undefined })
    expect(await screen.findByText('Showing 1–60 of 60')).toBeInTheDocument()
    expect(screen.getAllByRole('row')).toHaveLength(61)
    expect(screen.getByRole('button', { name: 'Load 50 more' })).toBeDisabled()
  })

  it('filters through q after the debounce, and shows the no-results state with Clear search', async () => {
    const list = vi.spyOn(client, 'listGenerations').mockImplementation(async (params) => {
      if (params?.q === 'lighthouse keepers') return page([], 1, 0)
      if (params?.q === 'ana') return page([gen(3, { title: 'Letter to Ana' })], 1, 1)
      return page([gen(2), gen(3, { title: 'Letter to Ana' })], 1, 2)
    })
    renderPage()
    const search = await screen.findByRole('searchbox', { name: 'Search history' })
    await screen.findByText('Showing 1–2 of 2')

    await userEvent.type(search, 'ana')
    await waitFor(() => expect(list).toHaveBeenLastCalledWith({ page: 1, q: 'ana' }, expect.any(AbortSignal)))
    // One request for the typed phrase, not one per keystroke.
    expect(list.mock.calls.filter(([p]) => p?.q && p.q !== 'ana')).toHaveLength(0)
    expect(await screen.findByText('Showing 1–1 of 1')).toBeInTheDocument()

    await userEvent.clear(search)
    await userEvent.type(search, 'lighthouse keepers')
    expect(await screen.findByRole('heading', { name: 'Nothing matches “lighthouse keepers”' })).toBeInTheDocument()
    expect(screen.getByText('Search looks at titles and script text. Try a shorter phrase.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Clear search' }))
    expect(search).toHaveValue('')
    expect(await screen.findByText('Showing 1–2 of 2')).toBeInTheDocument()
  })

  it('debounces typing by SEARCH_DEBOUNCE_MS', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const list = vi.spyOn(client, 'listGenerations').mockResolvedValue(page([gen(1)], 1, 1))
      renderPage()
      const search = await screen.findByRole('searchbox', { name: 'Search history' })
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
      await user.type(search, 'abc')
      expect(list).toHaveBeenCalledTimes(1)
      await act(async () => {
        vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS)
      })
      await waitFor(() => expect(list).toHaveBeenCalledTimes(2))
      expect(list).toHaveBeenLastCalledWith({ page: 1, q: 'abc' }, expect.any(AbortSignal))
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows the empty state with no search on a fresh library, and Go to Studio opens the Studio', async () => {
    vi.spyOn(client, 'listGenerations').mockResolvedValue(page([], 1, 0))
    renderPage()
    expect(await screen.findByRole('heading', { name: 'No narrations yet' })).toBeInTheDocument()
    expect(screen.getByText('Your generations land here, ready to replay, download or reopen in the Studio.')).toBeInTheDocument()
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Go to Studio' }))
    expect(screen.getByText('new studio')).toBeInTheDocument()
  })

  it('shows skeleton rows while loading', () => {
    vi.spyOn(client, 'listGenerations').mockReturnValue(new Promise(() => {}))
    renderPage()
    expect(screen.getByLabelText('Loading history')).toHaveAttribute('aria-busy', 'true')
  })

  it('asks before deleting and removes the row', async () => {
    vi.spyOn(client, 'listGenerations').mockResolvedValue(
      page([gen(1, { title: 'Skerryvore – episode 1' }), gen(2, { title: 'Letter to Ana' })], 1, 2),
    )
    const del = vi.spyOn(client, 'deleteGeneration').mockResolvedValue(undefined)
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Delete Skerryvore – episode 1' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Delete “Skerryvore – episode 1”?' })
    expect(dialog).toHaveAccessibleDescription(
      'This removes its 14 sentences and all their audio and exports from this Mac. It can’t be undone.',
    )
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(del).not.toHaveBeenCalled()
    expect(screen.getByRole('link', { name: 'Skerryvore – episode 1' })).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Delete Skerryvore – episode 1' }))
    await userEvent.click(screen.getByRole('button', { name: 'Delete narration' }))
    expect(del).toHaveBeenCalledWith('G1')
    await waitFor(() => expect(screen.queryByRole('link', { name: 'Skerryvore – episode 1' })).not.toBeInTheDocument())
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(screen.getByText('Showing 1–1 of 1')).toBeInTheDocument()
  })

  it('Open in Studio navigates to /studio/:id', async () => {
    vi.spyOn(client, 'listGenerations').mockResolvedValue(page([gen(7)], 1, 1))
    renderPage()
    await userEvent.click(await screen.findByRole('link', { name: 'Open' }))
    expect(screen.getByText('studio G7')).toBeInTheDocument()
  })

  it('replays a narration in the player from sentence 1', async () => {
    vi.spyOn(client, 'listGenerations').mockResolvedValue(page([gen(1, { title: 'Letter to Ana' })], 1, 1))
    const segs: Segment[] = [0, 1, 2].map((i) => ({
      id: `S${i}`,
      generation_id: 'G1',
      idx: i,
      text: `Sentence ${i}.`,
      status: 'done',
      error: null,
      duration_s: 2,
      take: 1,
    }))
    const get = vi.spyOn(client, 'getGeneration').mockResolvedValue({ ...gen(1), segments: segs, settings: { pause_ms: 300 } })
    renderPage()
    await userEvent.click(await screen.findByRole('button', { name: 'Play Letter to Ana' }))
    expect(get).toHaveBeenCalledWith('G1')
    const player = await screen.findByRole('region', { name: 'Narration player' })
    expect(within(player).getByText('Sentence 1')).toBeInTheDocument()
    expect(within(player).getByRole('button', { name: 'Pause narration' })).toBeInTheDocument()
    expect(HTMLMediaElement.prototype.play).toHaveBeenCalled()
  })
})
