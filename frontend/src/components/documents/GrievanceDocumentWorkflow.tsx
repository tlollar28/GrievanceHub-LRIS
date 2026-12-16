import { useDocumentWindow } from './useDocumentWindow'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import { fetchGrievanceArtifactPdf } from '../../api/grievances'
import type { TemporaryGrievanceDraft } from '../../api/types/grievances'
import { formatDateTime } from '../../utils/formatDate'
import { useGenerateGrievanceMutation } from '../../features/cases/useGenerateGrievanceMutation'
import { useSaveGrievanceMutation } from '../../features/cases/useSaveGrievanceMutation'
import { validateTemporaryDraft } from '../../features/grievance/draftValidation'
import { getTemplateFields } from '../../features/grievance/templateFields'
import { DocumentActionDialog } from './DocumentActionDialog'
import { DocumentPreviewWindow } from './DocumentPreviewWindow'
import { OfficialGrievanceDocument } from './OfficialGrievanceDocument'
import styles from './DocumentPreviewWindow.module.css'
import {
  openDocumentPreviewWindow,
  printArtifactPdf,
} from './documentWindow'

type ConfirmMode = 'save' | 'save_and_print' | 'discard' | null

type Props = {
  caseUuid: string
  savedBy?: string | null
  disabled?: boolean
  autoOpen?: boolean
  className?: string
  onAutoOpenHandled?: () => void
}

