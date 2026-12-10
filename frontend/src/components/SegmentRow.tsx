// One sentence (legacy) or part (script-paced) of a narration: the five-column ruled row from DESIGN.md
// "SegmentRow" (№ | in/out
// timecodes | text | status (+ take n) | actions). Inline edit (Save sends PATCH for this row only, Esc
// cancels), regenerate, the ⋯ menu (insert below, delete with confirmation), play, and the failed state
// with Retry. Every action is a real button whose aria-label names the row ("Edit part 5" or "Edit sentence 5").

import { useEffect, useId, useRef, useState, type CSSProperties, type KeyboardEvent } from 'react'
import { deleteSegment, editSegment, insertSegment, isApiError, regenerateSegment } from '../api/client'
import type { GenerationStatus, Segment } from '../api/types'
import { ConfirmDialog } from './ConfirmDialog'
import { Icon } from './Icon'
import { segmentChipStatus, StatusChip } from './StatusChip'

/** `0:05.620` — minutes, seconds and milliseconds. */
export function formatTimecode(seconds: number): string {
  const ms = Math.max(0, Math.round(seconds * 1000))
  const m = Math.floor(ms / 60000)
  const s = Math.floor((ms % 60000) / 1000)
  const rest = ms % 1000
  return `${m}:${String(s).padStart(2, '0')}.${String(rest).padStart(3, '0')}`
}

function errorMessage(err: unknown): string {
  if (isApiError(err)) return err.message
  return 'Something went wrong. Try again.'
}

function pad(n: number): string {
  return String(n).padStart(2, '0')
}

export type RowUnit = 'sentence' | 'part'

const cap = (unit: RowUnit) => (unit === 'part' ? 'Part' : 'Sentence')

export interface SegmentRowProps {
  generationId: string
  segment: Segment
  /** The generation's status: while it is `cancelled`, unstarted rows read "Cancelled" (T-35). */
  generationStatus?: GenerationStatus | null
  /** 1-based position shown in the № column and in every aria-label. */
  number: number
  /** Rows in the list, for "Part n of N" (omitted: the sr "of N" is left out). */
  total?: number
  /** What a row is called in labels: "part" for script-paced narrations, "sentence" for legacy ones. */
  unit?: RowUnit
  /** Screen-reader text after the row's text for the pause after it, e.g. ", then a 0.9 s paragraph pause". */
  pauseText?: string | null
  /** Start of this sentence in the narration, in seconds (null when not known yet). */
  startS?: number | null
  playing?: boolean
  /** Playhead position inside this sentence, 0–1 (draws the highlighter). */
  progress?: number
  onPlay?: (segment: Segment) => void
  onPause?: () => void
  /** The server's new copy of this segment after an edit or a regenerate. */
  onUpdated?: (segment: Segment) => void
  onDeleted?: (segmentId: string) => void
  /** Open an empty edit row below this one. */
  onInsertBelow?: (segmentId: string) => void
}

