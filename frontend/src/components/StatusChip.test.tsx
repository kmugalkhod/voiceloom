import { render } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { GenerationStatus, SegmentStatus } from '../api/types'
import { StatusChip, segmentChipStatus } from './StatusChip'

describe('segmentChipStatus (T-35)', () => {
  it('shows unstarted segments of a cancelled generation as Cancelled, with no spinner', () => {
    for (const seg of ['queued', 'generating'] as SegmentStatus[]) {
      const { container, unmount } = render(<StatusChip status={segmentChipStatus(seg, 'cancelled')} />)
      const chip = container.querySelector('.chip')
      expect(chip).toHaveTextContent('Cancelled')
      expect(chip).toHaveClass('chip-cancelled')
      expect(chip?.querySelector('.spinner')).toBeNull()
      expect(chip?.querySelector('.ring')).toBeNull()
      unmount()
    }
  })

  it('keeps finished segments of a cancelled generation as they are', () => {
    expect(segmentChipStatus('done', 'cancelled')).toBe('done')
    expect(segmentChipStatus('failed', 'cancelled')).toBe('failed')
  })

  it('leaves segments alone while the generation is not cancelled', () => {
    const statuses: GenerationStatus[] = ['queued', 'generating', 'done', 'partial', 'failed']
    for (const gen of statuses) {
      expect(segmentChipStatus('queued', gen)).toBe('queued')
      expect(segmentChipStatus('generating', gen)).toBe('generating')
    }
    expect(segmentChipStatus('queued')).toBe('queued')
  })
})
