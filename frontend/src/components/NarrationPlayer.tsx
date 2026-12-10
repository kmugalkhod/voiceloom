// Sticky narration player (design "Studio – done, playing"): plays the done segments in order, waiting each
// segment's own `pause_after_ms` (legacy segments: the generation's uniform pause) before the next one, moves
// the active block, the playhead and "Part/Sentence n of N", and tells the page which segment is playing so
// the row can show its now-playing highlight.

import { useCallback, useEffect, useImperativeHandle, useMemo, useRef, useState, type KeyboardEvent, type Ref } from 'react'
import { segmentAudioUrl } from '../api/client'
import type { Segment } from '../api/types'
import { Icon } from './Icon'

export interface NarrationPlayerHandle {
  /** Start playing at this segment (row "Play sentence n", History "play"). */
  playFrom: (segmentId: string) => void
  pause: () => void
}

export interface NarrationPlayerProps {
  segments: Segment[]
  /** Gap after legacy segments with no `pause_after_ms`, from the generation settings (default 300 ms). */
  pauseMs?: number
  /** Script-paced narration: the player says "Part n of N". Default: any segment has a boundary. */
  scriptPaced?: boolean
  /** Start playing from the first sentence on mount (History "play"). */
  autoPlay?: boolean
  /** Called with the active segment id (or null when stopped at the end) and whether it is playing. */
  onActiveChange?: (segmentId: string | null, playing: boolean) => void
  ref?: Ref<NarrationPlayerHandle>
}

const BAR_HEIGHTS = [28, 41, 54, 67, 80, 93, 34, 48, 60, 74, 86]

/** 62.24 -> "1:02.240" */
export function formatClock(seconds: number, withMs = true): string {
  const s = Math.max(0, seconds)
  const m = Math.floor(s / 60)
  const rest = s - m * 60
  if (!withMs) return `${m}:${String(Math.floor(rest)).padStart(2, '0')}`
  const whole = Math.floor(rest)
  const ms = Math.round((rest - whole) * 1000)
  return `${m}:${String(whole).padStart(2, '0')}.${String(ms).padStart(3, '0')}`
}

function prefersReducedMotion(): boolean {
  return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches
}

