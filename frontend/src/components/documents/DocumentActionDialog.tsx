import { useModalDialogFocus } from '../useModalDialogFocus'
import styles from './DocumentPreviewWindow.module.css'

type Props = {
  open: boolean
  title: string
  description: string
  confirmLabel: string
  busyLabel: string
  destructive?: boolean
  busy: boolean
  onDismiss: () => void
  onConfirm: () => void
}

export function DocumentActionDialog({
  open,
  title,
  description,
  confirmLabel,
  busyLabel,
  destructive = false,
  busy,
  onDismiss,
  onConfirm,
}: Props) {
  const dialogRef = useModalDialogFocus({
    open,
    onClose: onDismiss,
    escapeDisabled: busy,
  })

  if (!open) return null

  return (
    <div className={styles.dialogOverlay}>
      <div
        ref={dialogRef}
        className={styles.dialog}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="document-action-title"
        aria-describedby="document-action-description"
        aria-busy={busy || undefined}
        tabIndex={-1}
      >
        <h2 id="document-action-title">{title}</h2>
        <p id="document-action-description">{description}</p>
        <div className={styles.dialogActions}>
          <button type="button" disabled={busy} onClick={onDismiss}>
            Keep Reviewing
          </button>
          <button
            type="button"
            className={destructive ? styles.destructiveButton : styles.primaryButton}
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
