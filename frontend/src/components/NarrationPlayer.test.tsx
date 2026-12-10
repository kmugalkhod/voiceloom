import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Segment } from '../api/types'
import { NarrationPlayer, formatClock } from './NarrationPlayer'

function seg(idx: number, duration: number, status: Segment['status'] = 'done'): Segment {
  return { id: `S${idx}`, generation_id: 'G1', idx, text: `S${idx}.`, status, error: null, duration_s: duration, take: 1 }
}

const segments = [seg(0, 2), seg(1, 3), seg(2, 1.5)]

beforeEach(() => {
  vi.useFakeTimers()
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
  vi.spyOn(HTMLMediaElement.prototype, 'pause').mockImplementation(() => {})
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
})

function audio(container: HTMLElement): HTMLAudioElement {
  return container.querySelector('audio') as HTMLAudioElement
}

function activeBlock(): number {
  return screen.getAllByTestId('timeline-block').findIndex((b) => b.classList.contains('blk-active'))
}

describe('NarrationPlayer', () => {
  it('has labelled controls and a slider with a value text', () => {
    render(<NarrationPlayer segments={segments} />)
    expect(screen.getByRole('region', { name: 'Narration player' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Play narration' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Previous sentence' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Next sentence' })).toBeInTheDocument()
    const slider = screen.getByRole('slider', { name: 'Narration position' })
    expect(slider).toHaveAttribute('aria-valuetext', 'Sentence 1 of 3, 0:00 of 0:07')
  })

  it('moves to the next segment after the pause and marks the active segment', () => {
    const onActiveChange = vi.fn()
    const { container } = render(<NarrationPlayer segments={segments} pauseMs={300} onActiveChange={onActiveChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'Play narration' }))
    expect(audio(container).src).toContain('/api/segments/S0/audio?take=1')
    expect(screen.getByRole('button', { name: 'Pause narration' })).toBeInTheDocument()
    expect(activeBlock()).toBe(0)
    expect(onActiveChange).toHaveBeenLastCalledWith('S0', true)

    fireEvent.ended(audio(container))
    // Still in the gap: the next sentence has not started yet.
    act(() => void vi.advanceTimersByTime(299))
    expect(activeBlock()).toBe(0)
    act(() => void vi.advanceTimersByTime(1))
    expect(activeBlock()).toBe(1)
    expect(audio(container).src).toContain('/api/segments/S1/audio')
    expect(screen.getByText('Sentence 2')).toBeInTheDocument()
    expect(onActiveChange).toHaveBeenLastCalledWith('S1', true)
    // The playhead sits at the start of sentence 2: 2 s + 0.3 s pause.
    expect(screen.getByRole('slider')).toHaveAttribute('aria-valuetext', 'Sentence 2 of 3, 0:02 of 0:07')
  })

  it('stops after the last sentence', () => {
    const onActiveChange = vi.fn()
    const { container } = render(<NarrationPlayer segments={[seg(0, 1)]} onActiveChange={onActiveChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'Play narration' }))
    fireEvent.ended(audio(container))
    expect(screen.getByRole('button', { name: 'Play narration' })).toBeInTheDocument()
    expect(onActiveChange).toHaveBeenLastCalledWith(null, false)
  })

  it('seeks to a sentence with the keyboard and the next/previous buttons', () => {
    const { container } = render(<NarrationPlayer segments={segments} />)
    fireEvent.keyDown(screen.getByRole('slider'), { key: 'End' })
    expect(activeBlock()).toBe(2)
    expect(audio(container).src).toContain('/api/segments/S2/audio')
    fireEvent.click(screen.getByRole('button', { name: 'Previous sentence' }))
    expect(activeBlock()).toBe(1)
    fireEvent.click(screen.getAllByTestId('timeline-block')[0])
    expect(activeBlock()).toBe(0)
  })

  it('skips sentences that are not done', () => {
    render(<NarrationPlayer segments={[seg(0, 2), seg(1, 0, 'failed'), seg(2, 1)]} />)
    expect(screen.getAllByTestId('timeline-block')).toHaveLength(2)
  })
})

describe('formatClock', () => {
  it('formats minutes, seconds and milliseconds', () => {
    expect(formatClock(62.24)).toBe('1:02.240')
    expect(formatClock(62.24, false)).toBe('1:02')
  })
})
