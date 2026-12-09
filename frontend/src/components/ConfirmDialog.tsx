// A confirmation alertdialog: the question as its title, one consequence sentence, Cancel (initial focus)
// and a danger action named for what it does (DESIGN.md "ConfirmDialog"). Focus is trapped inside, Esc
// cancels, and focus returns to whatever was focused before it opened.

import { useEffect, useId, useRef, type KeyboardEvent, type ReactNode } from 'react'
import { createPortal } from 'react-dom'

export interface ConfirmDialogProps {
  open: boolean
  title: string
  children?: ReactNode
  /** The danger button's label, e.g. "Delete voice". */
  confirmLabel: string
  cancelLabel?: string
  onConfirm: () => void
  onCancel: () => void
  /** Disables both buttons while the action runs. */
  busy?: boolean
}

const FOCUSABLE = 'button:not([disabled]), [href], input:not([disabled]), select, textarea, [tabindex]:not([tabindex="-1"])'

export function ConfirmDialog(props: ConfirmDialogProps) {
  if (!props.open) return null
  return createPortal(<DialogBody {...props} />, document.body)
}

function DialogBody({ title, children, confirmLabel, cancelLabel = 'Cancel', onConfirm, onCancel, busy = false }: ConfirmDialogProps) {
  const titleId = useId()
  const descId = useId()
  const dialogRef = useRef<HTMLDivElement>(null)
  const cancelRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    cancelRef.current?.focus()
    return () => previous?.focus()
  }, [])

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.stopPropagation()
      onCancel()
      return
    }
    if (e.key !== 'Tab' || !dialogRef.current) return
    const items = Array.from(dialogRef.current.querySelectorAll<HTMLElement>(FOCUSABLE))
    if (items.length === 0) return
    const first = items[0]
    const last = items[items.length - 1]
    const active = document.activeElement
    if (e.shiftKey && (active === first || !dialogRef.current.contains(active))) {
      e.preventDefault()
      last.focus()
    } else if (!e.shiftKey && (active === last || !dialogRef.current.contains(active))) {
      e.preventDefault()
      first.focus()
    }
  }

  return (
    <div className="dialog-layer" onKeyDown={onKeyDown}>
      <div className="scrim" onClick={busy ? undefined : onCancel} />
      <div
        ref={dialogRef}
        className="dialog dialog-s"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={children ? descId : undefined}
      >
        <div className="dialog-body">
          <h2 id={titleId}>{title}</h2>
          {children && <p id={descId}>{children}</p>}
        </div>
        <div className="dialog-foot">
          <button ref={cancelRef} type="button" className="btn btn-ghost" onClick={onCancel} disabled={busy}>
            <span>{cancelLabel}</span>
          </button>
          <button type="button" className="btn btn-danger" onClick={onConfirm} disabled={busy}>
            <span>{confirmLabel}</span>
          </button>
        </div>
      </div>
    </div>
  )
}
