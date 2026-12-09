// A status pill: always an icon plus a word, never colour alone (DESIGN.md "StatusChip", NFR-7).

import type { GenerationStatus, SegmentStatus } from '../api/types'
import { Icon } from './Icon'

export type ChipStatus =
  | 'queued'
  | 'generating'
  | 'preparing'
  | 'done'
  | 'ready'
  | 'failed'
  | 'partial'
  | 'cancelled'

const LOOK: Record<ChipStatus, { cls: string; label: string; mark: 'ring' | 'spinner' | 'check' | 'alert' | 'close' }> = {
  queued: { cls: 'chip-queued', label: 'Queued', mark: 'ring' },
  generating: { cls: 'chip-generating', label: 'Generating', mark: 'spinner' },
  preparing: { cls: 'chip-generating', label: 'Preparing', mark: 'spinner' },
  done: { cls: 'chip-done', label: 'Done', mark: 'check' },
  ready: { cls: 'chip-done', label: 'Ready', mark: 'check' },
  failed: { cls: 'chip-failed', label: 'Failed', mark: 'alert' },
  partial: { cls: 'chip-partial', label: 'Partial', mark: 'alert' },
  cancelled: { cls: 'chip-cancelled', label: 'Cancelled', mark: 'close' },
}

export function formatSeconds(s: number): string {
  return `${s.toFixed(1)} s`
}

export interface StatusChipProps {
  status: ChipStatus
  /** Shown in mono after "Done" (seconds). */
  durationS?: number | null
}

export function StatusChip({ status, durationS }: StatusChipProps) {
  const look = LOOK[status]
  return (
    <span className={`chip ${look.cls}`} data-status={status}>
      {look.mark === 'ring' && <span className="ring" aria-hidden="true" />}
      {look.mark === 'spinner' && <span className="spinner" aria-hidden="true" />}
      {(look.mark === 'check' || look.mark === 'alert' || look.mark === 'close') && <Icon name={look.mark} />}
      <span>{look.label}</span>
      {status === 'done' && durationS != null && <span className="chip-extra">{formatSeconds(durationS)}</span>}
    </span>
  )
}

/**
 * The chip a segment row shows. Cancelling a generation leaves its unstarted segments `queued` in the API (the
 * spec's segment statuses have no `cancelled`), so while the generation is `cancelled` those rows read
 * "Cancelled", with no spinner, instead of "Queued" (T-35). SegmentRow uses this for its chip.
 */
export function segmentChipStatus(segment: SegmentStatus, generation?: GenerationStatus | null): ChipStatus {
  if (generation === 'cancelled' && (segment === 'queued' || segment === 'generating')) return 'cancelled'
  return segment
}
