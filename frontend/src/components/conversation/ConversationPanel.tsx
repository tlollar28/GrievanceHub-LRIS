import { useEffect, useId, useMemo, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import type { InteractionCitation } from '../../api/types/interactions'
import { extrasFromMessageMetadata } from '../../features/cases/messageTurn'
import { useCaseMessagesQuery } from '../../features/cases/useCaseMessagesQuery'
import {
  InteractionRejectedError,
  useSubmitInteractionMutation,
} from '../../features/cases/useSubmitInteractionMutation'
import { useUploadAssetMutation } from '../../features/cases/useUploadAssetMutation'
import { EXECUTABLE_UPLOAD_CATEGORY } from '../../api/types/assets'
import { caseDraftScope, clearDraft, readDraft, writeDraft } from '../../drafts/draftPersistence'
import { rememberRecentCase } from '../ui/recentCases'
import { ConfirmActionDialog } from '../ConfirmActionDialog'
import { ConversationComposer } from './ConversationComposer'
import type { DisplayMessage } from './MessageBubble'
import { MessageList } from './MessageList'
import { SourceDetails } from './SourceDetails'
import styles from './ConversationPanel.module.css'

type Props = {
  caseUuid: string
  caseStatus?: string | null
  caseTitle?: string | null
}

type PendingTurn = {
  clientId: string
  content: string
  status: 'pending' | 'failed'
  errorMessage?: string
}

type SelectedCitation = {
  key: string
  citation: InteractionCitation
}

function isTerminalStatus(status: string | null | undefined): boolean {
  return status === 'closed' || status === 'settled' || status === 'archived'
}

export function ConversationPanel({ caseUuid, caseStatus, caseTitle }: Props) {
  const headingId = useId()
  const [offset, setOffset] = useState(0)
  const messagesQuery = useCaseMessagesQuery(caseUuid, { offset })
  const mutation = useSubmitInteractionMutation()
  const upload = useUploadAssetMutation()
  const [draft, setDraft] = useState(() => readDraft(caseDraftScope(caseUuid)))
  const [duplicateFile, setDuplicateFile] = useState<File | null>(null)
  const [selectedAssetUuids, setSelectedAssetUuids] = useState<string[]>([])
  const [pending, setPending] = useState<PendingTurn | null>(null)
  const [selected, setSelected] = useState<SelectedCitation | null>(null)
  const [liveAnnouncement, setLiveAnnouncement] = useState('')
  const [researchElapsed, setResearchElapsed] = useState(false)
  const chipRefs = useRef(new Map<string, HTMLButtonElement | null>())
  const lastChipRef = useRef<HTMLButtonElement | null>(null)
  const abortRef = useRef<AbortController | null>(null)
  const caseUuidRef = useRef(caseUuid)
  const selectedAssetsRef = useRef<string[]>([])

  useEffect(() => {
    caseUuidRef.current = caseUuid
    setOffset(0)
    setDraft(readDraft(caseDraftScope(caseUuid)))
    setSelectedAssetUuids([])
    selectedAssetsRef.current = []
    setPending(null)
    setSelected(null)
    setLiveAnnouncement('')
    setResearchElapsed(false)
    abortRef.current?.abort()
    abortRef.current = null
    chipRefs.current.clear()
    return () => {
      caseUuidRef.current = ''
      abortRef.current?.abort()
    }
  }, [caseUuid])

  useEffect(() => {
    selectedAssetsRef.current = selectedAssetUuids
  }, [selectedAssetUuids])

  useEffect(() => {
    if (!pending || pending.status !== 'pending') {
      setResearchElapsed(false)
      return
    }
    const timer = window.setTimeout(() => setResearchElapsed(true), 2000)
    return () => window.clearTimeout(timer)
  }, [pending])

  const displayMessages: DisplayMessage[] = useMemo(() => {
    const page = messagesQuery.data
    const serverMessages = page?.order === 'newest_first'
      ? [...page.messages].reverse() : page?.messages ?? []
    const rows: DisplayMessage[] = serverMessages.map((message) => {
      const role =
        message.role === 'assistant'
          ? 'assistant'
          : message.role === 'user'
            ? 'user'
            : 'system'
      return {
        key: `msg-${message.id}`,
        id: message.id,
        role,
        content: message.content,
        extras:
          role === 'assistant'
            ? extrasFromMessageMetadata(message.metadata)
            : undefined,
      }
    })

    if (pending) {
      rows.push({
        key: pending.clientId,
        id: pending.clientId,
        role: pending.status === 'failed' ? 'failed_user' : 'pending_user',
        content: pending.content,
      })
    }

    return rows.filter((row) => row.role !== 'system')
  }, [messagesQuery.data, pending])

  useEffect(() => {
    rememberRecentCase(caseUuid, caseTitle?.trim() || 'Untitled case')
  }, [caseUuid, caseTitle])

  function handleDraftChange(value: string) {
    setDraft(value)
    writeDraft(caseDraftScope(caseUuid), value)
  }

  async function handleFiles(files: File[], options: { photosOnly?: boolean; allowDuplicate?: boolean } = {}) {
    const file = files[0]
    if (!file) return
    try {
      const result = await upload.mutateAsync({
        caseUuid,
        fields: {
          file,
          category: EXECUTABLE_UPLOAD_CATEGORY,
          source: 'manual_ui',
          photos_only: options.photosOnly,
          allow_duplicate: options.allowDuplicate,
        },
      })
      const assetUuid = result.asset.asset_uuid
      setSelectedAssetUuids((current) =>
        current.includes(assetUuid) ? current : [...current, assetUuid],
      )
      setLiveAnnouncement(
        `${result.asset.original_filename?.trim() || 'Case material'} uploaded and attached to this message.`,
      )
    } catch (error) {
      if (error instanceof ApiError && error.code === 'duplicate_attachment') {
        setDuplicateFile(file)
        return
      }
    }
  }

  const terminal = isTerminalStatus(caseStatus)
  const submitting = pending?.status === 'pending' || mutation.isPending

  async function sendMessage(text: string, uploadRefs: string[]) {
    const trimmed = text.trim()
    if (!trimmed || submitting || terminal) {
      return
    }

    const clientId = `pending-${Date.now()}`
    const refsForRequest = [...uploadRefs]
    setPending({ clientId, content: trimmed, status: 'pending' })
    setDraft('')
    abortRef.current?.abort()
    const controller = new AbortController()
    abortRef.current = controller
    const requestCaseUuid = caseUuid

    try {
      await mutation.mutateAsync({
        caseUuid: requestCaseUuid,
        request: {
          message: trimmed,
          source: 'manual_ui',
          ...(refsForRequest.length > 0
            ? { upload_refs: refsForRequest }
            : {}),
        },
        signal: controller.signal,
      })

      if (caseUuidRef.current !== requestCaseUuid) {
        return
      }

      setPending(null)
      setOffset(0)
      setSelectedAssetUuids([])
      selectedAssetsRef.current = []
      clearDraft(caseDraftScope(requestCaseUuid))
      setSelected(null)

      setLiveAnnouncement('Assistant response ready.')
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') {
        return
      }
      if (caseUuidRef.current !== requestCaseUuid) {
        return
      }

      const message =
        error instanceof InteractionRejectedError
          ? error.message
          : error instanceof ApiError
            ? error.message
            : 'Unable to send the message.'

      setPending({
        clientId,
        content: trimmed,
        status: 'failed',
        errorMessage: message,
      })
      setDraft(trimmed)
      // Preserve attachment refs after recoverable failure.
      setSelectedAssetUuids(refsForRequest)
      selectedAssetsRef.current = refsForRequest
    }
  }

  function handleRetryFailed() {
    if (!pending || pending.status !== 'failed') {
      return
    }
    void sendMessage(pending.content, selectedAssetsRef.current)
  }

  function handleSelectCitation(
    messageKey: string,
    citationIndex: number,
    citation: InteractionCitation,
    chipElement: HTMLButtonElement | null,
  ) {
    const key = `${messageKey}:${citationIndex}`
    lastChipRef.current = chipElement
    setSelected({ key, citation })
  }

  function handleClearSelection() {
    setSelected(null)
    lastChipRef.current?.focus()
  }

  return (
    <div className={styles.layout}>
      <section
        className={styles.conversation}
        aria-labelledby={headingId}
        aria-busy={submitting || messagesQuery.isLoading || undefined}
      >
        <header className={styles.header}>
          <h2 id={headingId} className={styles.heading}>
            Ask the AI
          </h2>
        </header>
        <nav aria-label="Conversation pages" className={styles.pagination}>
          <button type="button" disabled={!offset || messagesQuery.isFetching}
            onClick={() => setOffset(0)}>Latest messages</button>
          <button type="button" disabled={!offset || messagesQuery.isFetching}
            onClick={() => setOffset(Math.max(0, offset - 50))}>Newer messages</button>
          <button type="button" disabled={!messagesQuery.data?.has_more || messagesQuery.isFetching}
            onClick={() => setOffset(offset + 50)}>Older messages</button>
        </nav>

        {messagesQuery.isLoading && !messagesQuery.data ? (
          <div className={styles.skeleton} role="status">
            Loading conversation…
          </div>
        ) : null}

        {messagesQuery.isError && !messagesQuery.data ? (
          <div className={styles.errorBox} role="alert">
            <p>
              {messagesQuery.error instanceof ApiError
                ? messagesQuery.error.message
                : 'Unable to load conversation history.'}
            </p>
            <button
              type="button"
              className={styles.retryButton}
              onClick={() => {
                void messagesQuery.refetch()
              }}
            >
              Retry
            </button>
          </div>
        ) : null}

        {displayMessages.length > 0 ? (
          <MessageList
            messages={displayMessages}
            selectedCitationKey={selected?.key ?? null}
            onSelectCitation={handleSelectCitation}
            onRetryRetrieval={
              pending?.status === 'failed' ? handleRetryFailed : undefined
            }
            chipRefs={chipRefs.current}
            liveAnnouncement={liveAnnouncement}
          />
        ) : null}

        {submitting ? (
          <p className={styles.researching} role="status">
            {researchElapsed
              ? 'Looking up supporting authority…'
              : 'Working on an answer…'}
          </p>
        ) : null}

        {pending?.status === 'failed' ? (
          <div className={styles.errorBox} role="alert">
            <p>{pending.errorMessage ?? 'Message failed to send.'}</p>
            <button
              type="button"
              className={styles.retryButton}
              onClick={handleRetryFailed}
            >
              Retry
            </button>
          </div>
        ) : null}

        {liveAnnouncement ? (
          <p className={styles.liveRegion} role="status">
            {liveAnnouncement}
          </p>
        ) : null}

        <ConversationComposer
          caseUuid={caseUuid}
          value={draft}
          selectedAssetUuids={selectedAssetUuids}
          pending={submitting}
          readOnlyReason={
            terminal
              ? 'This case is closed. Reopen it before continuing the conversation.'
              : null
          }
          onChange={handleDraftChange}
          onSelectedAssetsChange={setSelectedAssetUuids}
          onFiles={(files, options) => void handleFiles(files, options)}
          onSubmit={() => {
            void sendMessage(draft, selectedAssetUuids)
          }}
        />
      </section>

      <SourceDetails
        citation={selected?.citation ?? null}
        anchor={lastChipRef.current}
        onClose={handleClearSelection}
      />
      <ConfirmActionDialog
        open={duplicateFile != null}
        title="Attach this file again?"
        description="This file looks like it is already attached to the case. Attach it anyway, or keep the existing copy."
        dismissLabel="Keep Existing"
        confirmLabel="Attach Anyway"
        busyLabel="Attaching…"
        onDismiss={() => setDuplicateFile(null)}
        onConfirm={() => {
          if (duplicateFile) {
            void handleFiles([duplicateFile], { allowDuplicate: true })
          }
          setDuplicateFile(null)
        }}
      />
    </div>
  )
}
