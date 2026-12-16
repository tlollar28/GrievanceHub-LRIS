export type ChatHistorySort =
  | 'recently_updated'
  | 'newest_created'
  | 'oldest'
  | 'title'

export type GlobalAttachmentSummary = {
  attachment_uuid: string
  filename: string
  mime_type: string
  file_size: number
  kind: 'file' | 'image'
  status: 'preparing' | 'uploading' | 'ready' | 'failed'
  duplicate_of?: string | null
}

export type GlobalConversationMessage = {
  message_uuid: string
  role: 'user' | 'assistant'
  content: string
  created_at: string
  citations: Array<{
    document_type: string
    document_name: string
    article_or_section: string
    page: number | null
    quote: string
    grounded: boolean
    grounding_provenance: string
    grounding_passage_index: number | null
    grounding_authority_index: number | null
  }>
  disclosures: string[]
  failed: boolean
}

export type GlobalConversationSummary = {
  conversation_uuid: string
  title: string
  title_source: 'fallback' | 'auto' | 'manual'
  preview: string | null
  pinned: boolean
  status: 'active' | 'archived'
  converted_case_uuid: string | null
  converted_case_id: string | null
  created_at: string
  updated_at: string
  message_count: number
  attachment_count: number
}

export type ActiveConversationResponse = {
  conversation: GlobalConversationSummary | null
  messages: GlobalConversationMessage[]
  attachments: GlobalAttachmentSummary[]
}

export type GlobalConversationListResponse = {
  count: number
  items: GlobalConversationSummary[]
  sort: ChatHistorySort
  search: string | null
}
