import { useEffect, useState } from 'react'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { updateCaseNumber } from '../../api/cases'
import type { CaseWorkspace } from '../../api/types/workspace'
import type { SavedCaseWorkspaceStatus } from '../../api/types/savedCases'
import {
  caseDisplayTitle,
  formatStepType,
} from '../../features/cases/savedCaseFilters'
import {
  isTerminalWorkspaceStatus,
  savedCaseKeys,
  workspaceKeys,
} from '../../features/cases/savedCaseActions'
import { WorkspaceStatusBadge } from '../cases/WorkspaceStatusBadge'
import { DeleteCaseDialog } from './DeleteCaseDialog'
import { Icon } from '../ui/Icon'
import { formatDateTime } from '../../utils/formatDate'
import styles from './CaseContextHeader.module.css'

const WORKSPACE_STATUSES = new Set([
  'open',
  'closed',
  'reopened',
  'appealed',
  'settled',
  'archived',
])

function asWorkspaceStatus(
  value: string | null | undefined,
): SavedCaseWorkspaceStatus | null {
  if (!value || !WORKSPACE_STATUSES.has(value)) {
    return null
  }
  return value as SavedCaseWorkspaceStatus
}

type Props = {
  workspace: CaseWorkspace
  casesListHref?: string
  compact?: boolean
}

