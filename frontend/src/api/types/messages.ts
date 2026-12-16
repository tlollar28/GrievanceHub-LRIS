import type { CaseMessageResponse, CaseMessagesResponse } from './steward.generated'

export type MessageOrder = 'oldest_first' | 'newest_first'

export type CaseMessage = CaseMessageResponse

export type ListCaseMessagesParams = {
  limit?: number
  offset?: number
  order?: MessageOrder
}

export type ListCaseMessagesResponse = CaseMessagesResponse

/** Backend defaults from CaseService. */
export const MESSAGES_DEFAULT_LIMIT = 50
export const MESSAGES_MAX_LIMIT = 100
