import { useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import type { CaseWorkspace } from '../../api/types/workspace'
import type { LifecycleActionAvailability } from '../../api/types/steward.generated'
import { OUTCOME_TYPE_VALUES } from '../../api/types/workflow'
import {
  useArchiveCaseMutation, useCloseCaseMutation, useRecordOutcomeMutation,
  useReopenCaseMutation, useSettleCaseMutation,
} from '../../features/cases/useCaseLifecycleMutations'
import { useModalDialogFocus } from '../useModalDialogFocus'
import styles from './CaseLifecycleControls.module.css'

type Action = LifecycleActionAvailability['action']
const labels: Record<Action, string> = {
  outcome: 'Record outcome', appeal: 'Appeal to Step 2', close: 'Close case',
  settle: 'Settle case', archive: 'Archive case', reopen: 'Reopen case',
}

export function CaseLifecycleControls({ workspace }: { workspace: CaseWorkspace }) {
  const [action, setAction] = useState<Action | null>(null)
  const [notes, setNotes] = useState('')
  const [outcomeType, setOutcomeType] = useState('denied')
  const [message, setMessage] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const lock = useRef(false)
  const outcome = useRecordOutcomeMutation(workspace.case_uuid)
  const close = useCloseCaseMutation(workspace.case_uuid)
  const settle = useSettleCaseMutation(workspace.case_uuid)
  const archive = useArchiveCaseMutation(workspace.case_uuid)
  const reopen = useReopenCaseMutation(workspace.case_uuid)
  const dialogRef = useModalDialogFocus<HTMLDivElement>({ open: !!action, onClose: () => setAction(null), escapeDisabled: busy })
  const availability = workspace.lifecycle_actions ?? []
  const selected = availability.find((item) => item.action === action)

  async function confirm() {
    if (!action || !selected?.available || lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const step = workspace.workspace_summary.current_step_type ?? undefined
      if (action === 'outcome' || action === 'appeal') {
        await outcome.mutateAsync({ step_type: step, outcome_type: outcomeType,
          decision_summary: notes.trim() || null, appeal_to_next_step: action === 'appeal' })
      } else if (action === 'close') {
        await close.mutateAsync({ outcome: notes.trim(), resolution_type: outcomeType })
      } else if (action === 'settle') {
        await settle.mutateAsync({ settlement_notes: notes.trim() || null })
      } else if (action === 'archive') {
        await archive.mutateAsync({ status: 'archived', reason: notes.trim() || null })
      } else {
        await reopen.mutateAsync({ reason: notes.trim() || null, source: 'manual_ui' })
      }
      setMessage(`${labels[action]} completed. The case record has been refreshed.`)
      setAction(null)
      setNotes('')
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The action could not be completed. Review the refreshed case and try again.')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return <section className={styles.controls} aria-label="Case lifecycle">
    <h2>Decisions and lifecycle</h2>
    <p>Current step: {workspace.workspace_summary.current_step_type === 'step_2_appeal' ? 'Step 2' :
      workspace.workspace_summary.current_step_type === 'step_1_initial' ? 'Step 1' : 'Historical or uninitialized'}</p>
    <div className={styles.buttons}>
      {availability.map((item) => <button key={item.action} type="button"
        disabled={!item.available || busy} title={item.reason}
        onClick={() => { setAction(item.action); setError(''); setMessage('') }}>
        {labels[item.action]}
      </button>)}
    </div>
    {!availability.length && <p role="status">Lifecycle actions unavailable. Refresh the case to retrieve current preconditions.</p>}
    {message && <p role="status">{message}</p>}
    {action && <div className={styles.overlay}>
      <div ref={dialogRef} className={styles.dialog} role="dialog" aria-modal="true"
        aria-labelledby="lifecycle-title" aria-describedby="lifecycle-description" tabIndex={-1}>
      <form onSubmit={(event) => { event.preventDefault(); void confirm() }}>
        <h2 id="lifecycle-title">{labels[action]}</h2>
        <p id="lifecycle-description">This records your decision on this case. Existing documents and history are retained.</p>
        {['outcome', 'appeal', 'close'].includes(action) && <label>Outcome
          <select value={outcomeType} disabled={busy} onChange={(event) => setOutcomeType(event.target.value)}>
            {OUTCOME_TYPE_VALUES.map((value) => <option key={value} value={value}>{value.replaceAll('_', ' ')}</option>)}
          </select>
        </label>}
        <label>Decision notes{action === 'close' ? ' (required)' : ''}
          <textarea value={notes} required={action === 'close'} disabled={busy}
            onChange={(event) => setNotes(event.target.value)} />
        </label>
        {!selected?.available && <p role="alert">{selected?.reason ?? 'The case state changed. Close this dialog and refresh.'}</p>}
        {error && <p role="alert">{error}</p>}
        <div className={styles.buttons}>
          <button type="button" disabled={busy} onClick={() => setAction(null)}>Cancel</button>
          <button type="submit" disabled={busy || !selected?.available || (action === 'close' && !notes.trim())}>
            {busy ? 'Saving decision…' : `Confirm ${labels[action].toLowerCase()}`}
          </button>
        </div>
      </form>
      </div>
    </div>}
  </section>
}
