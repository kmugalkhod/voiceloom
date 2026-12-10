// Voice tiles (DESIGN.md "VoiceCard", mockup "Voices – populated").
// - Stock: orb, name, "language · gender", and a preview toggle (equaliser + accent pause while playing).
// - Cloned: a wider card with a 44 px orb, meta, "Added …", a status chip, preview when ready, and a ⋯ menu
//   with Rename and Delete voice (through ConfirmDialog). Preparing and failed voices show a note.
// - A ready cloned voice hosts the ReferencePanel (T-16) and, when its reference_outdated flag is set, the
//   "Prepared with an older version" hint with a Prepare again button.
// Previews call GET /api/voices/{id}/preview; a 202 keeps a spinner on the button and polls until ready.

import { useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent, type RefObject } from 'react'
import { ApiError, deleteVoice, fetchVoicePreview, prepareVoice, renameVoice } from '../api/client'
import type { Voice } from '../api/types'
import { engineName } from '../api/useHealth'
import { ConfirmDialog } from './ConfirmDialog'
import { Icon } from './Icon'
import { ReferencePanel, type Playback } from './ReferencePanel'
import { StatusChip } from './StatusChip'

// --- orb ---

function hash32(text: string): number {
  let h = 0x811c9dc5
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i)
    h = Math.imul(h, 0x01000193)
  }
  return h >>> 0
}

/** Two hues and an angle derived from the voice id (DESIGN.md "Voice orbs"). */
export function orbStyle(voiceId: string): CSSProperties {
  const h = hash32(voiceId)
  const h1 = h % 360
  const h2 = h1 + 40 + ((h >>> 9) % 81)
  const a = (h >>> 17) % 360
  return { '--h1': h1, '--h2': h2, '--a': `${a}deg` } as CSSProperties
}

export function VoiceOrb({ voiceId, size = 'm' }: { voiceId: string; size?: 'xs' | 'm' | 'l' }) {
  const cls = size === 'l' ? 'avatar avatar-l' : size === 'xs' ? 'avatar avatar-xs' : 'avatar'
  return <span className={cls} aria-hidden="true" style={orbStyle(voiceId)} />
}

// --- labels ---

const LANGUAGES: Record<string, string> = {
  'en-us': 'American English',
  a: 'American English',
  'en-gb': 'British English',
  b: 'British English',
  en: 'English',
}

export function languageLabel(language: string): string {
  return LANGUAGES[language.toLowerCase()] ?? language
}

/** "female" / "male" from a Kokoro voice id prefix (af_, am_, bf_, bm_), else null. */
export function voiceGender(voice: Voice): string | null {
  const raw = (voice.engine_voice_id ?? voice.id).split(':').pop() ?? ''
  const m = /^[a-z]([fm])_/.exec(raw)
  if (!m) return null
  return m[1] === 'f' ? 'female' : 'male'
}

const DATE_FMT = new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric' })

export function addedLabel(iso: string | null | undefined): string | null {
  if (!iso) return null
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? null : `Added ${DATE_FMT.format(d)}`
}

// --- preview playback: one preview at a time across all cards ---

export const PREVIEW_POLL_MS = 1500
const PREVIEW_MAX_POLLS = 80

let stopCurrentPreview: (() => void) | null = null

/** The one-at-a-time rule for other players on the page (the reference clip): starting one stops the rest. */
export const sharedPlayback: Playback = {
  claim: (stop) => {
    if (stopCurrentPreview !== stop) stopCurrentPreview?.()
    stopCurrentPreview = stop
  },
  release: (stop) => {
    if (stopCurrentPreview === stop) stopCurrentPreview = null
  },
}

export type PreviewState = 'idle' | 'loading' | 'playing'

