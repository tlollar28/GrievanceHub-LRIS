import { stewardRequest } from './stewardClient'
import type {
  CaseArchiveRequest,
  CaseArchiveResponse,
  CaseCloseRequest,
  CaseCloseResponse,
  CaseSettleRequest,
  CaseSettleResponse,
  RecordStepOutcomeRequest,
} from './types/workflow'

export function recordCaseOutcome(caseUuid: string, body: RecordStepOutcomeRequest) {
  return stewardRequest('POST /cases/{case_uuid}/outcomes', caseUuid, {
    body,
  })
}

/** POST /cases/saved/{case_uuid}/close */
export function closeSavedCase(
  caseUuid: string,
  body: CaseCloseRequest,
  signal?: AbortSignal,
): Promise<CaseCloseResponse> {
  return stewardRequest('POST /cases/saved/{case_uuid}/close', caseUuid, {
    body,
    signal,
  })
}

/** POST /cases/saved/{case_uuid}/settle */
export function settleSavedCase(
  caseUuid: string,
  body: CaseSettleRequest = {},
  signal?: AbortSignal,
): Promise<CaseSettleResponse> {
  return stewardRequest('POST /cases/saved/{case_uuid}/settle', caseUuid, {
    body,
    signal,
  })
}

/** POST /cases/saved/{case_uuid}/archive */
export function archiveSavedCase(
  caseUuid: string,
  body?: CaseArchiveRequest | null,
  signal?: AbortSignal,
): Promise<CaseArchiveResponse> {
  const options: {
    body?: CaseArchiveRequest
    signal?: AbortSignal
  } = { signal }
  if (body) {
    options.body = body
  }
  return stewardRequest(
    'POST /cases/saved/{case_uuid}/archive', caseUuid,
    options,
  )
}