export function NarrationPlayer({
  segments,
  pauseMs = 300,
  scriptPaced,
  autoPlay = false,
  onActiveChange,
  ref,
}: NarrationPlayerProps) {
  const playable = useMemo(
    () =>
      [...segments]
        .filter((s) => s.status === 'done' && (s.duration_s ?? 0) > 0)
        .sort((a, b) => a.idx - b.idx),
    [segments],
  )
  /** The silence after playable segment i: its own pause, or the uniform one for a legacy segment. */
  const gapMs = useCallback((i: number) => playable[i]?.pause_after_ms ?? pauseMs, [playable, pauseMs])
  const starts = useMemo(() => {
    const out: number[] = []
    for (let i = 0; i < playable.length; i++) {
      out.push(i === 0 ? 0 : out[i - 1] + (playable[i - 1].duration_s ?? 0) + gapMs(i - 1) / 1000)
    }
    return out
  }, [playable, gapMs])
  const unit = (scriptPaced ?? segments.some((s) => s.brk != null)) ? 'part' : 'sentence'
  const Unit = unit === 'part' ? 'Part' : 'Sentence'
  const total = playable.length
    ? starts[playable.length - 1] + (playable[playable.length - 1].duration_s ?? 0)
    : 0

  const audioRef = useRef<HTMLAudioElement>(null)
  const gapTimer = useRef<number | null>(null)
  const [current, setCurrent] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [offset, setOffset] = useState(0)
  const [finished, setFinished] = useState(false)

  const active = playable[Math.min(current, Math.max(playable.length - 1, 0))]
  const activeId = active?.id ?? null

  const clearGap = () => {
    if (gapTimer.current !== null) {
      window.clearTimeout(gapTimer.current)
      gapTimer.current = null
    }
  }

  const startAt = useCallback(
    (i: number) => {
      clearGap()
      const seg = playable[i]
      const audio = audioRef.current
      if (!seg || !audio) return
      setCurrent(i)
      setOffset(0)
      setFinished(false)
      audio.src = segmentAudioUrl(seg.id, seg.take)
      setPlaying(true)
      void audio.play()?.catch(() => setPlaying(false))
    },
    [playable],
  )

  const pause = useCallback(() => {
    clearGap()
    audioRef.current?.pause()
    setPlaying(false)
  }, [])

  const toggle = () => {
    if (playing) {
      pause()
      return
    }
    const audio = audioRef.current
    if (!audio || !active) return
    if (finished || !audio.src) {
      startAt(finished ? 0 : current)
      return
    }
    setPlaying(true)
    void audio.play()?.catch(() => setPlaying(false))
  }

  useImperativeHandle(
    ref,
    () => ({
      playFrom: (segmentId: string) => {
        const i = playable.findIndex((s) => s.id === segmentId)
        if (i >= 0) startAt(i)
      },
      pause,
    }),
    [playable, startAt, pause],
  )

  const onEnded = () => {
    const next = current + 1
    if (next >= playable.length) {
      setPlaying(false)
      setFinished(true)
      setOffset(playable[current]?.duration_s ?? 0)
      return
    }
    setOffset(playable[current]?.duration_s ?? 0)
    gapTimer.current = window.setTimeout(() => {
      gapTimer.current = null
      startAt(next)
    }, gapMs(current))
  }

  // Tell the page which row is playing, and keep that row in view.
  useEffect(() => {
    onActiveChange?.(finished ? null : activeId, playing)
  }, [activeId, playing, finished, onActiveChange])

  useEffect(() => {
    if (!playing || !activeId) return
    const row = document.querySelector(`[data-segment-id="${CSS.escape(activeId)}"]`)
    row?.scrollIntoView?.({ block: 'nearest', behavior: prefersReducedMotion() ? 'auto' : 'smooth' })
  }, [activeId, playing])

  useEffect(() => {
    if (autoPlay && playable.length) startAt(0)
    // Only on mount: autoPlay means "start once when opened".
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => clearGap, [])

  if (!playable.length) return null

  const position = Math.min(total, (starts[current] ?? 0) + offset)
  const n = current + 1
  const N = playable.length

  const onKeyDown = (e: KeyboardEvent) => {
    const go = (i: number) => {
      e.preventDefault()
      startAt(Math.max(0, Math.min(N - 1, i)))
    }
    if (e.key === 'ArrowRight' || e.key === 'ArrowUp') go(current + 1)
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') go(current - 1)
    else if (e.key === 'Home') go(0)
    else if (e.key === 'End') go(N - 1)
  }

  return (
    <div className="player" role="region" aria-label="Narration player">
      <audio
        ref={audioRef}
        preload="auto"
        onTimeUpdate={(e) => setOffset(e.currentTarget.currentTime)}
        onEnded={onEnded}
        hidden
      />
      <div className="transport">
        <button
          type="button"
          className="ibtn"
          aria-label={`Previous ${unit}`}
          title={`Previous ${unit}`}
          disabled={current === 0}
          onClick={() => startAt(current - 1)}
        >
          <Icon name="prev" />
        </button>
        <button
          type="button"
          className="play-main"
          aria-label={playing ? 'Pause narration' : 'Play narration'}
          onClick={toggle}
        >
          <Icon name={playing ? 'pause' : 'play'} />
        </button>
        <button
          type="button"
          className="ibtn"
          aria-label={`Next ${unit}`}
          title={`Next ${unit}`}
          disabled={current >= N - 1}
          onClick={() => startAt(current + 1)}
        >
          <Icon name="next" />
        </button>
      </div>
      <div className="timeline-wrap">
        <div className="timeline-top">
          <span className="tl-now">
            <strong>
              {Unit} {n}
            </strong>{' '}
            of {N}
          </span>
          <span className="tl-time">
            <span className="tc">{formatClock(position)}</span> / <span className="tc">{formatClock(total)}</span>
          </span>
        </div>
        <div
          className="timeline"
          role="slider"
          tabIndex={0}
          aria-label="Narration position"
          aria-valuemin={0}
          aria-valuemax={Math.round(total)}
          aria-valuenow={Math.round(position)}
          aria-valuetext={`${Unit} ${n} of ${N}, ${formatClock(position, false)} of ${formatClock(total, false)}`}
          onKeyDown={onKeyDown}
        >
          {playable.map((s, i) => {
            const bars = Math.max(3, Math.min(14, Math.round((s.duration_s ?? 0) * 1.6)))
            const cls = i === current && !finished ? 'blk blk-active' : i < current || finished ? 'blk blk-past' : 'blk'
            return (
              <span
                key={s.id}
                className={cls}
                style={{ flex: `${s.duration_s} 1 0` }}
                data-testid="timeline-block"
                onClick={() => startAt(i)}
              >
                {Array.from({ length: bars }, (_, b) => (
                  <i key={b} style={{ height: `${BAR_HEIGHTS[(b + i * 3) % BAR_HEIGHTS.length]}%` }} />
                ))}
              </span>
            )
          })}
          <span className="playhead" style={{ left: `${total ? (position / total) * 100 : 0}%` }} />
        </div>
      </div>
    </div>
  )
}
