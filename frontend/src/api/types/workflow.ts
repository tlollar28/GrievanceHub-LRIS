import type * as Api from './steward.generated'

/** Explicit FSM states from CaseWorkflowService / WorkflowState. */
export type WorkflowState =
  | 'case_open'
  | 'step_1_analysis'
  | 'step_1_draft'
  | 'step_1_awaiting_steward_review'
  | 'step_1_official'
  | 'step_1_awaiting_management_response'
  | 'step_1_response_received'
  | 'step_1_decision_required'
  | 'step_1_resolved'
  | 'step_1_appealed'
  | 'step_2_analysis'
  | 'step_2_draft'
  | 'step_2_awaiting_steward_review'
  | 'step_2_official'
  | 'step_2_awaiting_management_response'
  | 'step_2_response_received'
  | 'step_2_decision_required'
  | 'step_2_resolved'
  | 'step_2_appealed'
  | 'step_3_analysis'
  | 'step_3_draft'
  | 'step_3_awaiting_steward_review'
  | 'step_3_official'
  | 'step_3_awaiting_management_response'
  | 'step_3_response_received'
  | 'step_3_decision_required'
  | 'step_3_resolved'
  | 'settled'
  | 'closed'
  | 'reopened'
  | (string & {})

export type OutcomeType =
  | 'pending'
  | 'resolved'
  | 'granted'
  | 'partially_granted'
  | 'denied'
  | 'withdrawn'
  | 'settled'
  | 'appealed'
  | 'closed_no_appeal'
  | 'unknown'

/** GET /cases/{case_uuid}/workflow */
export type WorkflowStateView = {
  case_uuid: string
  explicit_state: WorkflowState
  current_grievance_step: string | null
  case_status: string | null
  inferred: boolean
  inference_confidence: 'confirmed' | 'inferred' | 'unknown'
  permitted_next_states: string[]
  updated_at: string | null
}

/** POST /cases/{case_uuid}/workflow/transitions */
export type WorkflowTransitionInput = {
  to_state: WorkflowState | string
  reason?: string | null
  actor_id?: string | null
  grievance_step?: string | null
  allow_authorized_override?: boolean
  source_type?: string | null
  source_uuid?: string | null
  metadata?: Record<string, unknown>
}

/** POST /cases/{case_uuid}/outcomes — RecordStepOutcomeRequest */
export type RecordStepOutcomeRequest = Api.RecordStepOutcomeRequest

export type CaseStepOutcomeRecord = Api.CaseStepOutcomeRecord

export type CaseStepStageSummary = Api.CaseStepStage

/** Response envelope from POST /cases/{uuid}/outcomes */
export type RecordStepOutcomeResponse = Api.OutcomeResponse

/** POST /cases/saved/{uuid}/close — CaseCloseRequest */
export type CaseCloseRequest = Api.CaseCloseRequest

export type CaseCloseResponse = Api.LifecycleResponse

/** POST /cases/saved/{uuid}/settle — CaseSettleRequest */
export type CaseSettleRequest = Api.CaseSettleRequest

export type CaseSettleResponse = Api.LifecycleResponse

/**
 * POST /cases/saved/{uuid}/archive
 * Backend accepts UpdateStatusRequest | None. When a JSON body is sent,
 * `status` is required (`archived`). Prefer omitting the body entirely when
 * no reason is provided.
 */
export type CaseArchiveRequest = {
  status: 'archived'
  reason?: string | null
}

export type CaseArchiveResponse = Api.LifecycleResponse

export const OUTCOME_TYPE_VALUES: readonly OutcomeType[] = [
  'pending',
  'resolved',
  'granted',
  'partially_granted',
  'denied',
  'withdrawn',
  'settled',
  'appealed',
  'closed_no_appeal',
  'unknown',
] as const
