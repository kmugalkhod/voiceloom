import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Segment } from '../api/types'
import { SegmentList, segmentStarts } from './SegmentList'
import { formatTimecode, SegmentRow } from './SegmentRow'

const GEN = 'gen1'

function seg(id: string, idx: number, over: Partial<Segment> = {}): Segment {
  return {
    id,
    generation_id: GEN,
    idx,
    text: `Sentence text ${id}.`,
    status: 'done',
    error: null,
    duration_s: 4.2,
    take: 1,
    ...over,
  }
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

let fetchMock: ReturnType<typeof vi.fn>

beforeEach(() => {
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function calls(): { method: string; url: string; body: unknown }[] {
  return (fetchMock.mock.calls as [string, RequestInit][]).map(([url, init]) => ({
    method: init.method ?? 'GET',
    url,
    body: init.body ? JSON.parse(init.body as string) : undefined,
  }))
}

function renderList(segments: Segment[], props: Partial<Parameters<typeof SegmentList>[0]> = {}) {
  return render(<SegmentList generationId={GEN} segments={segments} {...props} />)
}

const three = [seg('s1', 0), seg('s2', 1), seg('s3', 2, { text: 'Every stone was cut on the mainland.' })]

describe('SegmentRow edit', () => {
  it('Save sends PATCH for that segment id only', async () => {
    const user = userEvent.setup()
    const onUpdated = vi.fn()
    fetchMock.mockResolvedValue(json(seg('s3', 2, { text: 'Edited.', status: 'queued', take: 2 })))
    renderList(three, { onSegmentUpdated: onUpdated })

    await user.click(screen.getByRole('button', { name: 'Edit sentence 3' }))
    const box = screen.getByRole('textbox', { name: 'Edit sentence 3' })
    await user.clear(box)
    await user.type(box, 'Edited.')
    await user.click(screen.getByRole('button', { name: 'Save and regenerate' }))

    await waitFor(() => expect(onUpdated).toHaveBeenCalledTimes(1))
    expect(calls()).toEqual([{ method: 'PATCH', url: '/api/generations/gen1/segments/s3', body: { text: 'Edited.' } }])
    expect(onUpdated.mock.calls[0][0]).toMatchObject({ id: 's3', status: 'queued' })
    expect(screen.queryByRole('textbox', { name: 'Edit sentence 3' })).not.toBeInTheDocument()
  })

  it('Esc restores the original text and sends nothing', async () => {
    const user = userEvent.setup()
    renderList(three)

    await user.click(screen.getByRole('button', { name: 'Edit sentence 3' }))
    const box = screen.getByRole('textbox', { name: 'Edit sentence 3' })
    expect(box).toHaveFocus()
    await user.type(box, ' plus a change')
    await user.keyboard('{Escape}')

    expect(screen.queryByRole('textbox', { name: 'Edit sentence 3' })).not.toBeInTheDocument()
    expect(screen.getByText('Every stone was cut on the mainland.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Edit sentence 3' })).toHaveFocus()

    await user.click(screen.getByRole('button', { name: 'Edit sentence 3' }))
    expect(screen.getByRole('textbox', { name: 'Edit sentence 3' })).toHaveValue('Every stone was cut on the mainland.')
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('shows the API error and stays in edit mode when Save fails', async () => {
    const user = userEvent.setup()
    fetchMock.mockResolvedValue(json({ error: { code: 'validation', message: 'Text is too long.' } }, 422))
    renderList(three)

    await user.click(screen.getByRole('button', { name: 'Edit sentence 2' }))
    await user.type(screen.getByRole('textbox', { name: 'Edit sentence 2' }), ' more')
    await user.click(screen.getByRole('button', { name: 'Save and regenerate' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Text is too long.')
    expect(screen.getByRole('textbox', { name: 'Edit sentence 2' })).toBeInTheDocument()
  })
})

describe('SegmentRow states', () => {
  it('a failed row shows the reason and a Retry button that calls regenerate', async () => {
    const user = userEvent.setup()
    const onUpdated = vi.fn()
    fetchMock.mockResolvedValue(json(seg('s2', 1, { status: 'queued', take: 2 })))
    renderList([seg('s1', 0), seg('s2', 1, { status: 'failed', error: 'The worker stopped twice.', duration_s: null })], {
      onSegmentUpdated: onUpdated,
    })

    expect(screen.getByRole('alert')).toHaveTextContent('The worker stopped twice.')
    expect(screen.queryByRole('button', { name: 'Regenerate sentence 2' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Play sentence 2' })).toBeDisabled()
    await user.click(screen.getByRole('button', { name: 'Retry sentence 2' }))

    await waitFor(() => expect(onUpdated).toHaveBeenCalled())
    expect(calls()).toEqual([{ method: 'POST', url: '/api/generations/gen1/segments/s2/regenerate', body: undefined }])
  })

  it('regenerate is disabled while queued or generating, and enabled when done', () => {
    renderList([seg('a', 0, { status: 'queued', duration_s: null }), seg('b', 1, { status: 'generating', duration_s: null }), seg('c', 2)])
    expect(screen.getByRole('button', { name: 'Regenerate sentence 1' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Regenerate sentence 2' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Regenerate sentence 3' })).toBeEnabled()
  })

  it('play calls onPlay; the playing row shows Now playing, aria-current and a Pause button', async () => {
    const user = userEvent.setup()
    const onPlay = vi.fn()
    const onPause = vi.fn()
    const { rerender } = render(<SegmentRow generationId={GEN} segment={seg('s1', 0)} number={1} onPlay={onPlay} />)
    await user.click(screen.getByRole('button', { name: 'Play sentence 1' }))
    expect(onPlay).toHaveBeenCalledWith(expect.objectContaining({ id: 's1' }))

    rerender(<SegmentRow generationId={GEN} segment={seg('s1', 0)} number={1} playing progress={0.5} onPause={onPause} />)
    expect(screen.getByText('Now playing')).toBeInTheDocument()
    expect(screen.getByRole('listitem')).toHaveAttribute('aria-current', 'true')
    await user.click(screen.getByRole('button', { name: 'Pause sentence 1' }))
    expect(onPause).toHaveBeenCalled()
  })

  it('a queued row of a cancelled generation shows Cancelled with no spinner', () => {
    renderList([seg('s1', 0), seg('s2', 1, { status: 'queued', duration_s: null })], { generationStatus: 'cancelled' })
    const rows = screen.getAllByRole('listitem')
    expect(within(rows[1]).getByText('Cancelled')).toBeInTheDocument()
    expect(within(rows[1]).queryByText('Queued')).not.toBeInTheDocument()
    expect(rows[1].querySelector('.spinner')).toBeNull()
    expect(within(rows[0]).getByText('Done')).toBeInTheDocument()
  })

  it('a queued row of a running generation still shows Queued', () => {
    render(<SegmentRow generationId={GEN} segment={seg('s1', 0, { status: 'queued', duration_s: null })} generationStatus="generating" number={1} />)
    expect(screen.getByText('Queued')).toBeInTheDocument()
  })

  it('shows the status chip, the take and the timecodes', () => {
    renderList([seg('s1', 0, { duration_s: 5.62 }), seg('s2', 1, { duration_s: 4.18, take: 2 })])
    const rows = screen.getAllByRole('listitem')
    expect(rows[0]).toHaveTextContent('01')
    expect(rows[0]).toHaveTextContent('0:00.000')
    expect(rows[0]).toHaveTextContent('0:05.620')
    expect(rows[1]).toHaveTextContent('0:05.920')
    expect(rows[1]).toHaveTextContent('take 2')
    expect(within(rows[1]).getByText('Done')).toBeInTheDocument()
  })
})

describe('SegmentRow menu, insert and delete', () => {
  it('is keyboard-operable: open the menu, arrow to Delete, confirm deletes that segment', async () => {
    const user = userEvent.setup()
    const onDeleted = vi.fn()
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    renderList(three, { onSegmentDeleted: onDeleted })

    screen.getByRole('button', { name: 'More actions for sentence 2' }).focus()
    await user.keyboard('{Enter}')
    expect(screen.getByRole('menuitem', { name: 'Insert sentence below' })).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    expect(screen.getByRole('menuitem', { name: 'Delete sentence' })).toHaveFocus()
    await user.keyboard('{Enter}')

    const dialog = screen.getByRole('alertdialog', { name: 'Delete sentence 2?' })
    expect(fetchMock).not.toHaveBeenCalled()
    await user.click(within(dialog).getByRole('button', { name: 'Delete sentence' }))

    await waitFor(() => expect(onDeleted).toHaveBeenCalledWith('s2'))
    expect(calls()).toEqual([{ method: 'DELETE', url: '/api/generations/gen1/segments/s2', body: undefined }])
  })

  it('cancelling the delete confirmation sends nothing', async () => {
    const user = userEvent.setup()
    renderList(three)
    await user.click(screen.getByRole('button', { name: 'More actions for sentence 1' }))
    await user.click(screen.getByRole('menuitem', { name: 'Delete sentence' }))
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('Esc closes the menu and returns focus to the trigger', async () => {
    const user = userEvent.setup()
    renderList(three)
    const trigger = screen.getByRole('button', { name: 'More actions for sentence 1' })
    await user.click(trigger)
    expect(trigger).toHaveAttribute('aria-expanded', 'true')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('Insert sentence below opens an empty edit row; Save posts with after_id', async () => {
    const user = userEvent.setup()
    const onInserted = vi.fn()
    fetchMock.mockResolvedValue(json(seg('new', 2, { text: 'A new one.', status: 'queued', duration_s: null }), 201))
    renderList(three, { onSegmentInserted: onInserted })

    await user.click(screen.getByRole('button', { name: 'More actions for sentence 2' }))
    await user.click(screen.getByRole('menuitem', { name: 'Insert sentence below' }))
    const box = screen.getByRole('textbox', { name: 'New sentence 3' })
    expect(box).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Save and generate' })).toBeDisabled()
    await user.type(box, 'A new one.')
    await user.click(screen.getByRole('button', { name: 'Save and generate' }))

    await waitFor(() => expect(onInserted).toHaveBeenCalledWith(expect.objectContaining({ id: 'new' }), 's2'))
    expect(calls()).toEqual([{ method: 'POST', url: '/api/generations/gen1/segments', body: { text: 'A new one.', after_id: 's2' } }])
    expect(screen.queryByRole('textbox', { name: 'New sentence 3' })).not.toBeInTheDocument()
  })

  it('Esc on the new row removes it', async () => {
    const user = userEvent.setup()
    renderList(three)
    await user.click(screen.getByRole('button', { name: 'More actions for sentence 1' }))
    await user.click(screen.getByRole('menuitem', { name: 'Insert sentence below' }))
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('textbox', { name: 'New sentence 2' })).not.toBeInTheDocument()
    expect(fetchMock).not.toHaveBeenCalled()
  })
})

describe('helpers', () => {
  it('formats timecodes as m:ss.mmm', () => {
    expect(formatTimecode(0)).toBe('0:00.000')
    expect(formatTimecode(65.5)).toBe('1:05.500')
  })

  it('orders by idx and adds the pause between known durations', () => {
    const starts = segmentStarts([seg('a', 0, { duration_s: 1 }), seg('b', 1, { duration_s: null }), seg('c', 2)], 500)
    expect(starts.get('a')).toBe(0)
    expect(starts.get('b')).toBe(1.5)
    expect(starts.get('c')).toBe(1.5)
  })
})

describe('SegmentRow part labels (FR-20)', () => {
  it('names a script-paced row "Part n of N" in its number, actions, menu and edit hint', async () => {
    const user = userEvent.setup()
    const s = seg('p5', 5, { brk: 'question', pause_after_ms: 450 })
    const { container } = render(
      <ol>
        <SegmentRow generationId={GEN} segment={s} number={5} total={9} unit="part" playing pauseText=", then a 0.45 s question pause" />
      </ol>,
    )
    expect(container.querySelector('.seg-n')?.textContent).toBe('Part 05 of 9')
    expect(screen.getByText('· Part 5 of 9')).toBeInTheDocument()
    expect(screen.getByText(', then a 0.45 s question pause')).toHaveClass('sr')
    expect(screen.getByRole('button', { name: 'Pause part 5' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Regenerate part 5' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions for part 5' }))
    expect(screen.getByRole('menuitem', { name: 'Insert part below' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Delete part' })).toBeInTheDocument()
    await user.keyboard('{Escape}')
    await user.click(screen.getByRole('button', { name: 'Edit part 5' }))
    expect(screen.getByText(/only this part is regenerated/)).toBeInTheDocument()
  })

  it('keeps "Sentence" labels by default (legacy)', () => {
    render(
      <ol>
        <SegmentRow generationId={GEN} segment={seg('s1', 1)} number={1} />
      </ol>,
    )
    expect(screen.getByRole('button', { name: 'Edit sentence 1' })).toBeInTheDocument()
  })
})
