import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useParams } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as client from '../api/client'
import type { Generation } from '../api/types'
import { HistoryTable, formatLength, historyOrbStyle } from './HistoryTable'
import { orbStyle } from './VoiceCard'

function gen(id: string, over: Partial<Generation> = {}): Generation {
  return {
    id,
    title: `Narration ${id}`,
    voice_id: 'kokoro:af_heart',
    voice_name: 'Heart',
    text: 'Hello there.',
    settings: {},
    status: 'done',
    created_at: '2026-12-10T14:32:00',
    updated_at: '2026-12-10T14:40:00',
    segment_count: 14,
    total_duration_s: 65.2,
    ...over,
  }
}

function StudioProbe() {
  const { id } = useParams()
  return <p>studio {id}</p>
}

function renderTable(items: Generation[], handlers: { onPlay?: () => void; onDelete?: () => void } = {}) {
  return render(
    <MemoryRouter initialEntries={['/history']}>
      <Routes>
        <Route
          path="/history"
          element={<HistoryTable items={items} onPlay={handlers.onPlay ?? vi.fn()} onDelete={handlers.onDelete ?? vi.fn()} />}
        />
        <Route path="/studio/:id" element={<StudioProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

afterEach(() => vi.restoreAllMocks())

describe('HistoryTable', () => {
  it('shows title, voice, created, sentences, length and status in the designed columns', () => {
    renderTable([gen('G1', { title: 'Skerryvore – episode 1' })])
    const headers = screen.getAllByRole('columnheader').map((h) => h.textContent)
    expect(headers).toEqual(['Title', 'Voice', 'Created', 'Sentences', 'Length', 'Status', 'Actions'])
    const row = screen.getByRole('row', { name: /Skerryvore – episode 1/ })
    const cells = within(row).getAllByRole('cell').map((c) => c.textContent)
    expect(cells.slice(0, 5)).toEqual(['Heart', '10 Dec 2026, 14:32', '14', '1:05', 'Done'])
    expect(within(row).getByRole('link', { name: 'Skerryvore – episode 1' })).toHaveAttribute('href', '/studio/G1')
  })

  it('marks a deleted voice and shows "–" for length while not done', () => {
    renderTable([gen('G2', { status: 'cancelled', voice_deleted: true, voice_name: 'Grandad', total_duration_s: 3 })])
    const row = screen.getByRole('row', { name: /Narration G2/ })
    expect(within(row).getByText('(deleted)')).toHaveClass('vdel')
    expect(within(row).getAllByRole('cell')[3]).toHaveTextContent('–')
    expect(within(row).getByText('Cancelled')).toBeInTheDocument()
  })

  it('offers play for done and partial rows, and download only when done', () => {
    renderTable([gen('D', { title: 'Done one' }), gen('P', { title: 'Part one', status: 'partial' }), gen('F', { title: 'Fail one', status: 'failed' })])
    expect(screen.getByRole('button', { name: 'Play Done one' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Download Done one' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Play Part one' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Download Part one' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Play Fail one' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Download Fail one' })).toBeDisabled()
  })

  it('calls onPlay and onDelete with the row', async () => {
    const onPlay = vi.fn()
    const onDelete = vi.fn()
    const g = gen('G1', { title: 'Letter to Ana' })
    renderTable([g], { onPlay, onDelete })
    await userEvent.click(screen.getByRole('button', { name: 'Play Letter to Ana' }))
    await userEvent.click(screen.getByRole('button', { name: 'Delete Letter to Ana' }))
    expect(onPlay).toHaveBeenCalledWith(g)
    expect(onDelete).toHaveBeenCalledWith(g)
  })

  it('Open navigates to /studio/:id', async () => {
    renderTable([gen('01JF0X', { title: 'Letter to Ana' })])
    await userEvent.click(screen.getByRole('link', { name: 'Open' }))
    expect(screen.getByText('studio 01JF0X')).toBeInTheDocument()
  })

  it('opens the download menu with the four formats from the row icon', async () => {
    const fetchExport = vi.spyOn(client, 'fetchExport').mockResolvedValue(new Blob(['x']))
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    renderTable([gen('G1', { title: 'Letter to Ana' })])
    const button = screen.getByRole('button', { name: 'Download Letter to Ana' })
    await userEvent.click(button)
    expect(button).toHaveAttribute('aria-expanded', 'true')
    const items = screen.getAllByRole('menuitem')
    expect(items.map((i) => i.textContent)).toEqual(['WAV', 'MP3', 'Timings JSON', 'SRT subtitles'])
    await userEvent.click(items[1])
    expect(fetchExport).toHaveBeenCalledWith('G1', 'mp3')
  })

  it('formats length and derives a stable orb per voice', () => {
    expect(formatLength(65.2)).toBe('1:05')
    expect(formatLength(146)).toBe('2:26')
    expect(historyOrbStyle('kokoro:af_heart')).toEqual(historyOrbStyle('kokoro:af_heart'))
    expect(historyOrbStyle('kokoro:af_heart')).not.toEqual(historyOrbStyle('kokoro:am_michael'))
    expect(historyOrbStyle).toBe(orbStyle) // one helper: the Voices page and History draw the same orb
  })
})
