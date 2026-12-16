import {
  type ChangeEvent,
  type FormEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  createCaseFromContext as persistCaseFromContext,
  submitAssistantInteraction,
} from '../../api/assistant'
import { ApiError } from '../../api/client'
import {
  uploadConversationAttachment,
} from '../../api/chatHistory'
import type { AssistantPriorTurn } from '../../api/types/assistant'
import { useAssistantConversation } from '../../features/assistant/useAssistantConversation'
import { useCurrentCaseUuid } from '../../features/assistant/useCurrentCaseUuid'
import { savedCaseKeys } from '../../features/cases/savedCaseActions'
import {
  clearDraft,
  globalDraftScope,
  readDraft,
  writeDraft,
} from '../../drafts/draftPersistence'
import { useToast } from '../ui/useToast'
import {
  type AssistantSessionAttachment,
  type GlobalAssistantSession,
  type AssistantSessionMessage,
  type TransientSessionAction,
  GlobalAssistantContext,
} from './useGlobalAssistantSession'

import {
  isSupportedAttachmentFile,
  isSupportedImageFile,
  SUPPORTED_ATTACHMENT_MESSAGE,
} from '../../features/attachments/supportedTypes'

const MAX_ATTACHMENTS = 8

function newIdempotencyKey(): string {
  if (typeof globalThis.crypto?.randomUUID === 'function') {
    return globalThis.crypto.randomUUID()
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (token) => {
    const random = Math.floor(Math.random() * 16)
    const value = token === 'x' ? random : (random & 0x3) | 0x8
    return value.toString(16)
  })
}

function isImageFile(file: File): boolean {
  return isSupportedImageFile(file)
}

