import { useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ConversationPanel } from '../components/conversation/ConversationPanel'
import { AnalysisDocumentWorkflow } from '../components/documents/AnalysisDocumentWorkflow'
import { GrievanceDocumentWorkflow } from '../components/documents/GrievanceDocumentWorkflow'
import { CaseResources } from '../components/workspace/CaseResources'
import { CaseLifecycleControls } from '../components/workspace/CaseLifecycleControls'
import type { CaseWorkspace } from '../api/types/workspace'
import type { SavedCaseWorkspaceStatus } from '../api/types/savedCases'
import { isTerminalWorkspaceStatus } from '../features/cases/savedCaseActions'
import styles from './CaseWorkspaceHomePage.module.css'

function supportedFactSummary(facts: Record<string, unknown> | null): string | null {
  if (!facts) return null
  for (const key of ['issue_summary', 'issue', 'summary', 'description']) {
    const value = facts[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return null
}

export function CaseWorkspaceHomePage({
  workspace,
}: {
  workspace: CaseWorkspace
}) {
  const [searchParams, setSearchParams] = useSearchParams()
  const [resourcesOpen, setResourcesOpen] = useState(
    searchParams.get('view') === 'resources',
  )
  const status = workspace.status as SavedCaseWorkspaceStatus | null | undefined
  const readOnly = status ? isTerminalWorkspaceStatus(status) : false
  const summary =
    workspace.case_overview?.issue?.trim() ||
    workspace.initial_question?.trim() ||
    supportedFactSummary(workspace.known_facts)

  function clearCommand(name: 'autoGenerate' | 'autoGenerateGrievance') {
    const next = new URLSearchParams(searchParams)
    next.delete(name)
    next.delete('view')
    setSearchParams(next, { replace: true })
  }

  return (
    <div className={styles.workspace}>
      <section className={styles.summary} aria-labelledby="case-summary-heading">
        <h2 id="case-summary-heading">Case Summary</h2>
        <p>
          {summary ||
            'No concise case summary is available yet. Continue the case conversation to develop the record.'}
        </p>
      </section>

      <section className={styles.actions} aria-label="Case actions">
        <AnalysisDocumentWorkflow
          caseUuid={workspace.case_uuid}
          savedBy={workspace.user_name}
          disabled={readOnly}
          autoOpen={searchParams.get('autoGenerate') === '1'}
          className={styles.primaryAction}
          onAutoOpenHandled={() => clearCommand('autoGenerate')}
        />
        <GrievanceDocumentWorkflow
          caseUuid={workspace.case_uuid}
          savedBy={workspace.user_name}
          disabled={readOnly}
          autoOpen={searchParams.get('autoGenerateGrievance') === '1'}
          className={styles.primaryAction}
          onAutoOpenHandled={() => clearCommand('autoGenerateGrievance')}
        />
        <button
          type="button"
          className={styles.secondaryAction}
          aria-expanded={resourcesOpen}
          aria-controls="case-resources-region"
          onClick={() => setResourcesOpen((open) => !open)}
        >
          Case Resources
        </button>
      </section>

      <CaseLifecycleControls key={workspace.case_uuid} workspace={workspace} />

      {resourcesOpen ? (
        <div id="case-resources-region" className={styles.activeView}>
            <CaseResources caseUuid={workspace.case_uuid} />
        </div>
      ) : null}

      <section className={styles.conversation} aria-label="Durable case conversation">
        <ConversationPanel
          key={workspace.case_uuid}
          caseUuid={workspace.case_uuid}
          caseTitle={workspace.title}
          caseStatus={workspace.status}
        />
      </section>
    </div>
  )
}