export function CaseContextHeader({
  workspace,
  casesListHref = '/cases',
  compact = false,
}: Props) {
  const [copyMessage, setCopyMessage] = useState<string | null>(null)
  const [deleteOpen, setDeleteOpen] = useState(false)
  const [editingCaseNumber, setEditingCaseNumber] = useState(false)
  const [caseNumberInput, setCaseNumberInput] = useState('')
  const queryClient = useQueryClient()
  const summary = workspace.workspace_summary
  const overview = workspace.case_overview ?? workspace.overview
  const status =
    asWorkspaceStatus(summary?.workspace_status) ??
    asWorkspaceStatus(overview?.current_status) ??
    asWorkspaceStatus(workspace.status)
  const step =
    summary?.current_step_type ??
    overview?.current_step ??
    workspace.step_progression?.current_step_type ??
    null
  const stepStatus =
    typeof workspace.step_progression?.steps === 'object' &&
    Array.isArray(workspace.step_progression.steps) &&
    workspace.step_progression.steps[0] &&
    typeof workspace.step_progression.steps[0] === 'object' &&
    workspace.step_progression.steps[0] !== null &&
    'status' in workspace.step_progression.steps[0]
      ? String(
          (workspace.step_progression.steps[0] as { status?: unknown }).status ??
            '',
        )
      : null
  const title = caseDisplayTitle({
    title: workspace.title ?? summary?.title,
    issue_summary: overview?.issue ?? workspace.initial_question,
  })
  const caseNumber = workspace.case_number ?? null
  const displayCaseNumber =
    caseNumber || `GH-${workspace.case_uuid.slice(0, 8).toUpperCase()}`
  const lastActivity = overview?.last_activity_at ?? workspace.updated_at
  const isTerminal = status ? isTerminalWorkspaceStatus(status) : false
  const caseNumberMutation = useMutation({
    mutationFn: (value: string | null) =>
      updateCaseNumber(workspace.case_uuid, { case_number: value }),
    onSuccess: () => {
      setEditingCaseNumber(false)
      void queryClient.invalidateQueries({
        queryKey: workspaceKeys.detail(workspace.case_uuid),
      })
      void queryClient.invalidateQueries({ queryKey: savedCaseKeys.all })
    },
  })

  useEffect(() => {
    if (!editingCaseNumber) setCaseNumberInput(caseNumber ?? '')
  }, [caseNumber, editingCaseNumber])

  async function handleCopyUuid() {
    try {
      await navigator.clipboard.writeText(workspace.case_uuid)
      setCopyMessage(compact ? 'Case ID copied' : 'Case UUID copied')
    } catch {
      setCopyMessage('Unable to copy UUID')
    }
  }

  return (
    <header className={styles.header} aria-labelledby="case-workspace-heading">
      <div className={styles.identity}>
        <div className={styles.titleRow}>
          <h1
            id="case-workspace-heading"
            className={styles.title}
            tabIndex={-1}
          >
            {title}
          </h1>
          {status ? <WorkspaceStatusBadge status={status} /> : null}
        </div>

        <dl className={styles.meta}>
          <div className={styles.metaItem}>
            <dt>Case ID</dt>
            <dd>
              {editingCaseNumber ? (
                <form
                  className={styles.editRow}
                  onSubmit={(event) => {
                    event.preventDefault()
                    caseNumberMutation.mutate(caseNumberInput.trim() || null)
                  }}
                >
                  <label className={styles.srOnly} htmlFor="case-number-input">
                    Union case ID
                  </label>
                  <input
                    id="case-number-input"
                    maxLength={120}
                    value={caseNumberInput}
                    onChange={(event) => setCaseNumberInput(event.target.value)}
                    disabled={caseNumberMutation.isPending}
                    autoFocus
                  />
                  <button
                    type="submit"
                    className={styles.copyButton}
                    disabled={caseNumberMutation.isPending}
                  >
                    {caseNumberMutation.isPending ? 'Saving…' : 'Save'}
                  </button>
                  <button
                    type="button"
                    className={styles.copyButton}
                    onClick={() => {
                      setCaseNumberInput(caseNumber ?? '')
                      setEditingCaseNumber(false)
                      caseNumberMutation.reset()
                    }}
                  >
                    Cancel
                  </button>
                </form>
              ) : (
                <div className={styles.uuidRow}>
                  <span>{displayCaseNumber}</span>
                  <button
                    type="button"
                    className={styles.copyButton}
                    onClick={() => setEditingCaseNumber(true)}
                  >
                    Edit
                  </button>
                </div>
              )}
              {caseNumberMutation.isError ? (
                <p className={styles.copyStatus} role="alert">
                  Unable to save the Case ID.
                </p>
              ) : null}
            </dd>
          </div>
          <div className={styles.metaItem}>
            <dt>Internal UUID</dt>
            <dd>
              <div className={styles.uuidRow}>
                <code className={styles.uuid}>{workspace.case_uuid}</code>
                <button
                  type="button"
                  className={styles.copyButton}
                  onClick={() => {
                    void handleCopyUuid()
                  }}
                >
                  <Icon name="copy" />
                  Copy UUID
                </button>
                {copyMessage ? (
                  <p className={styles.copyStatus} role="status">
                    {copyMessage}
                  </p>
                ) : null}
              </div>
            </dd>
          </div>
          {!compact ? <div className={styles.metaItem}>
            <dt>Current step</dt>
            <dd>
              {formatStepType(
                step as 'step_1_initial' | 'step_2_appeal' | null,
              )}
              {stepStatus ? ` · ${stepStatus}` : ''}
            </dd>
          </div> : null}
          {lastActivity ? (
            <div className={styles.metaItem}>
              <dt>{compact ? 'Last updated' : 'Last activity'}</dt>
              <dd>
                <time dateTime={lastActivity}>
                  {formatDateTime(lastActivity)}
                </time>
              </dd>
            </div>
          ) : null}
        </dl>

        {isTerminal ? (
          <p className={styles.terminalNote} role="status">
            {compact
              ? `This case is ${status}. Reopen it from Cases to continue working.`
              : `This case is ${status}. Reopen it from Cases to continue working.`}
          </p>
        ) : null}
      </div>

      <div className={styles.actions}>
        <Link className={styles.backLink} to={casesListHref}>
          Back to Cases
        </Link>
        <button
          type="button"
          className={styles.deleteButton}
          onClick={() => setDeleteOpen(true)}
        >
          Delete Case
        </button>
      </div>
      <DeleteCaseDialog
        caseUuid={workspace.case_uuid}
        open={deleteOpen}
        onClose={() => setDeleteOpen(false)}
      />
    </header>
  )
}