export function usePreview(voiceId: string) {
  const [state, setState] = useState<PreviewState>('idle')
  const [error, setError] = useState<string | null>(null)
  const session = useRef<{ cancelled: boolean; audio?: HTMLAudioElement; url?: string; timer?: ReturnType<typeof setTimeout> } | null>(null)

  const stop = () => {
    const s = session.current
    if (!s) return
    s.cancelled = true
    if (s.timer) clearTimeout(s.timer)
    if (s.audio) s.audio.pause()
    if (s.url) URL.revokeObjectURL(s.url)
    session.current = null
    if (stopCurrentPreview === stop) stopCurrentPreview = null
    setState('idle')
  }

  const start = () => {
    stopCurrentPreview?.()
    const s: NonNullable<typeof session.current> = { cancelled: false }
    session.current = s
    stopCurrentPreview = stop
    setError(null)
    setState('loading')
    let polls = 0
    const attempt = async () => {
      try {
        const res = await fetchVoicePreview(voiceId)
        if (s.cancelled) return
        if (res.state === 'pending') {
          if (++polls >= PREVIEW_MAX_POLLS) return stop()
          s.timer = setTimeout(() => void attempt(), PREVIEW_POLL_MS)
          return
        }
        s.url = URL.createObjectURL(res.blob)
        const audio = new Audio(s.url)
        s.audio = audio
        audio.onended = () => {
          if (session.current === s) stop()
        }
        setState('playing')
        await audio.play()
      } catch (err) {
        if (s.cancelled) return
        stop() // a non-202 error ends the polling: the preview failed, so say why
        setError(err instanceof ApiError ? err.message : 'Couldn’t play the preview.')
      }
    }
    void attempt()
  }

  // Stop the preview when the card unmounts.
  const stopRef = useRef(stop)
  useEffect(() => {
    stopRef.current = stop
  })
  useEffect(() => () => stopRef.current(), [])

  return { state, error, toggle: () => (state === 'idle' ? start() : stop()) }
}

export function PreviewButton({
  voice,
  state,
  onToggle,
  small = false,
  error = null,
}: {
  voice: Voice
  state: PreviewState
  onToggle: () => void
  small?: boolean
  /** The last preview failure; shown as the button's tooltip where there is no room for a note. */
  error?: string | null
}) {
  const label = state === 'playing' ? `Stop preview of ${voice.name}` : `Preview ${voice.name}`
  return (
    <button
      type="button"
      className={['ibtn', small && 'ibtn-s', state === 'playing' && 'ibtn-on'].filter(Boolean).join(' ')}
      aria-label={label}
      title={error ?? label}
      aria-busy={state === 'loading' || undefined}
      onClick={onToggle}
    >
      {state === 'loading' ? <span className="spinner" aria-hidden="true" /> : <Icon name={state === 'playing' ? 'pause' : 'play'} />}
    </button>
  )
}

function PreviewError({ message }: { message: string }) {
  return (
    <p className="vc-note vc-err" role="alert">
      <Icon name="alert" className="ic ic-s" />
      {message}
    </p>
  )
}

function Equaliser() {
  return (
    <span className="eq" aria-hidden="true">
      <i />
      <i />
      <i />
      <i />
    </span>
  )
}

// --- cards ---

export interface VoiceCardProps {
  voice: Voice
  /** The voice changed: renamed, or sent to `preparing` by a re-pick or Prepare again. */
  onRenamed?: (voice: Voice) => void
  onDeleted?: (voiceId: string) => void
}

export function VoiceCard(props: VoiceCardProps) {
  return props.voice.kind === 'cloned' ? <ClonedVoiceCard {...props} /> : <StockVoiceCard voice={props.voice} />
}

function StockVoiceCard({ voice }: { voice: Voice }) {
  const preview = usePreview(voice.id)
  const gender = voiceGender(voice)
  const meta = [languageLabel(voice.language), gender].filter(Boolean).join(' · ')
  return (
    <li className={preview.state === 'playing' ? 'vcard vcard-playing' : 'vcard'} title={voice.licence ? `Licence: ${voice.licence}` : undefined}>
      <VoiceOrb voiceId={voice.id} />
      <div className="vc-text">
        <h3>{voice.name}</h3>
        <p className="vc-meta">{meta}</p>
        {preview.error && <PreviewError message={preview.error} />}
      </div>
      {preview.state === 'playing' && <Equaliser />}
      <div className="vc-actions">
        <PreviewButton voice={voice} state={preview.state} onToggle={preview.toggle} />
      </div>
    </li>
  )
}