export function SegmentRow({
  generationId,
  segment,
  generationStatus = null,
  number,
  total,
  unit = 'sentence',
  pauseText = null,
  startS = null,
  playing = false,
  progress = 0,
  onPlay,
  onPause,
  onUpdated,
  onDeleted,
  onInsertBelow,
}: SegmentRowProps) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(segment.text)
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [menuOpen, setMenuOpen] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const editBtnRef = useRef<HTMLButtonElement>(null)
  const moreBtnRef = useRef<HTMLButtonElement>(null)
  const restoreFocusToEdit = useRef(false)

  const busyStatus = segment.status === 'queued' || segment.status === 'generating'
  const failed = segment.status === 'failed'
  const done = segment.status === 'done'

  useEffect(() => {
    if (!editing && restoreFocusToEdit.current) {
      restoreFocusToEdit.current = false
      editBtnRef.current?.focus()
    }
  }, [editing])

  const startEdit = () => {
    setDraft(segment.text)
    setActionError(null)
    setEditing(true)
  }

  const cancelEdit = () => {
    setDraft(segment.text)
    restoreFocusToEdit.current = true
    setEditing(false)
  }

  const save = async () => {
    const text = draft.trim()
    if (!text) return
    if (text === segment.text) {
      cancelEdit()
      return
    }
    setBusy(true)
    setActionError(null)
    try {
      const updated = await editSegment(generationId, segment.id, text)
      restoreFocusToEdit.current = true
      setEditing(false)
      onUpdated?.(updated)
    } catch (err) {
      setActionError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const regenerate = async () => {
    setBusy(true)
    setActionError(null)
    try {
      onUpdated?.(await regenerateSegment(generationId, segment.id))
    } catch (err) {
      setActionError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    setBusy(true)
    setActionError(null)
    try {
      await deleteSegment(generationId, segment.id)
      setConfirmOpen(false)
      onDeleted?.(segment.id)
    } catch (err) {
      setConfirmOpen(false)
      setActionError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  const onTextareaKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      cancelEdit()
    } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault()
      void save()
    }
  }

  const classes = ['seg', `seg-${segment.status}`]
  if (editing) classes.push('seg-editing')
  if (menuOpen) classes.push('seg-menu')
  if (playing) classes.push('seg-playing')
  const style = playing ? ({ '--p': `${Math.round(progress * 100)}%` } as CSSProperties) : undefined

  const endS = startS != null && done && segment.duration_s != null ? startS + segment.duration_s : null
  const error = actionError ?? (failed ? segment.error ?? `This ${unit} could not be generated.` : null)
  const Unit = cap(unit)

  return (
    <li className={classes.join(' ')} aria-current={playing ? 'true' : undefined} style={style} data-segment-id={segment.id}>
      {playing && <span className="streamer" aria-hidden="true" />}
      <span className="seg-n">
        <span className="sr">{Unit} </span>
        {pad(number)}
        {total != null && <span className="sr"> of {total}</span>}
      </span>
      <span className="seg-time">
        {endS != null && startS != null ? (
          <>
            <span className="tc">{formatTimecode(startS)}</span>
            <span className="tc tc-out">{formatTimecode(endS)}</span>
          </>
        ) : (
          <span className="tc tc-none">–:––.–––</span>
        )}
      </span>
      <div className="seg-body">
        {editing ? (
          <SegmentEditor
            label={`Edit ${unit} ${number}`}
            value={draft}
            onChange={setDraft}
            onKeyDown={onTextareaKey}
            onSave={() => void save()}
            onCancel={cancelEdit}
            busy={busy}
            error={actionError}
            hint={`only this ${unit} is regenerated`}
          />
        ) : (
          <>
            {playing && (
              <span className="now">
                <Icon name="play" className="ic ic-s" />
                Now playing
                {total != null && (
                  <span className="now-of">
                    · {Unit} {number} of {total}
                  </span>
                )}
              </span>
            )}
            <p className="seg-text">
              {segment.text}
              {pauseText && <span className="sr">{pauseText}</span>}
            </p>
            {error && (
              <p className="seg-err" role="alert">
                <Icon name="alert" className="ic ic-s" />
                {error}
              </p>
            )}
          </>
        )}
      </div>
      <span className="seg-status">
        <StatusChip status={segmentChipStatus(segment.status, generationStatus)} durationS={segment.duration_s} />
        {segment.take > 1 && <span className="take">take {segment.take}</span>}
      </span>
      <div className="seg-actions">
        {!editing && (
          <>
            {failed && (
              <button type="button" className="btn btn-secondary btn-s" onClick={() => void regenerate()} disabled={busy}
                aria-label={`Retry ${unit} ${number}`}>
                <Icon name="regen" />
                <span>Retry</span>
              </button>
            )}
            {playing ? (
              <IconButton icon="pause" label={`Pause ${unit} ${number}`} onClick={() => onPause?.()} />
            ) : (
              <IconButton icon="play" label={`Play ${unit} ${number}`} onClick={() => onPlay?.(segment)} disabled={!done} />
            )}
            <IconButton ref={editBtnRef} icon="edit" label={`Edit ${unit} ${number}`} onClick={startEdit} disabled={busy} />
            {!failed && (
              <IconButton icon="regen" label={`Regenerate ${unit} ${number}`} onClick={() => void regenerate()}
                disabled={busy || busyStatus} />
            )}
            <RowMenu
              number={number}
              unit={unit}
              open={menuOpen}
              onOpenChange={setMenuOpen}
              triggerRef={moreBtnRef}
              disabled={busy}
              onInsert={() => onInsertBelow?.(segment.id)}
              onDelete={() => setConfirmOpen(true)}
            />
          </>
        )}
      </div>
      <ConfirmDialog
        open={confirmOpen}
        title={`Delete ${unit} ${number}?`}
        confirmLabel={`Delete ${unit}`}
        onConfirm={() => void remove()}
        onCancel={() => setConfirmOpen(false)}
        busy={busy}
      >
        Its audio is removed from the narration. This cannot be undone.
      </ConfirmDialog>
    </li>
  )
}

interface IconButtonProps {
  icon: 'play' | 'pause' | 'edit' | 'regen' | 'more'
  label: string
  onClick: () => void
  disabled?: boolean
  ref?: React.Ref<HTMLButtonElement>
}

function IconButton({ icon, label, onClick, disabled, ref }: IconButtonProps) {
  return (
    <button ref={ref} type="button" className="ibtn" aria-label={label} title={label} onClick={onClick} disabled={disabled}>
      <Icon name={icon} />
    </button>
  )
}

interface RowMenuProps {
  number: number
  unit: RowUnit
  open: boolean
  onOpenChange: (open: boolean) => void
  triggerRef: React.RefObject<HTMLButtonElement | null>
  disabled?: boolean
  onInsert: () => void
  onDelete: () => void
}

/** The ⋯ menu: arrow keys move between items, Esc closes and returns focus to the trigger. */
function RowMenu({ number, unit, open, onOpenChange, triggerRef, disabled, onInsert, onDelete }: RowMenuProps) {
  const menuRef = useRef<HTMLDivElement>(null)
  const label = `More actions for ${unit} ${number}`

  useEffect(() => {
    if (!open) return
    menuRef.current?.querySelector<HTMLElement>('[role="menuitem"]')?.focus()
    const onDocDown = (e: MouseEvent) => {
      const target = e.target as Node
      if (!menuRef.current?.contains(target) && !triggerRef.current?.contains(target)) onOpenChange(false)
    }
    document.addEventListener('mousedown', onDocDown)
    return () => document.removeEventListener('mousedown', onDocDown)
  }, [open, onOpenChange, triggerRef])

  const close = (refocus: boolean) => {
    onOpenChange(false)
    if (refocus) triggerRef.current?.focus()
  }

  const onMenuKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const items = Array.from(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]') ?? [])
    const i = items.indexOf(document.activeElement as HTMLElement)
    if (e.key === 'Escape') {
      e.preventDefault()
      e.stopPropagation()
      close(true)
    } else if (e.key === 'ArrowDown') {
      e.preventDefault()
      items[(i + 1) % items.length]?.focus()
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      items[(i - 1 + items.length) % items.length]?.focus()
    } else if (e.key === 'Home') {
      e.preventDefault()
      items[0]?.focus()
    } else if (e.key === 'End') {
      e.preventDefault()
      items[items.length - 1]?.focus()
    } else if (e.key === 'Tab') {
      close(false)
    }
  }

  const pick = (action: () => void) => {
    close(true)
    action()
  }

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="ibtn"
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled}
        onClick={() => onOpenChange(!open)}
      >
        <Icon name="more" />
      </button>
      {open && (
        <div ref={menuRef} className="popover row-menu" role="menu" aria-label={`${cap(unit)} ${number}`} onKeyDown={onMenuKey}>
          <button type="button" role="menuitem" className="menu-item" tabIndex={-1} onClick={() => pick(onInsert)}>
            <Icon name="plus" />
            <span>Insert {unit} below</span>
          </button>
          <button type="button" role="menuitem" className="menu-item menu-danger" tabIndex={-1} onClick={() => pick(onDelete)}>
            <Icon name="trash" />
            <span>Delete {unit}</span>
          </button>
        </div>
      )}
    </>
  )
}

