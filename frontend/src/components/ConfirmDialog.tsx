// A confirmation alertdialog: the question as its title, one consequence sentence, Cancel (initial focus)
// and a danger action named for what it does (DESIGN.md "ConfirmDialog"). Focus is trapped inside, Esc
// cancels, and focus returns to whatever was focused before it opened.

import { useId, useRef, type ReactNode } from 'react'
import { Modal } from './Modal'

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

export function ConfirmDialog(props: ConfirmDialogProps) {
  if (!props.open) return null
  return <DialogBody {...props} />
}

function DialogBody({ title, children, confirmLabel, cancelLabel = 'Cancel', onConfirm, onCancel, busy = false }: ConfirmDialogProps) {
  const titleId = useId()
  const descId = useId()
  const cancelRef = useRef<HTMLButtonElement>(null)

  return (
    <Modal
      role="alertdialog"
      className="dialog dialog-s"
      labelledBy={titleId}
      describedBy={children ? descId : undefined}
      onClose={onCancel}
      locked={busy}
      initialFocus={cancelRef}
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
    </Modal>
  )
}
