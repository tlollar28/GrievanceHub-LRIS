import { apiRequest } from './client'
import type {
  CreateCaseRequest,
  CreateCaseResponse,
  UpdateCaseNumberRequest,
  UpdateCaseNumberResponse,
  UpdateFactsRequest,
  UpdateFactsResponse,
} from './types/cases'

/** POST /cases/ — create without auto-analysis or first chat turn. */
export function createCase(
  body: CreateCaseRequest,
  signal?: AbortSignal,
): Promise<CreateCaseResponse> {
  return apiRequest<CreateCaseResponse>('/cases/', {
    method: 'POST',
    body,
    signal,
  })
}

/** PATCH /cases/{case_uuid}/facts — replaces known_facts; returns case summary. */
export function updateCaseFacts(
  caseUuid: string,
  body: UpdateFactsRequest,
  signal?: AbortSignal,
): Promise<UpdateFactsResponse> {
  return apiRequest<UpdateFactsResponse>(`/cases/${encodeURIComponent(caseUuid)}/facts`, {
    method: 'PATCH',
    body,
    signal,
  })
}

/** PATCH /cases/{case_uuid} — updates only the steward-facing union case ID. */
export function updateCaseNumber(
  caseUuid: string,
  body: UpdateCaseNumberRequest,
  signal?: AbortSignal,
): Promise<UpdateCaseNumberResponse> {
  return apiRequest<UpdateCaseNumberResponse>(`/cases/${encodeURIComponent(caseUuid)}`, {
    method: 'PATCH',
    body,
    signal,
  })
}

export type DeleteCaseResponse = {
  case_uuid: string
  deleted: boolean
  deleted_row_count: number
}

/** DELETE /cases/{case_uuid} — canonical case-owned resource deletion. */
export function deleteCase(
  caseUuid: string,
  signal?: AbortSignal,
): Promise<DeleteCaseResponse> {
  return apiRequest<DeleteCaseResponse>(`/cases/${encodeURIComponent(caseUuid)}`, {
    method: 'DELETE',
    signal,
  })
}