export function GlobalAssistantSessionProvider({
  children,
}: {
  children: ReactNode
}) {
  const currentCaseUuid = useCurrentCaseUuid()
  const location = useLocation()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const toast = useToast()
  const conversation = useAssistantConversation()
  const { conversationUuid, messages, recovering } = conversation
  const [assistantOpen, setAssistantOpen] = useState(false)
  const [draft, setDraftState] = useState('')
  const [pendingAttachments, setPendingAttachments] = useState<
    (AssistantSessionAttachment & { conversationUuid: string | null })[]
  >([])
  const previewUrls = useRef(new Map<string, string>())
  const attachments = [
    ...conversation.attachments.map((item) => ({ ...item, previewUrl: previewUrls.current.get(String(item.id)) })),
    ...pendingAttachments.filter((item) => item.conversationUuid === conversationUuid),
  ]
  const [loading, setLoading] = useState(false)
  const [creatingCase, setCreatingCase] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [conversionError, setConversionError] = useState<string | null>(null)
  const [attachmentError, setAttachmentError] = useState<string | null>(null)
  const [announcement, setAnnouncement] = useState('')
  const [conversionIdempotencyKey, setConversionIdempotencyKey] = useState(
    newIdempotencyKey,
  )
  const [pendingSessionAction, setPendingSessionAction] =
    useState<TransientSessionAction | null>(null)
  const [sessionActionBusy, setSessionActionBusy] = useState(false)
  const [composerFocusNonce, setComposerFocusNonce] = useState(0)
  const [duplicateFile, setDuplicateFile] = useState<File | null>(null)
  const conversionSubmitting = useRef(false)
  const sessionActionLock = useRef(false)
  const nextMessageId = useRef(1)
  const conversationUuidRef = useRef<string | null>(null)
  const pendingPhotosOnly = useRef(false)

  conversationUuidRef.current = conversationUuid
  const locationPathRef = useRef(location.pathname)
  locationPathRef.current = location.pathname
  const draftRef = useRef(draft)
  draftRef.current = draft

  const setDraft = useCallback((value: string) => {
    setDraftState(value)
    writeDraft(globalDraftScope(conversationUuidRef.current), value)
  }, [])

  const restoredUuid = useRef<string | null | undefined>(undefined)
  useEffect(() => {
    if (recovering || restoredUuid.current === conversationUuid) return
    const previousUuid = restoredUuid.current ?? null
    restoredUuid.current = conversationUuid
    const previousDraft = readDraft(globalDraftScope(previousUuid)) || draftRef.current
    const stored = readDraft(globalDraftScope(conversationUuid))
    if (!stored && previousUuid === null && previousDraft && conversationUuid) {
      writeDraft(globalDraftScope(conversationUuid), previousDraft)
      clearDraft(globalDraftScope(null))
      setDraftState(previousDraft)
    } else {
      setDraftState(stored || (previousUuid === null && conversationUuid === null ? previousDraft : ''))
    }
    setConversionIdempotencyKey(newIdempotencyKey())
  }, [conversationUuid, recovering])

  useEffect(() => {
    const urls = previewUrls.current
    return () => { urls.forEach((url) => URL.revokeObjectURL(url)); urls.clear() }
  }, [])

  const ensureConversation = useCallback(async (): Promise<string> => {
    const uuid = await conversation.ensureConversation()
    conversationUuidRef.current = uuid
    const keepDraft = draftRef.current
    if (keepDraft.trim()) writeDraft(globalDraftScope(uuid), keepDraft)
    return uuid
  }, [conversation])

  const addFiles = useCallback(
    async (files: File[], options: { photosOnly?: boolean; allowDuplicate?: boolean } = {}) => {
      const file = files[0]
      if (!file) return
      setAttachmentError(null)
      if (attachments.length >= MAX_ATTACHMENTS) {
        setAttachmentError(`Up to ${MAX_ATTACHMENTS} files can be attached.`)
        return
      }
      if (file.name.toLowerCase().endsWith('.heic') || file.type.includes('heic') || file.type.includes('heif')) {
        setAttachmentError('HEIC/HEIF photos are not supported. Use JPEG, PNG, or WebP.')
        return
      }
      const photosOnly = Boolean(options.photosOnly)
      if (photosOnly && !isImageFile(file) && !file.type.startsWith('image/')) {
        setAttachmentError('Photos supports JPEG, PNG, and WebP.')
        return
      }
      if (!photosOnly && !isSupportedAttachmentFile(file)) {
        setAttachmentError(SUPPORTED_ATTACHMENT_MESSAGE)
        return
      }
      const tempId = `upload-${Date.now()}`
      const previewUrl = isImageFile(file) ? URL.createObjectURL(file) : undefined
      if (previewUrl) previewUrls.current.set(tempId, previewUrl)
      setPendingAttachments((current) => [
        ...current,
        {
          id: tempId,
          conversationUuid: conversationUuidRef.current,
          name: file.name,
          media_type: file.type || 'application/octet-stream',
          kind: isImageFile(file) ? 'image' : 'file',
          status: 'uploading',
          file_size: file.size,
          previewUrl,
          file,
        },
      ])
      let uploadUuid: string | null = null
      try {
        const uuid = await ensureConversation()
        uploadUuid = uuid
        setPendingAttachments((current) => current.map((item) => item.id === tempId ? { ...item, conversationUuid: uuid } : item))
        const uploaded = await uploadConversationAttachment(uuid, file, {
          photosOnly,
          allowDuplicate: options.allowDuplicate,
        })
        conversation.recordAttachment(uuid, uploaded)
        setPendingAttachments((current) => current.filter((item) => item.id !== tempId))
        if (previewUrl) {
          previewUrls.current.delete(tempId)
          previewUrls.current.set(uploaded.attachment_uuid, previewUrl)
        }
        if (!conversation.isCurrent(uuid)) return
        setAnnouncement(`${uploaded.filename} attached.`)
        void queryClient.invalidateQueries({ queryKey: conversation.historyKey })
      } catch (uploadError) {
        if (uploadUuid && !conversation.isCurrent(uploadUuid)) {
          setPendingAttachments((current) => current.filter((item) => item.id !== tempId))
          return
        }
        if (uploadError instanceof ApiError && uploadError.code === 'duplicate_attachment') {
          pendingPhotosOnly.current = photosOnly
          setDuplicateFile(file)
          setPendingSessionAction('duplicate')
          setPendingAttachments((current) => current.filter((item) => item.id !== tempId))
          return
        }
        const message =
          uploadError instanceof Error
            ? uploadError.message
            : 'The selected file could not be attached.'
        setAttachmentError(message)
        setPendingAttachments((current) =>
          current.map((item) =>
            item.id === tempId ? { ...item, status: 'failed', error: message } : item,
          ),
        )
      }
    },
    [attachments.length, ensureConversation, conversation, queryClient],
  )

  const addAttachment = async (event: ChangeEvent<HTMLInputElement>) => {
    const list = event.target.files ? Array.from(event.target.files) : []
    const photosOnly = event.target.getAttribute('data-photos') === 'true'
    event.target.value = ''
    await addFiles(list, { photosOnly })
  }

  const removeAttachment = (id: number | string) => {
    const uuid = conversationUuidRef.current
    const attachment = attachments.find((item) => item.id === id)
    const removePreview = () => {
      const url = previewUrls.current.get(String(id))
      if (url) URL.revokeObjectURL(url)
      previewUrls.current.delete(String(id))
    }
    if (uuid && attachment?.attachment_uuid) {
      void conversation.removeAttachment(uuid, attachment.attachment_uuid).then(removePreview).catch((requestError: unknown) => {
        if (conversation.isCurrent(uuid)) setAttachmentError(requestError instanceof Error ? requestError.message : 'The attachment could not be removed.')
      })
    } else {
      setPendingAttachments((current) => current.filter((item) => item.id !== id))
      removePreview()
    }
  }

  const retryAttachment = (id: string) => {
    const attachment = attachments.find((item) => item.id === id)
    if (attachment && 'file' in attachment && attachment.file instanceof File) {
      void addFiles([attachment.file])
    }
  }

  const sendMessage = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const message = draft.trim()
    if (!message || loading) return

    const priorTurns: AssistantPriorTurn[] = messages
      .filter((item) => !item.failed)
      .map((item) => ({ role: item.role, content: item.content }))
      .slice(-12)
    const userMessage: AssistantSessionMessage = {
      id: nextMessageId.current++,
      role: 'user',
      content: message,
    }
    setDraft('')
    clearDraft(globalDraftScope(conversationUuidRef.current))
    setError(null)
    setConversionError(null)
    setLoading(true)
    setAnnouncement('Sending message to the assistant.')

    let requestUuid: string | null = null
    try {
      const uuid = await ensureConversation()
      requestUuid = uuid
      conversation.appendMessage(uuid, userMessage)
      const response = await submitAssistantInteraction({
        message,
        prior_turns: priorTurns,
        current_case_uuid: currentCaseUuid,
        attachments: [],
        conversation_uuid: uuid,
        source: 'manual_ui',
      })
      conversation.appendMessage(uuid, {
        id: nextMessageId.current++, role: 'assistant', content: response.answer, response,
      })
      if (!conversation.isCurrent(uuid)) return
      setAnnouncement('Assistant response received.')
      void queryClient.invalidateQueries({ queryKey: conversation.historyKey })
    } catch (requestError) {
      const safeMessage =
        requestError instanceof Error
          ? requestError.message
          : 'The assistant request failed.'
      if (requestUuid) {
        conversation.failMessage(requestUuid, userMessage.id)
        if (!conversation.isCurrent(requestUuid)) return
      } else {
        setDraft(message)
      }
      setError(safeMessage)
      setAnnouncement('Assistant response failed.')
    } finally {
      setLoading(false)
    }
  }

  const retryFailedMessage = () => {
    const failed = [...messages].reverse().find((item) => item.failed)
    if (!failed || loading) return
    if (conversationUuid) conversation.removeMessage(conversationUuid, failed.id)
    setDraft(failed.content)
    setError(null)
    setComposerFocusNonce((current) => current + 1)
  }

  const reportSessionError = (requestError: unknown) => {
    setError(requestError instanceof Error ? requestError.message : 'The conversation could not be changed.')
  }

  const clearSessionErrors = () => {
    setError(null)
    setConversionError(null)
    setAttachmentError(null)
  }

  const requestStartNewConversation = () => {
    if (loading || creatingCase || sessionActionLock.current) return
    void (async () => {
      const created = await conversation.select({ kind: 'new' })
      if (!created) return
      clearSessionErrors()
      setComposerFocusNonce((current) => current + 1)
      setAnnouncement('Ready for a new conversation. Previous chat was saved to Chat History.')
      void queryClient.invalidateQueries({ queryKey: conversation.historyKey })
    })().catch(reportSessionError)
  }

  const requestDiscardConversation = () => {
    if (loading || creatingCase || sessionActionLock.current) return
    if (messages.length === 0 && attachments.length === 0 && !draft.trim()) {
      setAssistantOpen(false)
      setAnnouncement('Conversation discarded.')
      return
    }
    setPendingSessionAction('discard')
  }

  const dismissPendingSessionAction = () => {
    if (sessionActionLock.current || sessionActionBusy) return
    setPendingSessionAction(null)
    setDuplicateFile(null)
  }

  const confirmPendingSessionAction = () => {
    if (!pendingSessionAction || sessionActionLock.current) return
    sessionActionLock.current = true
    setSessionActionBusy(true)
    const action = pendingSessionAction
    void (async () => {
      try {
        if (action === 'discard') {
          const payload = await conversation.select({ kind: 'discard' })
          if (!payload) return
          clearSessionErrors()
          setAssistantOpen(false)
          setAnnouncement('Conversation discarded. Nothing was saved to a case.')
          void queryClient.invalidateQueries({ queryKey: conversation.historyKey })
        } else if (action === 'duplicate' && duplicateFile) {
          await addFiles([duplicateFile], {
            allowDuplicate: true,
            photosOnly: pendingPhotosOnly.current,
          })
        }
      } catch (requestError) {
        reportSessionError(requestError)
      } finally {
        setPendingSessionAction(null)
        setDuplicateFile(null)
        sessionActionLock.current = false
        setSessionActionBusy(false)
      }
    })()
  }

  const openAssistant = () => {
    if (locationPathRef.current === '/dashboard') {
      document.getElementById('dashboard-assistant-message')?.focus()
      setAnnouncement('Dashboard assistant workspace focused.')
      return
    }
    setAssistantOpen(true)
    setAnnouncement(
      currentCaseUuid
        ? 'Assistant opened. A current case is available but is not used automatically.'
        : 'Assistant opened. This chat is saved in Chat History, not as a case.',
    )
  }

  const hasUsefulContext =
    messages.some((message) => !message.failed) || attachments.length > 0
  const hasMeaningfulTransientContent =
    messages.length > 0 || attachments.length > 0 || Boolean(draft.trim())

  const createCaseFromContext = async () => {
    if (
      !hasUsefulContext ||
      loading ||
      creatingCase ||
      conversionSubmitting.current
    ) {
      return
    }

    conversionSubmitting.current = true
    setCreatingCase(true)
    setConversionError(null)
    setAnnouncement('Creating a durable case from the active working context.')

    try {
      const response = await persistCaseFromContext({
        turns: messages
          .filter((message) => !message.failed)
          .map(({ role, content }) => ({ role, content })),
        attachments: [],
        conversation_uuid: conversationUuid,
        idempotency_key: conversionIdempotencyKey,
        source: 'manual_ui',
      })
      await queryClient.invalidateQueries({ queryKey: savedCaseKeys.lists() })
      const created = await conversation.select({ kind: 'new' })
      if (!created) return
      toast.notify('Case created from this conversation.')
      void navigate(`/cases/${response.case_uuid}`)
    } catch (requestError) {
      setConversionError(
        requestError instanceof Error
          ? requestError.message
          : 'The case could not be created.',
      )
      setAnnouncement(
        'Case creation failed. The conversation and attachments remain available.',
      )
    } finally {
      conversionSubmitting.current = false
      setCreatingCase(false)
    }
  }

  const openConversation = async (targetUuid: string) => {
    try {
      const payload = await conversation.select({ kind: 'open', uuid: targetUuid })
      if (!payload) return
      clearSessionErrors()
      setComposerFocusNonce((current) => current + 1)
      setAnnouncement('Conversation opened.')
      void queryClient.invalidateQueries({ queryKey: conversation.historyKey })
    } catch (requestError) {
      reportSessionError(requestError)
    }
  }

  const refreshHistory = () => {
    void queryClient.invalidateQueries({ queryKey: conversation.historyKey })
    void conversation.reload()
  }

  const value: GlobalAssistantSession = {
    currentCaseUuid,
    assistantOpen,
    conversationUuid,
    messages,
    attachments,
    draft,
    loading,
    creatingCase,
    recovering,
    error,
    conversionError,
    attachmentError,
    announcement,
    conversionIdempotencyKey,
    hasUsefulContext,
    hasMeaningfulTransientContent,
    pendingSessionAction,
    sessionActionBusy,
    composerFocusNonce,
    duplicateFile,
    historyQueryKey: conversation.historyKey,
    openAssistant,
    closeAssistant: () => {
      if (pendingSessionAction) return
      setAssistantOpen(false)
    },
    setDraft,
    addAttachment,
    addFiles,
    removeAttachment,
    retryAttachment,
    retryFailedMessage,
    sendMessage,
    createCaseFromContext,
    requestStartNewConversation,
    requestDiscardConversation,
    confirmPendingSessionAction,
    dismissPendingSessionAction,
    setAnnouncement,
    resetAfterConversion: () => {
      void conversation.select({ kind: 'new' }).catch(reportSessionError)
    },
    openConversation,
    refreshHistory,
  }

  return (
    <GlobalAssistantContext.Provider value={value}>
      {children}
    </GlobalAssistantContext.Provider>
  )
}
