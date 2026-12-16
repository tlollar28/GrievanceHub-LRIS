import { apiRequest } from './client'
import type {
  AssistantCaseConversionRequest,
  AssistantCaseConversionResponse,
  AssistantInteractionRequest,
  AssistantInteractionResponse,
} from './types/assistant'

export function submitAssistantInteraction(
  request: AssistantInteractionRequest,
  signal?: AbortSignal,
): Promise<AssistantInteractionResponse> {
  return apiRequest<AssistantInteractionResponse>('/assistant/interactions', {
    method: 'POST',
    body: request,
    signal,
  })
}

export function createCaseFromContext(
  request: AssistantCaseConversionRequest,
  signal?: AbortSignal,
): Promise<AssistantCaseConversionResponse> {
  return apiRequest<AssistantCaseConversionResponse>(
    '/assistant/case-conversions',
    {
      method: 'POST',
      body: request,
      signal,
    },
  )
}
