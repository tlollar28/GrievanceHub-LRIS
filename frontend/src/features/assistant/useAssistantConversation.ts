import { useCallback, useEffect, useId, useRef } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  activateConversation, discardActiveConversation, fetchActiveConversation,
  fetchStewardSession, startNewConversation, deleteConversationAttachment,
} from '../../api/chatHistory'
import type { ActiveConversationResponse, GlobalAttachmentSummary, GlobalConversationMessage } from '../../api/types/chatHistory'
import type { AssistantInteractionResponse } from '../../api/types/assistant'
import type { AssistantSessionAttachment, AssistantSessionMessage } from '../../components/assistant/useGlobalAssistantSession'

function messagesFromApi(
  rows: GlobalConversationMessage[],
): AssistantSessionMessage[] {
  return rows.map((row, index) => ({
    id: row.message_uuid || index + 1,
    role: row.role,
    content: row.content,
    failed: row.failed,
    response:
      row.role === 'assistant'
        ? {
            answer: row.content,
            answer_type: 'fact',
            citations: row.citations as AssistantInteractionResponse['citations'],
            disclosures: row.disclosures,
            facts_needed: [],
            retrieval_status: 'skipped',
            retrieval_error: false,
            context_mode: 'general',
            context_label: 'General answer',
            current_case_uuid: null,
            case_context_available: false,
            case_context_used: false,
            attachments_used: 0,
            conversation_uuid: null,
            images_provided_to_model: 0,
          }
        : undefined,
  }))
}

function attachmentsFromApi(
  rows: GlobalAttachmentSummary[],
): AssistantSessionAttachment[] {
  return rows.map((row) => ({
    id: row.attachment_uuid,
    name: row.filename,
    media_type: row.mime_type,
    kind: row.kind,
    status: row.status,
    file_size: row.file_size,
    attachment_uuid: row.attachment_uuid,
  }))
}

type ConversationState = {
  conversationUuid: string | null
  messages: AssistantSessionMessage[]
  attachments: AssistantSessionAttachment[]
}

const emptyConversation: ConversationState = { conversationUuid: null, messages: [], attachments: [] }

function fromApi(payload: ActiveConversationResponse): ConversationState {
  return {
    conversationUuid: payload.conversation?.conversation_uuid ?? null,
    messages: messagesFromApi(payload.messages),
    attachments: attachmentsFromApi(payload.attachments),
  }
}

type Selection = { kind: 'new' | 'discard' } | { kind: 'open'; uuid: string }

/** Server conversation state belongs to the query cache. Each mounted steward
 * session has its own cache scope; late requests cannot populate a later session.
 * Drafts, upload File objects and panel state remain with the UI provider.
 */
