import { apiMultipartRequest, apiRequest } from './client'
import type {
  ActiveConversationResponse,
  ChatHistorySort,
  GlobalAttachmentSummary,
  GlobalConversationListResponse,
  GlobalConversationSummary,
} from './types/chatHistory'

export function fetchStewardSession() {
  return apiRequest<{ identity_kind: string; ready: boolean }>('/assistant/session')
}

export function listChatHistory(params: {
  search?: string
  sort?: ChatHistorySort
} = {}, signal?: AbortSignal) {
  const query = new URLSearchParams()
  if (params.search) query.set('search', params.search)
  if (params.sort) query.set('sort', params.sort)
  const suffix = query.toString() ? `?${query}` : ''
  return apiRequest<GlobalConversationListResponse>(`/assistant/conversations${suffix}`, { signal })
}

export function fetchActiveConversation(signal?: AbortSignal) {
  return apiRequest<ActiveConversationResponse>('/assistant/conversations/active', { signal })
}

export function startNewConversation() {
  return apiRequest<ActiveConversationResponse>('/assistant/conversations/new', {
    method: 'POST',
  })
}

export function discardActiveConversation() {
  return apiRequest<ActiveConversationResponse>('/assistant/conversations/discard', {
    method: 'POST',
  })
}

export function activateConversation(conversationUuid: string) {
  return apiRequest<ActiveConversationResponse>(
    `/assistant/conversations/${encodeURIComponent(conversationUuid)}/activate`,
    { method: 'POST' },
  )
}

export function updateConversation(
  conversationUuid: string,
  body: { title?: string; pinned?: boolean },
) {
  return apiRequest<GlobalConversationSummary>(
    `/assistant/conversations/${encodeURIComponent(conversationUuid)}`,
    { method: 'PATCH', body },
  )
}

export function bulkDeleteConversations(conversationUuids: string[]) {
  return apiRequest<{ deleted_count: number; conversation_uuids: string[] }>(
    '/assistant/conversations/bulk-delete',
    { method: 'POST', body: { conversation_uuids: conversationUuids } },
  )
}

export function restoreConversations(conversationUuids: string[]) {
  return apiRequest<{ restored_count: number; conversation_uuids: string[] }>(
    '/assistant/conversations/restore',
    { method: 'POST', body: { conversation_uuids: conversationUuids } },
  )
}

export function uploadConversationAttachment(
  conversationUuid: string,
  file: File,
  options: { photosOnly?: boolean; allowDuplicate?: boolean } = {},
) {
  const formData = new FormData()
  formData.append('file', file)
  formData.append('photos_only', options.photosOnly ? 'true' : 'false')
  formData.append('allow_duplicate', options.allowDuplicate ? 'true' : 'false')
  return apiMultipartRequest<GlobalAttachmentSummary>(
    `/assistant/conversations/${encodeURIComponent(conversationUuid)}/attachments`,
    { formData },
  )
}

export function deleteConversationAttachment(
  conversationUuid: string,
  attachmentUuid: string,
) {
  return apiRequest<void>(
    `/assistant/conversations/${encodeURIComponent(conversationUuid)}/attachments/${attachmentUuid}`,
    { method: 'DELETE' },
  )
}

export function fetchCasePins() {
  return apiRequest<{ case_uuids: string[] }>('/assistant/case-pins')
}

export function setCasePin(caseUuid: string, pinned: boolean) {
  return apiRequest<{ case_uuids: string[] }>('/assistant/case-pins', {
    method: 'POST',
    body: { case_uuid: caseUuid, pinned },
  })
}
