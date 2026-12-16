import { useId } from 'react'
import { useModalDialogFocus } from './useModalDialogFocus'
import styles from './ConfirmActionDialog.module.css'

type Props = {
  open: boolean
  title: string
  description: string
  dismissLabel: string
  confirmLabel: string
  busyLabel: string
  destructive?: boolean
  busy?: boolean
  onDismiss: () => void
  onConfirm: () => void
}

export function ConfirmActionDialog({
  open,
  title,
  description,
  dismissLabel,
  confirmLabel,
  busyLabel,
  destructive = false,
  busy = false,
  onDismiss,
  onConfirm,
}: Props) {
  const titleId = useId()
  const descriptionId = useId()
  const dialogRef = useModalDialogFocus({
    open,
    onClose: onDismiss,
    escapeDisabled: busy,
  })

  if (!open) return null

  return (
    <div
      className={styles.backdrop}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy && !destructive) {
          onDismiss()
        }
      }}
      onKeyDown={(event) => {
        event.stopPropagation()
      }}
    >
      <div
        ref={dialogRef}
        className={styles.dialog}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
        aria-busy={busy || undefined}
        tabIndex={-1}
      >
        <h2 id={titleId}>{title}</h2>
        <p id={descriptionId}>{description}</p>
        <div className={styles.actions}>
          <button type="button" disabled={busy} onClick={onDismiss}>
            {dismissLabel}
          </button>
          <button
            type="button"
            className={destructive ? styles.danger : styles.primary}
            disabled={busy}
            onClick={onConfirm}
          >
            {busy ? busyLabel : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  )
}
