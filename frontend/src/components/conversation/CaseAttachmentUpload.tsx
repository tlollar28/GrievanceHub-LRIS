import { useId, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import { EXECUTABLE_UPLOAD_CATEGORY } from '../../api/types/assets'
import { validateUploadFile } from '../../features/cases/assetValidation'
import { useUploadAssetMutation } from '../../features/cases/useUploadAssetMutation'
import styles from './ConversationPanel.module.css'

type Props = {
  caseUuid: string
  disabled?: boolean
  onUploaded: (assetUuid: string) => void
}

export function CaseAttachmentUpload({
  caseUuid,
  disabled = false,
  onUploaded,
}: Props) {
  const inputId = useId()
  const inputRef = useRef<HTMLInputElement>(null)
  const mutation = useUploadAssetMutation()
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function upload(file: File | null) {
    const validation = validateUploadFile(file)
    if (validation) {
      setError(validation.message)
      setMessage(null)
      return
    }
    if (!file) return

    setError(null)
    setMessage(`Uploading ${file.name}…`)
    try {
      const result = await mutation.mutateAsync({
        caseUuid,
        fields: {
          file,
          category: EXECUTABLE_UPLOAD_CATEGORY,
          source: 'manual_ui',
        },
      })
      onUploaded(result.asset.asset_uuid)
      setMessage(
        `${result.asset.original_filename?.trim() || 'Case material'} uploaded and attached to this message.`,
      )
    } catch (uploadError) {
      setMessage(null)
      setError(
        uploadError instanceof ApiError
          ? uploadError.message
          : 'Unable to upload the selected file.',
      )
    } finally {
      if (inputRef.current) inputRef.current.value = ''
    }
  }

  return (
    <div className={styles.directUpload}>
      <input
        ref={inputRef}
        id={inputId}
        className={styles.visuallyHidden}
        type="file"
        disabled={disabled || mutation.isPending}
        onChange={(event) => {
          void upload(event.target.files?.[0] ?? null)
        }}
      />
      <button
        type="button"
        className={styles.attachButton}
        disabled={disabled || mutation.isPending}
        aria-controls={inputId}
        aria-label="Add case material"
        title="Add case material"
        onClick={() => inputRef.current?.click()}
      >
        {mutation.isPending ? '…' : '+'}
      </button>
      <span className={styles.attachmentStatus} role={error ? 'alert' : 'status'}>
        {error || message}
      </span>
    </div>
  )
}
