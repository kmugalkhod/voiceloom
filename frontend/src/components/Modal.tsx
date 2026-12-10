// The modal layer every dialog uses: rendered into <body>, a scrim, a focus trap, Esc to close, initial
// focus on `initialFocus` (or the first focusable element), and focus restored to the opener on close.

import { useEffect, useRef, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { createPortal } from 'react-dom'

const FOCUSABLE =
  'button:not([disabled]), [href], input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

export interface ModalProps {
  /** role, aria-* and className of the dialog box. */
  role: 'dialog' | 'alertdialog'
  className: string
  labelledBy: string
  describedBy?: string
  onClose: () => void
  /** While true, Esc and the scrim do nothing (an action is running). */
  locked?: boolean
  initialFocus?: RefObject<HTMLElement | null>
  children: ReactNode
}

export function Modal(props: ModalProps) {
  return createPortal(<ModalBody {...props} />, document.body)
}

function ModalBody({ role, className, labelledBy, describedBy, onClose, locked = false, initialFocus, children }: ModalProps) {
  const boxRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const previous = document.activeElement instanceof HTMLElement ? document.activeElement : null
    const target = initialFocus?.current ?? boxRef.current?.querySelector<HTMLElement>(FOCUSABLE)
    target?.focus()
    return () => previous?.focus()
    // Focus once on open; later changes to the ref must not steal focus.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Escape') {
      e.stopPropagation()
      if (!locked) onClose()
      return
    }
    const box = boxRef.current
    if (e.key !== 'Tab' || !box) return
    const items = Array.from(box.querySelectorAll<HTMLElement>(FOCUSABLE))
    if (items.length === 0) return
    const first = items[0]
    const last = items[items.length - 1]
    const active = document.activeElement
    if (e.shiftKey && (active === first || !box.contains(active))) {
      e.preventDefault()
      last.focus()
    } else if (!e.shiftKey && (active === last || !box.contains(active))) {
      e.preventDefault()
      first.focus()
    }
  }

  return (
    <div className="dialog-layer" onKeyDown={onKeyDown}>
      <div className="scrim" onClick={locked ? undefined : onClose} />
      <div
        ref={boxRef}
        className={className}
        role={role}
        aria-modal="true"
        aria-labelledby={labelledBy}
        aria-describedby={describedBy}
      >
        {children}
      </div>
    </div>
  )
}