function idempotencyKey(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `grievance-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

export function GrievanceDocumentWorkflow(props: Props) {
  // Cached route navigation can retain this component. Keep all review state,
  // including confirmed operation keys, in a case-bound instance.
  return <CaseGrievanceDocumentWorkflow key={props.caseUuid} {...props} />
}

function CaseGrievanceDocumentWorkflow({
  caseUuid,
  savedBy,
  disabled = false,
  autoOpen = false,
  className,
  onAutoOpenHandled,
}: Props) {
  const generate = useGenerateGrievanceMutation()
  const save = useSaveGrievanceMutation()
  const [draft, setDraft] = useState<TemporaryGrievanceDraft | null>(null)
  const [launchError, setLaunchError] = useState<string | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [status, setStatus] = useState<string | null>(null)
  const [lastSavedAt, setLastSavedAt] = useState<string | null>(null)
  const [confirmMode, setConfirmMode] = useState<ConfirmMode>(null)
  const saveKeyRef = useRef<string | null>(null)
  const confirmedPayloadRef = useRef<string | null>(null)
  const autoAttemptedRef = useRef(false)
  const windowSession = useDocumentWindow(!!draft, () => setConfirmMode('save'))
  const { previewWindow, setPreviewWindow, previewWindowRef, generationIdRef } = windowSession
  const validation = useMemo(
    () => (draft ? validateTemporaryDraft(draft) : null),
    [draft],
  )

  function closePreview() {
    generationIdRef.current += 1
    previewWindowRef.current?.close()
    previewWindowRef.current = null
    setPreviewWindow(null)
    setDraft(null)
    setPreviewError(null)
    setStatus(null)
    setConfirmMode(null)
    saveKeyRef.current = null
    confirmedPayloadRef.current = null
    generate.reset()
    save.reset()
  }

  async function beginGeneration() {
    if (disabled || generate.isPending) return
    if (draft && previewWindowRef.current && !previewWindowRef.current.closed && !previewError) {
      previewWindowRef.current.focus()
      return
    }
    if (!windowSession.acquire('generate')) return
    const generationId = ++generationIdRef.current
    previewWindowRef.current?.close()
    const child = openDocumentPreviewWindow('Grievance')
    if (!child) {
      windowSession.release('generate')
      setLaunchError(
        'The Grievance preview window was blocked. Allow popups for this application and try again.',
      )
      return
    }

    setLaunchError(null)
    setPreviewError(null)
    setDraft(null)
    setStatus(null)
    setConfirmMode(null)
    confirmedPayloadRef.current = null
    saveKeyRef.current = null
    setPreviewWindow(child)
    previewWindowRef.current = child
    try {
      const result = await generate.mutateAsync({ caseUuid })
      if (generationIdRef.current !== generationId || child.closed) return
      if (result.prerequisitesNotMet) {
        throw new Error(
          result.response.message ||
            'Generate Grievance prerequisites are not met.',
        )
      }
      if (result.unsupportedTemplateId || !result.draft) {
        throw new Error(
          'Only official Step 1 and Step 2 grievance generation is supported.',
        )
      }

      const fields = getTemplateFields(result.draft.template_id)
      const fieldValues = { ...result.draft.field_values }
      for (const field of fields) {
        fieldValues[field.id] ??= ''
      }
      setDraft({
        ...result.draft,
        field_values: fieldValues,
        generated_field_values: { ...fieldValues },
      })
      child.focus()
    } catch (error) {
      if (generationIdRef.current !== generationId) return
      setPreviewError(
        errorMessage(error, 'Unable to generate the Grievance preview.'),
      )
    } finally {
      windowSession.release('generate')
    }
  }

  useEffect(() => {
    if (!autoOpen || autoAttemptedRef.current) return
    autoAttemptedRef.current = true
    const pending = beginGeneration()
    const generationId = generationIdRef.current
    void pending.finally(() => {
      if (generationIdRef.current === generationId) onAutoOpenHandled?.()
    })
    // This is a one-shot command from the canonical case workspace.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoOpen, caseUuid])

  function changeField(fieldId: string, value: string) {
    setStatus('Unsaved edits')
    setPreviewError(null)
    setDraft((current) => {
      if (!current) return current
      const generated = current.generated_field_values[fieldId] ?? ''
      const overrides = new Set(current.steward_override_field_ids)
      if (value === generated) overrides.delete(fieldId)
      else overrides.add(fieldId)
      return {
        ...current,
        field_values: { ...current.field_values, [fieldId]: value },
        steward_override_field_ids: Array.from(overrides),
      }
    })
  }

  async function confirmAction() {
    if (!confirmMode || save.isPending) return
    if (confirmMode === 'discard') {
      closePreview()
      return
    }
    if (!draft || !validation) return

    const generationId = generationIdRef.current
    const isCurrent = () => generationIdRef.current === generationId &&
      previewWindowRef.current === previewWindow && !!previewWindow && !previewWindow.closed
    if (!isCurrent() || !windowSession.acquire('save')) return
    const mode = confirmMode
    setStatus(null)
    setPreviewError(null)
    try {
      const payload = {
          template_id: draft.template_id,
          template_version: draft.template_version,
          grievance_step: draft.step_type ?? undefined,
          field_values: draft.field_values,
          steward_override_field_ids: [...draft.steward_override_field_ids].sort(),
          missing_required_field_ids: validation.missingRequiredFieldIds,
          validation_status: validation.clientDraftStatus,
          draft_status: validation.clientDraftStatus,
          saved_by: savedBy ?? undefined,
      }
      const confirmedPayload = JSON.stringify(payload)
      if (confirmedPayloadRef.current !== confirmedPayload || !saveKeyRef.current) {
        saveKeyRef.current = idempotencyKey()
        confirmedPayloadRef.current = confirmedPayload
      }
      const result = await save.mutateAsync({
        caseUuid,
        body: { ...payload, prepare_pdf: mode === 'save_and_print', idempotency_key: saveKeyRef.current },
      })
      if (!isCurrent()) return
      setConfirmMode(null)
      setLastSavedAt(result.artifact?.saved_at ?? null)
      const version = result.artifact?.version_label ?? 'Official document'
      const outcome = result.reused_artifact || result.status === 'idempotent_replay' ? 'already saved' : 'saved'
      const printOutcome = mode === 'save_and_print'
        ? result.print_ready ? ' PDF ready for printing.' : ' PDF unavailable. Choose Save and Print to retry.'
        : ''
      setStatus(`${version} ${outcome}.${printOutcome}`)

      if (
        mode === 'save_and_print' &&
        result.print_ready &&
        result.artifact?.artifact_uuid &&
        previewWindow &&
        !previewWindow.closed
      ) {
        try {
          const pdf = await fetchGrievanceArtifactPdf(
            caseUuid,
            result.artifact.artifact_uuid,
          )
          if (!isCurrent()) return
          await printArtifactPdf(previewWindow, pdf.blob)
        } catch {
          if (!isCurrent()) return
          setStatus(`${version} saved. The PDF could not be opened. Choose Save and Print to retry.`)
        }
      }
    } catch (error) {
      if (!isCurrent()) return
      setConfirmMode(null)
      setPreviewError(errorMessage(error, 'Unable to save the Grievance.'))
    } finally {
      windowSession.release('save')
    }
  }

  const dialog =
    confirmMode === 'save' ? (
      <DocumentActionDialog
        open
        title="Save this Grievance?"
        description="This will save the current grievance, including your edits, to this case."
        confirmLabel="Save"
        busyLabel="Saving…"
        busy={save.isPending}
        onDismiss={() => setConfirmMode(null)}
        onConfirm={() => void confirmAction()}
      />
    ) : confirmMode === 'save_and_print' ? (
      <DocumentActionDialog
        open
        title="Save and print this Grievance?"
        description="The grievance, including your edits, will be saved to this case and the official printable document will be prepared for printing."
        confirmLabel="Save and Print"
        busyLabel="Saving and preparing…"
        busy={save.isPending}
        onDismiss={() => setConfirmMode(null)}
        onConfirm={() => void confirmAction()}
      />
    ) : confirmMode === 'discard' ? (
      <DocumentActionDialog
        open
        title="Discard this Grievance?"
        description="Any unsaved generated grievance and unsaved edits will be discarded. The case itself will remain unchanged."
        confirmLabel="Discard Grievance"
        busyLabel="Discarding…"
        destructive
        busy={false}
        onDismiss={() => setConfirmMode(null)}
        onConfirm={() => void confirmAction()}
      />
    ) : null

  return (
    <>
      <button
        type="button"
        className={className}
        disabled={disabled || generate.isPending}
        aria-haspopup="dialog"
        onClick={() => void beginGeneration()}
      >
        Generate Grievance
      </button>
      {launchError ? (
        <p className={styles.triggerError} role="alert">
          {launchError}
        </p>
      ) : null}
      <DocumentPreviewWindow
        previewWindow={previewWindow}
        kind="Grievance"
        loading={generate.isPending && !draft}
        error={previewError}
        status={
          [status, lastSavedAt ? `Last saved ${formatDateTime(lastSavedAt)}` : null]
            .filter(Boolean)
            .join(' · ')
        }
        document={
          draft ? (
            <OfficialGrievanceDocument
              draft={draft}
              busy={save.isPending}
              onChangeField={changeField}
            />
          ) : null
        }
        actions={
          <>
            <button
              type="button"
              className={styles.primaryButton}
              disabled={save.isPending || !draft}
              onClick={() => setConfirmMode('save')}
            >
              Save
            </button>
            <button
              type="button"
              className={styles.primaryButton}
              disabled={save.isPending || !draft}
              onClick={() => setConfirmMode('save_and_print')}
            >
              Save and Print
            </button>
            <button
              type="button"
              disabled={save.isPending}
              onClick={() => setConfirmMode('discard')}
            >
              Cancel
            </button>
          </>
        }
        dialog={dialog}
      />
    </>
  )
}
