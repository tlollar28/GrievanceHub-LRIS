export type AssistantRole = 'user' | 'assistant'

export type AssistantPriorTurn = {
  role: AssistantRole
  content: string
}

export type AssistantTextAttachment = {
  name: string
  media_type: 'text/plain' | 'text/markdown'
  text: string
}

export type AssistantCitation = {
  document_type: string
  document_name: string
  article_or_section: string
  page: number | null
  quote: string
  grounded: boolean
  grounding_provenance:
    | 'retrieved_passage'
    | 'saved_report_authority'
    | 'ungrounded'
  grounding_passage_index: number | null
  grounding_authority_index: number | null
  source_id?: string | null
  source_document_id?: number | null
  source_chunk_id?: number | null
  authority_role?: string | null
}

export type AssistantInteractionRequest = {
  message: string
  prior_turns: AssistantPriorTurn[]
  current_case_uuid?: string
  attachments: AssistantTextAttachment[]
  conversation_uuid?: string | null
  source: 'manual_ui'
}

export type AssistantInteractionResponse = {
  answer: string
  answer_type: string
  citations: AssistantCitation[]
  disclosures: string[]
  facts_needed: string[]
  retrieval_status: 'ok' | 'empty' | 'failed' | 'skipped'
  retrieval_error: boolean
  context_mode: 'general'
  context_label: string
  current_case_uuid: string | null
  case_context_available: boolean
  case_context_used: boolean
  attachments_used: number
  conversation_uuid?: string | null
  images_provided_to_model?: number
}

export type AssistantCaseContext = {
  turns: AssistantPriorTurn[]
  attachments: AssistantTextAttachment[]
  conversation_uuid?: string | null
  source: 'manual_ui'
}

export type AssistantCaseConversionRequest = AssistantCaseContext & {
  user_name?: string | null
  local_number?: string | null
  idempotency_key: string
}

export type AssistantCaseConversionResponse = {
  case_uuid: string
  title: string
  created: boolean
  transferred_turn_count: number
  promoted_attachment_count: number
  asset_uuids: string[]
  source_conversation_uuid?: string | null
}
