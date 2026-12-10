// The ordered sentences of a narration, one SegmentRow each, with the in/out timecodes worked out from the
// durations and the pause between sentences. "Insert sentence below" opens an empty edit row under the row.

import { Fragment, useState } from 'react'
import type { GenerationStatus, Segment } from '../api/types'
import { NewSegmentRow, SegmentRow } from './SegmentRow'

export interface SegmentListProps {
  generationId: string
  segments: Segment[]
  /** The generation's status, passed to every row's status chip. */
  generationStatus?: GenerationStatus | null
  /** Pause between sentences in ms (the generation's `pause_ms`, default 300). */
  pauseMs?: number
  playingId?: string | null
  /** Playhead position inside the playing sentence, 0–1. */
  playingProgress?: number
  onPlay?: (segment: Segment) => void
  onPause?: () => void
  onSegmentUpdated?: (segment: Segment) => void
  onSegmentDeleted?: (segmentId: string) => void
  onSegmentInserted?: (segment: Segment, afterId: string | null) => void
}

/** Start time (s) of each segment: sentences with a known duration, joined by the pause. */
export function segmentStarts(segments: Segment[], pauseMs: number): Map<string, number> {
  const starts = new Map<string, number>()
  let t = 0
  for (const seg of segments) {
    starts.set(seg.id, t)
    if (seg.duration_s != null) t += seg.duration_s + pauseMs / 1000
  }
  return starts
}

export function SegmentList({
  generationId,
  segments,
  generationStatus = null,
  pauseMs = 300,
  playingId = null,
  playingProgress = 0,
  onPlay,
  onPause,
  onSegmentUpdated,
  onSegmentDeleted,
  onSegmentInserted,
}: SegmentListProps) {
  const [insertAfter, setInsertAfter] = useState<string | null>(null)
  const ordered = [...segments].sort((a, b) => a.idx - b.idx)
  const starts = segmentStarts(ordered, pauseMs)

  return (
    <ol className="segs" aria-label="Sentences">
      {ordered.map((seg, i) => (
        <Fragment key={seg.id}>
          <SegmentRow
            generationId={generationId}
            segment={seg}
            generationStatus={generationStatus}
            number={i + 1}
            startS={starts.get(seg.id) ?? null}
            playing={seg.id === playingId}
            progress={seg.id === playingId ? playingProgress : 0}
            onPlay={onPlay}
            onPause={onPause}
            onUpdated={onSegmentUpdated}
            onDeleted={(id) => {
              if (insertAfter === id) setInsertAfter(null)
              onSegmentDeleted?.(id)
            }}
            onInsertBelow={setInsertAfter}
          />
          {insertAfter === seg.id && (
            <NewSegmentRow
              generationId={generationId}
              afterId={seg.id}
              number={i + 2}
              onInserted={(created, afterId) => {
                setInsertAfter(null)
                onSegmentInserted?.(created, afterId)
              }}
              onCancel={() => setInsertAfter(null)}
            />
          )}
        </Fragment>
      ))}
    </ol>
  )
}