export function useAssistantConversation() {
  const client = useQueryClient()
  const scope = useId()
  const key = ['assistant-conversation', scope] as const
  const mounted = useRef(true)
  const revision = useRef(0)
  const selectionQueue = useRef<Promise<unknown>>(Promise.resolve())
  const starting = useRef<Promise<string> | null>(null)
  const sessionReady = useRef<ReturnType<typeof fetchStewardSession> | null>(null)
  const ready = () => {
    if (!sessionReady.current) {
      sessionReady.current = fetchStewardSession().catch((error: unknown) => {
        sessionReady.current = null
        throw error
      })
    }
    return sessionReady.current
  }
  const options = {
    queryKey: key,
    queryFn: async ({ signal }: { signal: AbortSignal }) => {
      await ready()
      return fromApi(await fetchActiveConversation(signal))
    },
    staleTime: Infinity,
    gcTime: 0,
    retry: false as const,
    refetchOnWindowFocus: false,
  }
  const query = useQuery(options)
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      revision.current += 1
      void client.cancelQueries({ queryKey: ['assistant-conversation', scope], exact: true })
    }
  }, [client, scope])

  const selection = useMutation({
    mutationFn: async (action: Selection) => {
      await ready()
      if (action.kind === 'open') return activateConversation(action.uuid)
      return action.kind === 'new' ? startNewConversation() : discardActiveConversation()
    },
  })
  const select = async (action: Selection) => {
    const request = ++revision.current
    await client.cancelQueries({ queryKey: key, exact: true })
    // Serialize server active-pointer writes in user-intent order. A later
    // selection wins even if an earlier request takes longer to complete.
    const operation = selectionQueue.current.catch(() => undefined).then(() => {
      if (!mounted.current) return null
      return selection.mutateAsync(action)
    })
    selectionQueue.current = operation
    let payload: ActiveConversationResponse | null
    try {
      payload = await operation
    } catch (error) {
      if (mounted.current && request === revision.current) {
        try {
          // Earlier queued writes may have committed, or this request may have
          // committed before a transport failure. Read the canonical pointer
          // directly: the conversation query has staleTime: Infinity.
          const canonical = await fetchActiveConversation()
          if (mounted.current && request === revision.current) {
            client.setQueryData(key, fromApi(canonical))
          }
        } catch {
          // If reconciliation also fails, preserve the original selection error.
        }
      }
      throw error
    }
    if (!payload || !mounted.current || request !== revision.current) return null
    client.setQueryData(key, fromApi(payload))
    return payload
  }

  const ensureConversation = async (): Promise<string> => {
    const existing = client.getQueryData<ConversationState>(key)?.conversationUuid
    if (existing) return existing
    if (starting.current) return starting.current
    starting.current = (async () => {
      // Recovery and creation must not race into two active conversations.
      const recovered = await client.fetchQuery(options)
      if (recovered.conversationUuid) return recovered.conversationUuid
      const payload = await select({ kind: 'new' })
      const uuid = payload?.conversation?.conversation_uuid
      if (!uuid) throw new Error('A conversation could not be started.')
      return uuid
    })().finally(() => { starting.current = null })
    return starting.current
  }

  const updateCurrent = (uuid: string, update: (state: ConversationState) => ConversationState) => {
    if (!mounted.current) return
    client.setQueryData<ConversationState>(key, (state) =>
      state?.conversationUuid === uuid ? update(state) : state,
    )
  }
  const appendMessage = (uuid: string, message: AssistantSessionMessage) => {
    updateCurrent(uuid, (state) => ({ ...state, messages: [...state.messages, message] }))
  }
  const failMessage = (uuid: string, id: number | string) => {
    updateCurrent(uuid, (state) => ({ ...state, messages: state.messages.map((message) =>
      message.id === id ? { ...message, failed: true } : message) }))
  }
  const removeMessage = (uuid: string, id: number | string) => {
    updateCurrent(uuid, (state) => ({ ...state, messages: state.messages.filter((message) => message.id !== id) }))
  }
  const recordAttachment = (uuid: string, attachment: GlobalAttachmentSummary) => {
    updateCurrent(uuid, (state) => ({ ...state, attachments: [
      ...state.attachments.filter((item) => item.id !== attachment.attachment_uuid),
      ...attachmentsFromApi([attachment]),
    ] }))
  }
  const deletion = useMutation({
    mutationFn: ({ uuid, attachmentUuid }: { uuid: string; attachmentUuid: string }) =>
      deleteConversationAttachment(uuid, attachmentUuid),
    onSuccess: (_data, { uuid, attachmentUuid }) => {
      updateCurrent(uuid, (state) => ({ ...state, attachments: state.attachments.filter((item) => item.id !== attachmentUuid) }))
    },
  })
  const isCurrent = (uuid: string) => mounted.current && client.getQueryData<ConversationState>(key)?.conversationUuid === uuid
  const reload = useCallback(async () => {
    await client.invalidateQueries({ queryKey: ['assistant-conversation', scope], exact: true })
  }, [client, scope])

  return {
    ...(query.data ?? emptyConversation),
    historyKey: ['assistant-history', scope] as const,
    recovering: query.isPending && query.isFetching,
    recoveryError: query.error,
    ensureConversation, select, appendMessage, failMessage, removeMessage,
    recordAttachment, isCurrent, reload,
    removeAttachment: (uuid: string, attachmentUuid: string) => deletion.mutateAsync({ uuid, attachmentUuid }),
  }
}
