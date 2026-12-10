import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { Segment } from '../api/types'
import { formatPauseSeconds, isScriptPaced, SegmentList, segmentStarts } from './SegmentList'

function seg(id: string, idx: number, over: Partial<Segment> = {}): Segment {
  return {
    id,
    generation_id: 'gen1',
    idx,
    text: `Text ${id}.`,
    status: 'done',
    error: null,
    duration_s: 2,
    take: 1,
    ...over,
  }
}

// AC-9: "The Ganga. It flows east.\nWhy?\n\nIt waits... and then it floods. Done."
const paced = [
  seg('p1', 1, { text: 'The Ganga. It flows east.', brk: 'line', pause_after_ms: 350 }),
  seg('p2', 2, { text: 'Why?', brk: 'paragraph', pause_after_ms: 900 }),
  seg('p3', 3, { text: 'It waits...', brk: 'ellipsis', pause_after_ms: 800 }),
  seg('p4', 4, { text: 'and then it floods. Done.', brk: 'end', pause_after_ms: 0 }),
]
const legacy = [seg('l1', 1), seg('l2', 2), seg('l3', 3)]

function markers(container: HTMLElement): string[] {
  return Array.from(container.querySelectorAll('.seg-pause')).map((m) => m.textContent ?? '')
}

describe('SegmentList pause markers (FR-20)', () => {
  it('shows ¶ 0.9 s after a paragraph, … 0.8 s after an ellipsis and no symbol after a line break', () => {
    const { container } = render(<SegmentList generationId="gen1" segments={paced} scriptPaced />)
    expect(markers(container)).toEqual(['0.35 s', '¶0.9 s', '…0.8 s'])
    const list = container.querySelectorAll('.seg-pause')
    expect(list[0].className).toBe('seg-pause seg-pause-line')
    expect(list[0].querySelector('.sp-sym')).toBeNull()
    expect(list[1].querySelector('.sp-sym')?.textContent).toBe('¶')
    expect(list[1].className).toContain('seg-pause-paragraph')
    expect(list[1].getAttribute('aria-hidden')).toBe('true')
    expect((list[1].querySelector('.sp-line') as HTMLElement).style.getPropertyValue('--ms')).toBe('900')
  })

  it('reads as Parts: "Part n of N" rows, part action labels and the pause in sr text', () => {
    render(<SegmentList generationId="gen1" segments={paced} scriptPaced />)
    const list = screen.getByRole('list', { name: 'Parts' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(4) // markers are aria-hidden
    const rows = list.querySelectorAll('li.seg')
    expect(rows[0].querySelector('.seg-n')?.textContent).toBe('Part 01 of 4')
    expect(rows[3].querySelector('.seg-n')?.textContent).toBe('Part 04 of 4')
    expect(screen.getByRole('button', { name: 'Edit part 2' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'More actions for part 1' })).toBeInTheDocument()
    expect(rows[1].querySelector('.seg-text')?.textContent).toBe('Why?, then a 0.9 s paragraph pause')
    expect(rows[3].querySelector('.seg-text')?.textContent).toBe('and then it floods. Done.')
  })

  it('shows the now-playing part as "Part n of N"', () => {
    render(<SegmentList generationId="gen1" segments={paced} scriptPaced playingId="p2" />)
    expect(screen.getByText('· Part 2 of 4')).toBeInTheDocument()
  })

  it('detects script pacing from the rows when the flag is not given', () => {
    const { container } = render(<SegmentList generationId="gen1" segments={paced} />)
    expect(markers(container)).toHaveLength(3)
    expect(isScriptPaced(legacy)).toBe(false)
    expect(isScriptPaced(legacy, 'script')).toBe(true)
  })

  it('a legacy list shows no markers and "Sentence n of N"', () => {
    const { container } = render(<SegmentList generationId="gen1" segments={legacy} pauseMs={300} />)
    expect(markers(container)).toEqual([])
    const list = screen.getByRole('list', { name: 'Sentences' })
    expect(list.querySelector('.seg-n')?.textContent).toBe('Sentence 01 of 3')
    expect(screen.getByRole('button', { name: 'Edit sentence 1' })).toBeInTheDocument()
  })

  it('timecodes add each row its own pause, legacy rows the uniform pause', () => {
    const starts = segmentStarts(paced, 300)
    expect([...starts.values()]).toEqual([0, 2.35, 5.25, 8.05])
    expect([...segmentStarts(legacy, 300).values()]).toEqual([0, 2.3, 4.6])
  })

  it('formats pause lengths with at most two decimals', () => {
    expect(formatPauseSeconds(900)).toBe('0.9 s')
    expect(formatPauseSeconds(450)).toBe('0.45 s')
    expect(formatPauseSeconds(350)).toBe('0.35 s')
    expect(formatPauseSeconds(1000)).toBe('1 s')
  })
})
