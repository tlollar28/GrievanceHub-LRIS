import { useEffect, useRef, useState, type DragEvent, type ClipboardEvent } from 'react'
import type { AssistantCitation } from '../../api/types/assistant'
import type { InteractionCitation } from '../../api/types/interactions'
import { ActionMenu } from '../ui/ActionMenu'
import { IconButton } from '../ui/IconButton'
import { Tooltip } from '../ui/Tooltip'
import { useToast } from '../ui/useToast'
import { SourceDetails } from '../conversation/SourceDetails'
import { useGlobalAssistantSession } from './useGlobalAssistantSession'
import {
  SUPPORTED_FILE_ACCEPT,
  SUPPORTED_IMAGE_ACCEPT,
} from '../../features/attachments/supportedTypes'
import styles from './GlobalAssistantHost.module.css'

function citationLabel(citation: AssistantCitation): string {
  return [
    citation.document_type,
    citation.article_or_section,
    citation.document_name,
  ]
    .map((part) => part.trim())
    .filter(Boolean)
    .join(' · ')
}

type Props = {
  variant: 'floating' | 'dashboard'
  titleId: string
  inputId: string
  fileInputTestId: string
  onClose?: () => void
}

export function AssistantConversationSurface({
  variant,
  titleId,
  inputId,
  fileInputTestId,
  onClose,
}: Props) {
  const session = useGlobalAssistantSession()
  const toast = useToast()
  const fileInputRef = useRef<HTMLInputElement>(null)
  const photoInputRef = useRef<HTMLInputElement>(null)
  const composerRef = useRef<HTMLTextAreaElement>(null)
  const threadRef = useRef<HTMLDivElement>(null)
  const [dragging, setDragging] = useState(false)
  const [stickToLatest, setStickToLatest] = useState(true)
  const [selectedCitation, setSelectedCitation] = useState<{
    citation: InteractionCitation
    anchor: HTMLButtonElement | null
  } | null>(null)

  useEffect(() => {
    if (session.composerFocusNonce === 0) return
    composerRef.current?.focus()
  }, [session.composerFocusNonce])

  useEffect(() => {
    if (!stickToLatest) return
    const node = threadRef.current
    if (node && typeof node.scrollTo === 'function') {
      node.scrollTo({ top: node.scrollHeight })
    } else if (node) {
      node.scrollTop = node.scrollHeight
    }
  }, [session.messages, session.loading, stickToLatest])

  function onThreadScroll() {
    const node = threadRef.current
    if (!node) return
    const nearBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 48
    setStickToLatest(nearBottom)
  }

  async function copyText(value: string) {
    await navigator.clipboard.writeText(value)
    toast.notify('Copied', { tone: 'success', durationMs: 1600 })
  }

  function handleDrop(event: DragEvent<HTMLFormElement>) {
    event.preventDefault()
    setDragging(false)
    const files = Array.from(event.dataTransfer.files)
    if (files.length) void session.addFiles(files)
  }

  function handlePaste(event: ClipboardEvent<HTMLTextAreaElement>) {
    const items = Array.from(event.clipboardData.items)
    const image = items.find((item) => item.type.startsWith('image/'))
    if (!image) return
    const file = image.getAsFile()
    if (!file) return
    event.preventDefault()
    void session.addFiles([file], { photosOnly: true })
  }

  return (
    <section
      className={
        variant === 'dashboard'
          ? `${styles.surface} ${styles.dashboardSurface}`
          : styles.surface
      }
      aria-labelledby={titleId}
    >
      <header className={styles.header}>
        <div>
          <h2 id={titleId}>Ask the AI</h2>
        </div>
        {onClose ? (
          <IconButton label="Close" icon="close" onClick={onClose} />
        ) : null}
      </header>

      <div
        ref={threadRef}
        className={styles.messages}
        aria-label="Assistant conversation"
        aria-live="polite"
        onScroll={onThreadScroll}
      >
        {session.recovering && session.messages.length === 0 ? (
          <p className={styles.loading} role="status">
            Restoring conversation…
          </p>
        ) : session.messages.length === 0 ? (
          <p className={styles.empty}>
            What would you like to work on?
          </p>
        ) : (
          session.messages.map((message) => (
            <article
              key={message.id}
              className={`${styles.message} ${
                message.role === 'user'
                  ? styles.userMessage
                  : styles.assistantMessage
              }`}
              aria-label={
                message.role === 'user'
                  ? message.failed
                    ? 'Failed steward message'
                    : 'Steward message'
                  : 'Assistant message'
              }
            >
              <div className={styles.messageHeader}>
                <strong>
                  {message.role === 'user' ? 'Steward' : 'Assistant'}
                  {message.failed ? ' · failed' : ''}
                </strong>
                {message.role === 'assistant' || message.failed ? (
                  <span className={styles.messageActions}>
                    <IconButton
                      label="Copy"
                      icon="copy"
                      onClick={() => void copyText(message.content)}
                    />
                    {message.failed ? (
                      <IconButton
                        label="Retry"
                        icon="arrowDown"
                        tooltip="Retry"
                        onClick={session.retryFailedMessage}
                      />
                    ) : null}
                  </span>
                ) : null}
              </div>
              <p>{message.content}</p>
              {message.response ? (
                <>
                  <p className={styles.answerContext}>
                    {message.response.case_context_used
                      ? 'Current case used'
                      : 'General answer — current case not used'}
                  </p>
                  {message.response.citations.length > 0 ? (
                    <ul className={styles.citations} aria-label="Citations">
                      {message.response.citations.map((citation, index) => {
                        const key = `${message.id}-citation-${index}`
                        return (
                          <li key={key}>
                            <button
                              type="button"
                              className={styles.citationToggle}
                              aria-expanded={
                                selectedCitation?.citation.quote === citation.quote &&
                                selectedCitation.citation.document_name ===
                                  citation.document_name
                              }
                              onClick={(event) =>
                                setSelectedCitation({
                                  citation: citation as InteractionCitation,
                                  anchor: event.currentTarget,
                                })
                              }
                            >
                              {citationLabel(citation) || `Citation ${index + 1}`}
                            </button>
                          </li>
                        )
                      })}
                    </ul>
                  ) : null}
                  {message.response.disclosures.length > 0 ? (
                    <ul className={styles.disclosures}>
                      {message.response.disclosures.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  ) : null}
                </>
              ) : null}
            </article>
          ))
        )}
        {session.loading ? (
          <p className={styles.loading} role="status">
            Assistant is responding…
          </p>
        ) : null}
      </div>
      {!stickToLatest && session.messages.length > 0 ? (
        <div className={styles.jumpWrap}>
          <button
            type="button"
            className={styles.jumpButton}
            onClick={() => {
              setStickToLatest(true)
              const node = threadRef.current
              if (node && typeof node.scrollTo === 'function') {
                node.scrollTo({ top: node.scrollHeight })
              } else if (node) {
                node.scrollTop = node.scrollHeight
              }
            }}
          >
            Jump to latest
          </button>
        </div>
      ) : null}

      {session.error ? (
        <p className={styles.error} role="alert">
          {session.error}
        </p>
      ) : null}
      {session.conversionError ? (
        <p className={styles.error} role="alert">
          {session.conversionError}
        </p>
      ) : null}

      <form
        className={`${styles.composer} ${dragging ? styles.dropTarget : ''}`}
        onSubmit={session.sendMessage}
        onDragEnter={(event) => {
          event.preventDefault()
          setDragging(true)
        }}
        onDragOver={(event) => event.preventDefault()}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        <label htmlFor={inputId}>Message</label>
        <textarea
          id={inputId}
          ref={composerRef}
          value={session.draft}
          rows={variant === 'dashboard' ? 4 : 3}
          maxLength={4_000}
          disabled={session.loading}
          onChange={(event) => session.setDraft(event.target.value)}
          onPaste={handlePaste}
        />

        {session.attachments.length > 0 ? (
          <ul className={styles.attachments} aria-label="Attachments">
            {session.attachments.map((attachment) => (
              <li key={attachment.id}>
                {attachment.kind === 'image' && attachment.previewUrl ? (
                  <img
                    src={attachment.previewUrl}
                    alt=""
                    className={styles.thumb}
                  />
                ) : null}
                <span>
                  {attachment.name}
                  {attachment.file_size
                    ? ` · ${Math.max(1, Math.round(attachment.file_size / 1024))} KB`
                    : ''}
                  {attachment.status && attachment.status !== 'ready'
                    ? ` · ${attachment.status}`
                    : ''}
                </span>
                <button
                  type="button"
                  disabled={session.loading}
                  aria-label={`Remove ${attachment.name}`}
                  onClick={() => session.removeAttachment(attachment.id)}
                >
                  Remove
                </button>
                {attachment.status === 'failed' ? (
                  <button
                    type="button"
                    disabled={session.loading}
                    onClick={() => session.retryAttachment(String(attachment.id))}
                  >
                    Retry
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}

        {session.attachmentError ? (
          <p className={styles.error} role="alert">
            {session.attachmentError}
          </p>
        ) : null}

        <div className={styles.actions}>
          <input
            ref={fileInputRef}
            className={styles.fileInput}
            type="file"
            accept={SUPPORTED_FILE_ACCEPT}
            aria-hidden="true"
            tabIndex={-1}
            data-testid={fileInputTestId}
            onChange={(event) => void session.addAttachment(event)}
          />
          <input
            ref={photoInputRef}
            className={styles.fileInput}
            type="file"
            accept={SUPPORTED_IMAGE_ACCEPT}
            aria-hidden="true"
            tabIndex={-1}
            data-photos="true"
            data-testid={`${fileInputTestId}-photos`}
            onChange={(event) => void session.addAttachment(event)}
          />
          <ActionMenu
            label="More actions"
            tooltip="More actions"
            icon="plus"
            testId={`${fileInputTestId}-more`}
            items={[
              {
                id: 'attach',
                label: 'Attach File',
                icon: 'paperclip',
                onSelect: () => fileInputRef.current?.click(),
              },
              {
                id: 'photos',
                label: 'Photos',
                icon: 'image',
                onSelect: () => photoInputRef.current?.click(),
              },
              {
                id: 'start-new',
                label: 'Start New Conversation',
                icon: 'newChat',
                onSelect: session.requestStartNewConversation,
              },
              {
                id: 'discard',
                label: 'Discard Conversation',
                icon: 'trash',
                destructive: true,
                onSelect: session.requestDiscardConversation,
              },
            ]}
          />
          <Tooltip
            label={
              session.hasUsefulContext
                ? 'Create a durable case from this chat'
                : 'Start a conversation first'
            }
          >
            <button
              type="button"
              className={styles.convertButton}
              disabled={
                session.loading ||
                session.creatingCase ||
                !session.hasUsefulContext
              }
              aria-busy={session.creatingCase}
              onClick={() => {
                void session.createCaseFromContext()
              }}
            >
              {session.creatingCase
                ? 'Creating case...'
                : 'Create Case from Context'}
            </button>
          </Tooltip>
          <button
            type="submit"
            disabled={session.loading || !session.draft.trim()}
          >
            {session.loading ? 'Sending…' : 'Send'}
          </button>
        </div>
      </form>
      <SourceDetails
        citation={selectedCitation?.citation ?? null}
        anchor={selectedCitation?.anchor ?? null}
        onClose={() => setSelectedCitation(null)}
      />
    </section>
  )
}
