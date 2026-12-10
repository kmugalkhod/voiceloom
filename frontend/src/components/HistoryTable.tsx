// History table (design "History – populated, download menu open", DESIGN.md "HistoryTable"): title link,
// voice orb and name, created time, sentence count, length, status chip, then the row actions: play, the
// download menu (only when done), Open and delete. At ≤ 640 px the rows stack as cards (CSS), and the
// title cell's `m-sub` line carries the voice and date the hidden columns showed.

import type { CSSProperties } from 'react'
import { Link } from 'react-router-dom'
import type { Generation, GenerationStatus } from '../api/types'
import { ExportMenu } from './ExportMenu'
import { Icon } from './Icon'
import { StatusChip } from './StatusChip'

// --- orb (same derivation as VoiceCard's orbStyle, DESIGN.md "Voice orbs") ---

function hash32(text: string): number {
  let h = 0x811c9dc5
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i)
    h = Math.imul(h, 0x01000193)
  }
  return h >>> 0
}

export function historyOrbStyle(voiceId: string): CSSProperties {
  const h = hash32(voiceId)
  const h1 = h % 360
  const h2 = h1 + 40 + ((h >>> 9) % 81)
  const a = (h >>> 17) % 360
  return { '--h1': h1, '--h2': h2, '--a': `${a}deg` } as CSSProperties
}

// --- formatting ---

const DATE_FMT = new Intl.DateTimeFormat('en-GB', {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
  hour12: false,
})

/** ISO time -> "10 Dec 2026, 14:32" (local time). */
export function formatCreated(iso: string): string {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '–' : DATE_FMT.format(d)
}

/** 65.2 -> "1:05" */
export function formatLength(seconds: number): string {
  const s = Math.round(seconds)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

const HAS_AUDIO: readonly GenerationStatus[] = ['done', 'partial']

/** Play is offered when there is audio to hear: a done or partial narration. */
export function canPlay(g: Generation): boolean {
  return HAS_AUDIO.includes(g.status)
}

/** Length shows for done and partial narrations; the others read "–". */
function lengthText(g: Generation): string {
  return canPlay(g) && g.total_duration_s ? formatLength(g.total_duration_s) : '–'
}

export interface HistoryTableProps {
  items: Generation[]
  onPlay: (g: Generation) => void
  onDelete: (g: Generation) => void
  /** The row whose narration is playing in the page's player. */
  playingId?: string | null
}

export function HistoryTable({ items, onPlay, onDelete, playingId }: HistoryTableProps) {
  return (
    <div className="table-wrap">
      <table className="htable">
        <caption className="sr">Narrations, newest first</caption>
        <thead>
          <tr>
            <th scope="col">Title</th>
            <th scope="col" className="c-voice">
              Voice
            </th>
            <th scope="col" className="c-date">
              Created
            </th>
            <th scope="col" className="num">
              Sentences
            </th>
            <th scope="col" className="num">
              Length
            </th>
            <th scope="col">Status</th>
            <th scope="col">
              <span className="sr">Actions</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {items.map((g) => (
            <HistoryRow key={g.id} g={g} onPlay={onPlay} onDelete={onDelete} playing={playingId === g.id} />
          ))}
        </tbody>
      </table>
    </div>
  )
}

function HistoryRow({
  g,
  onPlay,
  onDelete,
  playing,
}: {
  g: Generation
  onPlay: (g: Generation) => void
  onDelete: (g: Generation) => void
  playing: boolean
}) {
  const voice = g.voice_name || g.voice_id
  const created = formatCreated(g.created_at)
  const href = `/studio/${encodeURIComponent(g.id)}`
  return (
    <tr data-generation-id={g.id} aria-current={playing ? 'true' : undefined}>
      <th scope="row">
        <Link className="row-title" to={href}>
          {g.title}
        </Link>
        <span className="m-sub">
          {voice} · {created}
        </span>
      </th>
      <td className="c-voice">
        <span className="voice-cell">
          <span className="avatar avatar-xs" aria-hidden="true" style={historyOrbStyle(g.voice_id)} />
          <span>
            {voice}
            {g.voice_deleted && (
              <>
                {' '}
                <span className="vdel">(deleted)</span>
              </>
            )}
          </span>
        </span>
      </td>
      <td className="c-date tc">{created}</td>
      <td className="num">{g.segment_count ?? 0}</td>
      <td className="num tc">{lengthText(g)}</td>
      <td>
        <StatusChip status={g.status} />
      </td>
      <td className="c-acts">
        <div className="row-acts">
          <button
            type="button"
            className="ibtn"
            aria-label={`Play ${g.title}`}
            title={`Play ${g.title}`}
            disabled={!canPlay(g)}
            onClick={() => onPlay(g)}
          >
            <Icon name="play" />
          </button>
          <ExportMenu generationId={g.id} title={g.title} variant="icon" disabled={g.status !== 'done'} />
          <Link className="btn btn-ghost btn-s" to={href}>
            <Icon name="open" />
            <span>Open</span>
          </Link>
          <button
            type="button"
            className="ibtn ibtn-danger"
            aria-label={`Delete ${g.title}`}
            title={`Delete ${g.title}`}
            onClick={() => onDelete(g)}
          >
            <Icon name="trash" />
          </button>
        </div>
      </td>
    </tr>
  )
}
