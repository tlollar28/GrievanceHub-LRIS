import { useId, useRef, type KeyboardEvent } from 'react'
import { AttachmentPicker } from './AttachmentPicker'
import { ActionMenu } from '../ui/ActionMenu'
import { SUPPORTED_FILE_ACCEPT, SUPPORTED_IMAGE_ACCEPT } from '../../features/attachments/supportedTypes'
import styles from './ConversationPanel.module.css'

type Props = {
  caseUuid: string
  value: string
  selectedAssetUuids: string[]
  disabled?: boolean
  pending?: boolean
  readOnlyReason?: string | null
  onChange: (value: string) => void
  onSelectedAssetsChange: (assetUuids: string[]) => void
  onSubmit: () => void
  onFiles?: (files: File[], options?: { photosOnly?: boolean }) => void
}

export function ConversationComposer({
  caseUuid,
  value,
  selectedAssetUuids,
  disabled = false,
  pending = false,
  readOnlyReason,
  onChange,
  onSelectedAssetsChange,
  onSubmit,
  onFiles,
}: Props) {
  const labelId = useId()
  const fileInputRef = useRef<HTMLInputElement>(null)
  const photoInputRef = useRef<HTMLInputElement>(null)
  const busy = pending || disabled
  const canSend = value.trim().length > 0

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      if (!busy && canSend) {
        onSubmit()
      }
    }
  }

  return (
    <form
      className={styles.composer}
      aria-busy={pending || undefined}
      onSubmit={(event) => {
        event.preventDefault()
        if (!busy && canSend) {
          onSubmit()
        }
      }}
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => {
        event.preventDefault()
        const files = Array.from(event.dataTransfer.files)
        if (files.length) onFiles?.(files)
      }}
    >
      <label id={labelId} className={styles.visuallyHidden} htmlFor="conversation-composer">
        Ask about this case
      </label>
      {readOnlyReason ? <p className={styles.composerHelp}>{readOnlyReason}</p> : null}
      <div className={styles.composerBox}>
        <textarea
          id="conversation-composer"
          className={styles.composerInput}
          name="conversation-message"
          value={value}
          placeholder="Ask about this case…"
          disabled={busy || Boolean(readOnlyReason)}
          aria-labelledby={labelId}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={handleKeyDown}
          onPaste={(event) => {
            const image = Array.from(event.clipboardData.items).find((item) =>
              item.type.startsWith('image/'),
            )
            const file = image?.getAsFile()
            if (file) {
              event.preventDefault()
              onFiles?.([file], { photosOnly: true })
            }
          }}
        />
        <AttachmentPicker
          caseUuid={caseUuid}
          selectedAssetUuids={selectedAssetUuids}
          disabled={busy || Boolean(readOnlyReason)}
          onChange={onSelectedAssetsChange}
        />
        <div className={styles.composerActions}>
          <div className={styles.composerAttachments}>
            <input
              ref={fileInputRef}
              className={styles.visuallyHidden}
              type="file"
              accept={SUPPORTED_FILE_ACCEPT}
              data-testid="case-attach-file"
              aria-label="Attach case evidence file"
              tabIndex={-1}
              onChange={(event) => {
                const file = event.target.files?.[0]
                event.target.value = ''
                if (file) onFiles?.([file])
              }}
            />
            <input
              ref={photoInputRef}
              className={styles.visuallyHidden}
              type="file"
              accept={SUPPORTED_IMAGE_ACCEPT}
              data-testid="case-attach-photos"
              aria-label="Attach case photos"
              tabIndex={-1}
              onChange={(event) => {
                const file = event.target.files?.[0]
                event.target.value = ''
                if (file) onFiles?.([file], { photosOnly: true })
              }}
            />
            <ActionMenu
              label="More actions"
              tooltip="More actions"
              icon="plus"
              items={[
                {
                  id: 'file',
                  label: 'Attach File / Evidence',
                  icon: 'paperclip',
                  onSelect: () => fileInputRef.current?.click(),
                },
                {
                  id: 'photos',
                  label: 'Photos',
                  icon: 'image',
                  onSelect: () => photoInputRef.current?.click(),
                },
              ]}
            />
          </div>
          <button
            type="submit"
            className={styles.sendButton}
            disabled={busy || !canSend || Boolean(readOnlyReason)}
            aria-label="Send message"
          >
            {pending ? 'Sending…' : 'Send'}
          </button>
        </div>
      </div>
    </form>
  )
}
