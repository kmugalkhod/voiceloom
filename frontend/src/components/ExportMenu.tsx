// Export menu (design "Studio – done, playing, export open"): WAV, MP3, Timings JSON and SRT downloads
// through the exports API. Disabled with a tooltip while sentences are still being generated; a 409 from the
// API (a failed sentence) becomes the "Export needs every sentence done" notice.

import { useEffect, useId, useRef, useState, type MouseEvent } from 'react'
import { exportUrl, fetchExport, isApiError } from '../api/client'
import type { ExportFormat, Segment } from '../api/types'
import { Icon } from './Icon'

export const EXPORT_FORMATS: { format: ExportFormat; label: string; sub: string }[] = [
  { format: 'wav', label: 'WAV', sub: '16-bit, 24 kHz' },
  { format: 'mp3', label: 'MP3', sub: '192 kbps' },
  { format: 'json', label: 'Timings JSON', sub: 'Start and end per sentence' },
  { format: 'srt', label: 'SRT subtitles', sub: 'One cue per sentence' },
]

export interface NotReadyItem {
  segment_id?: string
  index: number
  status: string
}

export interface ExportMenuProps {
  generationId: string
  title: string
  /** The Studio's segments; the button waits while any is queued or generating. */
  segments?: Segment[]
  /**
   * `button` is the Studio's labelled "Export" button. `icon` is the History row's download icon button
   * (design "History – populated, download menu open"): it opens the same menu, without the sub lines.
   */
  variant?: 'button' | 'icon'
  /** Icon variant only: the row's narration is not done yet, so the button is disabled. */
  disabled?: boolean
  /** Called when the API refuses the export (409); the page shows <ExportNotReadyNotice>. */
  onNotReady?: (items: NotReadyItem[]) => void
}

/** "Skerryvore: Episode 1" -> "skerryvore-episode-1" */
export function exportFileStem(title: string): string {
  const stem = title
    .toLowerCase()
    .normalize('NFKD')
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
  return stem || 'narration'
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  // Revoking right after click() can cancel the download in some browsers: let it start first.
  setTimeout(() => URL.revokeObjectURL(url), REVOKE_DELAY_MS)
}

export const REVOKE_DELAY_MS = 10_000

export function ExportMenu({
  generationId,
  title,
  segments = [],
  variant = 'button',
  disabled = false,
  onNotReady,
}: ExportMenuProps) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState<ExportFormat | null>(null)
  const [error, setError] = useState<string | null>(null)
  const wrapRef = useRef<HTMLSpanElement>(null)
  const tipId = useId()

  // Still being generated: the menu waits. A failed sentence leaves it enabled; the API's 409 explains.
  const icon = variant === 'icon'
  const pending = icon
    ? disabled
    : segments.length === 0 || segments.some((s) => s.status === 'queued' || s.status === 'generating')
  const stem = exportFileStem(title)

  useEffect(() => {
    if (!open) return
    const onDoc = (e: globalThis.MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onDoc)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDoc)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  if (pending && icon) {
    return (
      <span className="menu-wrap">
        <button type="button" className="ibtn" aria-label={`Download ${title}`} aria-haspopup="menu" aria-expanded={false} disabled>
          <Icon name="download" />
        </button>
      </span>
    )
  }

  if (pending) {
    return (
      <span className="tip-wrap">
        <button type="button" className="btn btn-secondary" disabled aria-disabled="true" aria-describedby={tipId}>
          <Icon name="download" />
          <span>Export</span>
        </button>
        <span className="tooltip" role="tooltip" id={tipId}>
          {segments.length
            ? `Export unlocks when all ${segments.length} sentences are done`
            : 'Export is not ready yet'}
        </span>
      </span>
    )
  }

  const download = async (e: MouseEvent<HTMLAnchorElement>, format: ExportFormat, filename: string) => {
    e.preventDefault()
    setBusy(format)
    setError(null)
    try {
      saveBlob(await fetchExport(generationId, format), filename)
      setOpen(false)
    } catch (err) {
      if (isApiError(err) && err.status === 409) {
        const details = err.details as { not_ready?: NotReadyItem[] } | undefined
        setOpen(false)
        onNotReady?.(details?.not_ready ?? [])
      } else {
        setError(isApiError(err) ? err.message : 'The export failed. Try again.')
      }
    } finally {
      setBusy(null)
    }
  }

  return (
    <span className="menu-wrap" ref={wrapRef}>
      {icon ? (
        <button
          type="button"
          className="ibtn"
          aria-label={`Download ${title}`}
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          <Icon name="download" />
        </button>
      ) : (
        <button
          type="button"
          className="btn btn-secondary"
          aria-haspopup="menu"
          aria-expanded={open}
          onClick={() => setOpen((o) => !o)}
        >
          <Icon name="download" />
          <span>Export</span>
          <Icon name="chev" className="ic chev" />
        </button>
      )}
      {open && (
        <div className="popover export-pop" role="menu" aria-label="Export formats">
          {EXPORT_FORMATS.map(({ format, label, sub }) => {
            const filename = `${stem}.${format}`
            return (
              <a
                key={format}
                role="menuitem"
                className="menu-item"
                href={exportUrl(generationId, format)}
                download={filename}
                aria-busy={busy === format}
                onClick={(e) => void download(e, format, filename)}
              >
                <Icon name="download" />
                {icon ? (
                  <span>{busy === format ? 'Preparing…' : label}</span>
                ) : (
                  <span className="mi-text">
                    <span>{label}</span>
                    <span className="mi-sub">{busy === format ? 'Preparing…' : sub}</span>
                  </span>
                )}
              </a>
            )
          })}
          {error && (
            <p className="mi-sub" role="alert">
              {error}
            </p>
          )}
        </div>
      )}
    </span>
  )
}

/** "Export needs every sentence done. Not ready: sentence 04 (failed)." */
export function ExportNotReadyNotice({ items, onDismiss }: { items: NotReadyItem[]; onDismiss: () => void }) {
  const list = items.map((it) => `sentence ${String(it.index).padStart(2, '0')} (${it.status})`).join(', ')
  return (
    <div className="notice notice-err" role="alert">
      <Icon name="alert" />
      <div>
        <p>
          <strong>Export needs every sentence done.</strong>
          {list ? ` Not ready: ${list}.` : ''}
        </p>
        <p className="notice-sub">Retry it, or edit or delete it, then export again.</p>
      </div>
      <button type="button" className="ibtn" aria-label="Dismiss" title="Dismiss" onClick={onDismiss}>
        <Icon name="close" />
      </button>
    </div>
  )
}
