// The ordered sentences (legacy) or parts (script-paced, FR-14) of a narration, one SegmentRow each, with the
// in/out timecodes worked out from the durations and the pause after each row. Script-paced lists show a quiet
// PauseMarker between rows (DESIGN.md "PauseMarker"). "Insert … below" opens an empty edit row under the row.

import { Fragment, useState, type CSSProperties } from 'react'
import type { BoundaryKind, GenerationStatus, Segment } from '../api/types'
import { NewSegmentRow, SegmentRow } from './SegmentRow'

export interface SegmentListProps {
  generationId: string
  segments: Segment[]
  /** The generation's status, passed to every row's status chip. */
  generationStatus?: GenerationStatus | null
  /** Uniform pause in ms for legacy rows without `pause_after_ms` (the generation's `pause_ms`, default 300). */
  pauseMs?: number
  /** The narration was created with script-aware pacing (`settings.pacing === "script"`). */
  scriptPaced?: boolean
  playingId?: string | null
  /** Playhead position inside the playing sentence, 0–1. */
  playingProgress?: number
  onPlay?: (segment: Segment) => void
  onPause?: () => void
  onSegmentUpdated?: (segment: Segment) => void
  onSegmentDeleted?: (segmentId: string) => void
  onSegmentInserted?: (segment: Segment, afterId: string | null) => void
}

/** The silence after a segment: its own `pause_after_ms`, or the uniform pause for a legacy row. */
export function pauseAfterMs(seg: Segment, pauseMs: number): number {
  return seg.pause_after_ms ?? pauseMs
}

/** Start time (s) of each segment: rows with a known duration, each followed by its own pause. */
export function segmentStarts(segments: Segment[], pauseMs: number): Map<string, number> {
  const starts = new Map<string, number>()
  let t = 0
  for (const seg of segments) {
    starts.set(seg.id, t)
    if (seg.duration_s != null) t += seg.duration_s + pauseAfterMs(seg, pauseMs) / 1000
  }
  return starts
}

/** True for a narration made with script-aware pacing: the setting, or any row with a boundary. */
export function isScriptPaced(segments: Segment[], pacing?: string | null): boolean {
  return pacing === 'script' || segments.some((s) => s.brk != null)
}

const PAUSE_SYMBOL: Partial<Record<BoundaryKind, string>> = { paragraph: '¶', ellipsis: '…', question: '?' }
const PAUSE_NAME: Partial<Record<BoundaryKind, string>> = {
  paragraph: 'paragraph pause',
  ellipsis: 'ellipsis pause',
  question: 'question pause',
}

/** 900 -> "0.9 s", 450 -> "0.45 s", 1000 -> "1 s" (at most two decimals, trailing zeros dropped). */
export function formatPauseSeconds(ms: number): string {
  return `${Number((ms / 1000).toFixed(2))} s`
}

/** Screen-reader text after a row's text: ", then a 0.9 s paragraph pause". */
export function pauseSrText(seg: Segment): string | null {
  if (seg.pause_after_ms == null || seg.pause_after_ms <= 0 || seg.brk == null || seg.brk === 'end') return null
  return `, then a ${formatPauseSeconds(seg.pause_after_ms)} ${PAUSE_NAME[seg.brk] ?? 'pause'}`
}

/** The decorative marker after a row (its fact is also in the row's sr text, so it is aria-hidden). */
export function PauseMarker({ segment }: { segment: Segment }) {
  const ms = segment.pause_after_ms
  if (ms == null || ms <= 0 || segment.brk == null || segment.brk === 'end') return null
  const sym = PAUSE_SYMBOL[segment.brk]
  return (
    <li className={`seg-pause seg-pause-${segment.brk}`} aria-hidden="true" data-testid="pause-marker">
      <span className="sp">
        {sym && <span className="sp-sym">{sym}</span>}
        <span className="sp-len">{formatPauseSeconds(ms)}</span>
        <span className="sp-line" style={{ '--ms': ms } as CSSProperties} />
      </span>
    </li>
  )
}

export function SegmentList({
  generationId,
  segments,
  generationStatus = null,
  pauseMs = 300,
  scriptPaced,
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
  const paced = scriptPaced ?? isScriptPaced(ordered)
  const unit = paced ? 'part' : 'sentence'

  return (
    <ol className="segs" aria-label={paced ? 'Parts' : 'Sentences'}>
      {ordered.map((seg, i) => (
        <Fragment key={seg.id}>
          <SegmentRow
            generationId={generationId}
            segment={seg}
            generationStatus={generationStatus}
            number={i + 1}
            total={ordered.length}
            unit={unit}
            pauseText={paced ? pauseSrText(seg) : null}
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
              unit={unit}
              onInserted={(created, afterId) => {
                setInsertAfter(null)
                onSegmentInserted?.(created, afterId)
              }}
              onCancel={() => setInsertAfter(null)}
            />
          )}
          {paced && i < ordered.length - 1 && <PauseMarker segment={seg} />}
        </Fragment>
      ))}
    </ol>
  )
}
