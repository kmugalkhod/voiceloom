import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as client from '../api/client'
import type { Segment } from '../api/types'
import { ExportMenu, ExportNotReadyNotice, REVOKE_DELAY_MS, exportFileStem } from './ExportMenu'

function seg(idx: number, status: Segment['status']): Segment {
  return {
    id: `S${idx}`,
    generation_id: 'G1',
    idx,
    text: `Sentence ${idx}.`,
    status,
    error: null,
    duration_s: status === 'done' ? 2 : null,
    take: 1,
  }
}

afterEach(() => vi.restoreAllMocks())

describe('ExportMenu', () => {
  it('is disabled with the not-ready hint while sentences are still generating', () => {
    render(<ExportMenu generationId="G1" title="Ep 1" segments={[seg(0, 'done'), seg(1, 'generating'), seg(2, 'queued')]} />)
    const button = screen.getByRole('button', { name: /export/i })
    expect(button).toBeDisabled()
    expect(button).toHaveAccessibleDescription('Export unlocks when all 3 sentences are done')
  })

  it('offers the four formats as download links to the exports API once every sentence is done', async () => {
    render(<ExportMenu generationId="G1" title="Skerryvore: Episode 1" segments={[seg(0, 'done'), seg(1, 'done')]} />)
    const button = screen.getByRole('button', { name: /export/i })
    expect(button).toBeEnabled()
    expect(button).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(button)
    expect(button).toHaveAttribute('aria-expanded', 'true')
    const items = screen.getAllByRole('menuitem')
    expect(items.map((i) => i.querySelector('.mi-text > span')?.textContent)).toEqual([
      'WAV',
      'MP3',
      'Timings JSON',
      'SRT subtitles',
    ])
    for (const [i, fmt] of (['wav', 'mp3', 'json', 'srt'] as const).entries()) {
      expect(items[i]).toHaveAttribute('href', `/api/generations/G1/export/${fmt}`)
      expect(items[i]).toHaveAttribute('download', `skerryvore-episode-1.${fmt}`)
    }
  })

  it('downloads through fetchExport', async () => {
    const fetchExport = vi.spyOn(client, 'fetchExport').mockResolvedValue(new Blob(['x']))
    URL.createObjectURL = vi.fn(() => 'blob:x')
    URL.revokeObjectURL = vi.fn()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    render(<ExportMenu generationId="G1" title="Ep" segments={[seg(0, 'done')]} />)
    await userEvent.click(screen.getByRole('button', { name: /export/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /MP3/ }))
    expect(fetchExport).toHaveBeenCalledWith('G1', 'mp3')
    expect(click).toHaveBeenCalled()
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
  })

  it('revokes the download URL only after a delay, not right after the click', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      vi.spyOn(client, 'fetchExport').mockResolvedValue(new Blob(['x']))
      URL.createObjectURL = vi.fn(() => 'blob:x')
      const revoke = vi.fn()
      URL.revokeObjectURL = revoke
      const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
      render(<ExportMenu generationId="G1" title="Ep" segments={[seg(0, 'done')]} />)
      await user.click(screen.getByRole('button', { name: /export/i }))
      await user.click(screen.getByRole('menuitem', { name: /WAV/ }))
      expect(click).toHaveBeenCalled()
      expect(revoke).not.toHaveBeenCalled()
      await vi.advanceTimersByTimeAsync(REVOKE_DELAY_MS)
      expect(revoke).toHaveBeenCalledWith('blob:x')
    } finally {
      vi.useRealTimers()
    }
  })

  it('reports a 409 with the not-ready sentences', async () => {
    vi.spyOn(client, 'fetchExport').mockRejectedValue(
      new client.ApiError(409, 'export_not_ready', 'Some segments are not ready yet.', {
        not_ready: [{ segment_id: 'S1', index: 4, status: 'failed' }],
      }),
    )
    const onNotReady = vi.fn()
    render(<ExportMenu generationId="G1" title="Ep" segments={[seg(0, 'done'), seg(1, 'failed')]} onNotReady={onNotReady} />)
    await userEvent.click(screen.getByRole('button', { name: /export/i }))
    await userEvent.click(screen.getByRole('menuitem', { name: /WAV/ }))
    expect(onNotReady).toHaveBeenCalledWith([{ segment_id: 'S1', index: 4, status: 'failed' }])
  })
})

describe('ExportNotReadyNotice', () => {
  it('lists the sentences that are not ready and can be dismissed', async () => {
    const onDismiss = vi.fn()
    render(<ExportNotReadyNotice items={[{ index: 4, status: 'failed' }]} onDismiss={onDismiss} />)
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Export needs every sentence done. Not ready: sentence 04 (failed).',
    )
    await userEvent.click(screen.getByRole('button', { name: 'Dismiss' }))
    expect(onDismiss).toHaveBeenCalled()
  })
})

describe('exportFileStem', () => {
  it('slugs the title', () => {
    expect(exportFileStem('Skerryvore: Episode 1')).toBe('skerryvore-episode-1')
    expect(exportFileStem('!!!')).toBe('narration')
  })
})
