import {
  createContext,
  type ChangeEvent,
  type FormEvent,
  useContext,
} from 'react'
import type { AssistantInteractionResponse } from '../../api/types/assistant'

export type AssistantSessionMessage = {
  id: number | string
  role: 'user' | 'assistant'
  content: string
  failed?: boolean
  response?: AssistantInteractionResponse
}

export type AssistantSessionAttachment = {
  id: number | string
  name: string
  media_type: string
  kind?: 'file' | 'image'
  status?: 'preparing' | 'uploading' | 'ready' | 'failed'
  file_size?: number
  attachment_uuid?: string
  text?: string
  previewUrl?: string
  error?: string
  file?: File
}

export type TransientSessionAction = 'discard' | 'duplicate'

export type GlobalAssistantSession = {
  currentCaseUuid?: string
  assistantOpen: boolean
  conversationUuid: string | null
  messages: AssistantSessionMessage[]
  attachments: AssistantSessionAttachment[]
  draft: string
  loading: boolean
  creatingCase: boolean
  recovering: boolean
  error: string | null
  conversionError: string | null
  attachmentError: string | null
  announcement: string
  conversionIdempotencyKey: string
  hasUsefulContext: boolean
  hasMeaningfulTransientContent: boolean
  pendingSessionAction: TransientSessionAction | null
  sessionActionBusy: boolean
  composerFocusNonce: number
  duplicateFile: File | null
  historyQueryKey: readonly [string, string]
  openAssistant: () => void
  closeAssistant: () => void
  setDraft: (value: string) => void
  addAttachment: (event: ChangeEvent<HTMLInputElement>) => Promise<void>
  addFiles: (files: File[], options?: { photosOnly?: boolean; allowDuplicate?: boolean }) => Promise<void>
  removeAttachment: (id: number | string) => void
  retryAttachment: (id: string) => void
  retryFailedMessage: () => void
  sendMessage: (event: FormEvent<HTMLFormElement>) => Promise<void>
  createCaseFromContext: () => Promise<void>
  requestStartNewConversation: () => void
  requestDiscardConversation: () => void
  confirmPendingSessionAction: () => void
  dismissPendingSessionAction: () => void
  setAnnouncement: (value: string) => void
  resetAfterConversion: () => void
  openConversation: (conversationUuid: string) => Promise<void>
  refreshHistory: () => void
}

export const GlobalAssistantContext =
  createContext<GlobalAssistantSession | null>(null)

export function useGlobalAssistantSession(): GlobalAssistantSession {
  const value = useContext(GlobalAssistantContext)
  if (!value) {
    throw new Error(
      'useGlobalAssistantSession must be used inside GlobalAssistantSessionProvider.',
    )
  }
  return value
}
