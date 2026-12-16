import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ApiError } from '../../api/client'
import { useDeleteCaseMutation } from '../../features/cases/useDeleteCaseMutation'
import { useModalDialogFocus } from '../useModalDialogFocus'
import styles from './DeleteCaseDialog.module.css'

type Props = {
  caseUuid: string
  open: boolean
  onClose: () => void
}

export function DeleteCaseDialog({ caseUuid, open, onClose }: Props) {
  const navigate = useNavigate()
  const deletion = useDeleteCaseMutation()
  const [error, setError] = useState<string | null>(null)
  const dialogRef = useModalDialogFocus({
    open,
    onClose,
    escapeDisabled: deletion.isPending,
  })

  useEffect(() => {
    if (open) setError(null)
  }, [open])

  if (!open) return null

  async function confirmDeletion() {
    if (deletion.isPending) return
    setError(null)
    try {
      await deletion.mutateAsync(caseUuid)
      void navigate('/cases', {
        replace: true,
        state: { announcement: 'Case deleted successfully.' },
      })
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : 'The case could not be deleted. Nothing else was changed.',
      )
    }
  }

  return (
    <div
      className={styles.backdrop}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !deletion.isPending) {
          onClose()
        }
      }}
    >
      <div
        ref={dialogRef}
        className={styles.dialog}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="delete-case-title"
        aria-describedby="delete-case-description"
        aria-busy={deletion.isPending || undefined}
        tabIndex={-1}
      >
        <h2 id="delete-case-title">Delete this case?</h2>
        <p id="delete-case-description">
          This will permanently delete this case and its case-owned
          data/resources.
        </p>
        {error ? (
          <p className={styles.error} role="alert">
            {error}
          </p>
        ) : null}
        <div className={styles.actions}>
          <button
            type="button"
            disabled={deletion.isPending}
            onClick={onClose}
          >
            Cancel
          </button>
          <button
            type="button"
            className={styles.danger}
            disabled={deletion.isPending}
            aria-busy={deletion.isPending}
            onClick={() => {
              void confirmDeletion()
            }}
          >
            {deletion.isPending ? 'Deleting case...' : 'Delete Case'}
          </button>
        </div>
      </div>
    </div>
  )
}
