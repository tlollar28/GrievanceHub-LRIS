/**
 * Hand-mirrored from app/schemas/saved_case_schema.py and
 * app/schemas/grievance_template_schema.py (StepLevel / StepType).
 * Verified against FastAPI route signatures and OpenAPI query enums.
 * Reopen request/response fields use the checked generated API contract below.
 */

import type { CaseWorkspace } from './workspace'
import type * as Api from './steward.generated'

export type StepType =
  | 'step_1_initial'
  | 'step_2_appeal'
  | 'step_3_appeal'

export type SavedCaseWorkspaceStatus =
  | 'open'
  | 'closed'
  | 'reopened'
  | 'appealed'
  | 'settled'
  | 'archived'

export type SavedCaseStatusFilter = SavedCaseWorkspaceStatus | 'all'

export type SavedCaseAction =
  | 'open_case'
  | 'reopen_case'
  | 'continue_to_next_step'
  | 'view_timeline'
  | 'create_form_draft'
  | 'settle_case'
  | 'archive_case'

export type ReopenSource = Api.ReopenWorkflowResponse['source']

export type SavedCaseOrder = 'newest_first' | 'oldest_first'

export type SavedCaseTemplateAvailability = {
  step_type: StepType | null
  template_available: boolean
  template_id: string | null
  availability_status:
    | 'available'
    | 'unavailable'
    | 'deferred_separate_form_required'
    | 'unconfirmed_pending_steward_confirmation'
    | null
}

export type SavedCaseSummary = {
  case_id: number
  case_uuid: string
  case_number: string | null
  title: string | null
  issue_summary: string | null
  grievant_or_class: string | null
  current_step_type: StepType | null
  current_step_status: string | null
  workspace_status: SavedCaseWorkspaceStatus
  legacy_case_status: string
  created_at: string | null
  last_activity_at: string | null
  closed_at: string | null
  reopened_at: string | null
  latest_outcome_summary: string | null
  latest_outcome_type: string | null
  template_availability: SavedCaseTemplateAvailability | null
  available_actions: SavedCaseAction[]
  has_step_progression: boolean
}

export type SavedCaseListResponse = {
  count: number
  total: number | null
  limit: number | null
  offset: number | null
  has_more: boolean
  order: SavedCaseOrder
  status_filter: SavedCaseStatusFilter
  step_filter: StepType | null
  search: string | null
  cases: SavedCaseSummary[]
  payload_mode: 'summary_only'
}

export type OpenCaseRequest = {
  source?: ReopenSource
}

export type ReopenCaseRequest = Api.ReopenCaseRequest

export type OpenCaseResponse = {
  case: SavedCaseSummary
  action_taken: 'already_open' | 'opened' | 'closed_requires_reopen'
  message: string
  workspace: CaseWorkspace | null
}

/** Generated envelope with the existing detailed workspace/list projections. */
export type ReopenCaseResponse = Api.ReopenWorkflowResponse & {
  case: SavedCaseSummary
  workspace: CaseWorkspace | null
}

/** @deprecated Prefer CaseWorkspace — open/reopen return the full workspace aggregate. */
export type CaseWorkspaceBootstrap = CaseWorkspace

export type ListSavedCasesParams = {
  status?: SavedCaseStatusFilter
  step?: StepType | null
  search?: string | null
  order?: SavedCaseOrder
  limit?: number
  offset?: number
}