interface SegmentEditorProps {
  label: string
  value: string
  onChange: (value: string) => void
  onKeyDown: (e: KeyboardEvent<HTMLTextAreaElement>) => void
  onSave: () => void
  onCancel: () => void
  busy: boolean
  error?: string | null
  saveLabel?: string
  hint?: string
}

function SegmentEditor({ label, value, onChange, onKeyDown, onSave, onCancel, busy, error, saveLabel = 'Save and regenerate', hint = 'only this sentence is regenerated' }: SegmentEditorProps) {
  const id = useId()
  return (
    <div className="seg-edit">
      <label className="sr" htmlFor={id}>{label}</label>
      <textarea
        id={id}
        className="seg-textarea"
        rows={2}
        value={value}
        autoFocus
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
        disabled={busy}
      />
      {error && (
        <p className="seg-err" role="alert">
          <Icon name="alert" className="ic ic-s" />
          {error}
        </p>
      )}
      <div className="seg-edit-bar">
        <button type="button" className="btn btn-primary btn-s" onClick={onSave} disabled={busy || !value.trim()}>
          <span>{saveLabel}</span>
        </button>
        <button type="button" className="btn btn-ghost btn-s" onClick={onCancel} disabled={busy}>
          <span>Cancel</span>
        </button>
        <span className="kbd-hint"><kbd>Esc</kbd> cancels · {hint}</span>
      </div>
    </div>
  )
}

export interface NewSegmentRowProps {
  generationId: string
  /** The segment the new sentence goes after (null = at the start). */
  afterId: string | null
  /** 1-based position the new sentence will take. */
  number: number
  unit?: RowUnit
  onInserted: (segment: Segment, afterId: string | null) => void
  onCancel: () => void
}

/** The empty edit row "Insert sentence below" opens. Save sends POST …/segments with `after_id`. */
export function NewSegmentRow({ generationId, afterId, number, unit = 'sentence', onInserted, onCancel }: NewSegmentRowProps) {
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const save = async () => {
    const text = draft.trim()
    if (!text) return
    setBusy(true)
    setError(null)
    try {
      const created = await insertSegment(generationId, text, afterId)
      onInserted(created, afterId)
    } catch (err) {
      setError(errorMessage(err))
      setBusy(false)
    }
  }

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault()
      onCancel()
    } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault()
      void save()
    }
  }

  return (
    <li className="seg seg-queued seg-editing">
      <span className="seg-n">{pad(number)}</span>
      <span className="seg-time">
        <span className="tc tc-none">–:––.–––</span>
      </span>
      <div className="seg-body">
        <SegmentEditor
          label={`New ${unit} ${number}`}
          value={draft}
          onChange={setDraft}
          onKeyDown={onKeyDown}
          onSave={() => void save()}
          onCancel={onCancel}
          busy={busy}
          error={error}
          saveLabel="Save and generate"
          hint={`the new ${unit} is generated on its own`}
        />
      </div>
      <span className="seg-status" />
      <div className="seg-actions" />
    </li>
  )
}