function ClonedVoiceCard({ voice, onRenamed, onDeleted }: VoiceCardProps) {
  const preview = usePreview(voice.id)
  const [menuOpen, setMenuOpen] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const moreRef = useRef<HTMLButtonElement>(null)

  const meta = ['Cloned', engineName(voice.engine), languageLabel(voice.language)].filter(Boolean).join(' · ')
  const added = addedLabel(voice.created_at)
  const hasRef = voice.status === 'ready'
  const cls = `vcard vcard-cloned vcard-${voice.status}${hasRef ? ' has-ref' : ''}${preview.state === 'playing' ? ' vcard-playing' : ''}${menuOpen ? ' vcard-menu-open' : ''}`

  const prepareAgain = async () => {
    setBusy(true)
    setError(null)
    try {
      const updated = await prepareVoice(voice.id)
      onRenamed?.({ ...voice, ...updated })
    } catch (err) {
      setError(`Couldn’t prepare the voice again: ${err instanceof ApiError ? err.message : 'unknown error'}`)
    } finally {
      setBusy(false)
    }
  }

  const doDelete = async () => {
    setBusy(true)
    setError(null)
    try {
      await deleteVoice(voice.id)
      setConfirming(false)
      onDeleted?.(voice.id)
    } catch (err) {
      setConfirming(false)
      setError(`Couldn’t delete this voice: ${err instanceof ApiError ? err.message : 'unknown error'}`)
    } finally {
      setBusy(false)
    }
  }

  const doRename = async (name: string) => {
    const trimmed = name.trim()
    if (!trimmed || trimmed === voice.name) {
      setRenaming(false)
      return
    }
    setBusy(true)
    setError(null)
    try {
      const updated = await renameVoice(voice.id, trimmed)
      setRenaming(false)
      onRenamed?.({ ...voice, ...updated, name: updated?.name ?? trimmed })
    } catch (err) {
      setError(`Couldn’t rename this voice: ${err instanceof ApiError ? err.message : 'unknown error'}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <li className={cls}>
      <VoiceOrb voiceId={voice.id} size="l" />
      <div className="vc-text">
        {renaming ? (
          <RenameField voice={voice} busy={busy} onSave={doRename} onCancel={() => setRenaming(false)} />
        ) : (
          <h3>{voice.name}</h3>
        )}
        <p className="vc-meta">{meta}</p>
        {added && <p className="vc-date">{added}</p>}
        {voice.status === 'preparing' && <p className="vc-note">Transcribing the sample on this Mac…</p>}
        {voice.status === 'failed' && voice.error && (
          <p className="vc-note vc-err">
            <Icon name="alert" className="ic ic-s" />
            {voice.error}
          </p>
        )}
        {error && (
          <p className="vc-note vc-err" role="alert">
            <Icon name="alert" className="ic ic-s" />
            {error}
          </p>
        )}
        {preview.error && <PreviewError message={preview.error} />}
      </div>
      <div className="vc-side">
        <StatusChip status={voice.status} />
        <div className="vc-actions">
          {preview.state === 'playing' && <Equaliser />}
          {voice.status === 'ready' && <PreviewButton voice={voice} state={preview.state} onToggle={preview.toggle} />}
          <button
            ref={moreRef}
            type="button"
            className="ibtn"
            aria-label={`More actions for ${voice.name}`}
            title={`More actions for ${voice.name}`}
            aria-haspopup="menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((o) => !o)}
          >
            <Icon name="more" />
          </button>
          {menuOpen && (
            <VoiceMenu
              label={voice.name}
              anchor={moreRef}
              onClose={() => setMenuOpen(false)}
              onRename={() => {
                setMenuOpen(false)
                setRenaming(true)
              }}
              onDelete={() => {
                setMenuOpen(false)
                setConfirming(true)
              }}
            />
          )}
        </div>
      </div>
      {hasRef && voice.reference_outdated && (
        <div className="ref-hint" role="note">
          <Icon name="info" />
          <p>
            <strong>Prepared with an older version.</strong> Prepare again for better quality. It takes about half a
            minute; your sample isn’t uploaded again.
          </p>
          <button type="button" className="btn btn-secondary btn-s" disabled={busy} onClick={() => void prepareAgain()}>
            <Icon name="regen" />
            <span>Prepare again</span>
          </button>
        </div>
      )}
      {hasRef && (
        <ReferencePanel voice={voice} onVoiceChange={(v) => onRenamed?.(v)} onError={setError} playback={sharedPlayback} />
      )}
      <ConfirmDialog
        open={confirming}
        title={`Delete “${voice.name}”?`}
        confirmLabel="Delete voice"
        busy={busy}
        onConfirm={() => void doDelete()}
        onCancel={() => setConfirming(false)}
      >
        This removes the sample and its prepared files from this Mac. Narrations already made with it keep their
        audio and show the voice as deleted.
      </ConfirmDialog>
    </li>
  )
}

function RenameField({ voice, busy, onSave, onCancel }: { voice: Voice; busy: boolean; onSave: (name: string) => void; onCancel: () => void }) {
  const [name, setName] = useState(voice.name)
  const inputRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    inputRef.current?.focus()
    inputRef.current?.select()
  }, [])
  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      onSave(name)
    } else if (e.key === 'Escape') {
      e.preventDefault()
      onCancel()
    }
  }
  return (
    <form
      className="field"
      onSubmit={(e) => {
        e.preventDefault()
        onSave(name)
      }}
    >
      <input
        ref={inputRef}
        className="input"
        aria-label={`New name for ${voice.name}`}
        value={name}
        maxLength={80}
        disabled={busy}
        onChange={(e) => setName(e.target.value)}
        onKeyDown={onKeyDown}
      />
      <span className="row-wrap">
        <button type="submit" className="btn btn-primary btn-s" disabled={busy || !name.trim()}>
          <span>Save</span>
        </button>
        <button type="button" className="btn btn-ghost btn-s" onClick={onCancel} disabled={busy}>
          <span>Cancel</span>
        </button>
      </span>
    </form>
  )
}

function VoiceMenu({
  label,
  anchor,
  onClose,
  onRename,
  onDelete,
}: {
  label: string
  anchor: RefObject<HTMLButtonElement | null>
  onClose: () => void
  onRename: () => void
  onDelete: () => void
}) {
  const menuRef = useRef<HTMLDivElement>(null)
  const id = useId()

  useEffect(() => {
    menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus()
    const onDown = (e: MouseEvent) => {
      const t = e.target as Node
      if (!menuRef.current?.contains(t) && !anchor.current?.contains(t)) onClose()
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [anchor, onClose])

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])
    const i = items.indexOf(document.activeElement as HTMLElement)
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      items[(i + 1) % items.length]?.focus()
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      items[(i - 1 + items.length) % items.length]?.focus()
    } else if (e.key === 'Escape' || e.key === 'Tab') {
      if (e.key === 'Escape') e.preventDefault()
      onClose()
      anchor.current?.focus()
    }
  }

  return (
    <div ref={menuRef} id={id} className="popover row-menu" role="menu" aria-label={label} onKeyDown={onKeyDown}>
      <button type="button" role="menuitem" className="menu-item" onClick={onRename}>
        <Icon name="rename" />
        <span>Rename</span>
      </button>
      <button type="button" role="menuitem" className="menu-item menu-danger" onClick={onDelete}>
        <Icon name="trash" />
        <span>Delete voice</span>
      </button>
    </div>
  )
}
