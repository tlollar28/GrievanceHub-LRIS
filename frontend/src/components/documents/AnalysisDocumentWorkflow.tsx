import { useDocumentWindow } from './useDocumentWindow'
import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../../api/client'
import type { AnalysisPreviewPayload } from '../../api/types/reports'
import { fetchArtifactPdf } from '../../api/reports'
import { formatDateTime } from '../../utils/formatDate'
import { useGenerateAnalysisMutation } from '../../features/cases/useGenerateAnalysisMutation'
import { useSaveAnalysisMutation } from '../../features/cases/useSaveAnalysisMutation'
import { AnalysisReportView } from '../analysis/AnalysisReportView'
import {
  isInsufficientAnalysisPreview,
  unwrapAnalysisReportData,
} from '../analysis/analysisPreview'
import { InsufficientAnalysisView } from '../analysis/InsufficientAnalysisView'
import { DocumentActionDialog } from './DocumentActionDialog'
import { DocumentPreviewWindow } from './DocumentPreviewWindow'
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
    : `analysis-${Date.now()}-${Math.random().toString(36).slice(2)}`
}

function errorMessage(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

export function AnalysisDocumentWorkflow(props: Props) {
  // Cached route navigation can retain this component. Keep all review state,
  // including confirmed operation keys, in a case-bound instance.
  return <CaseAnalysisDocumentWorkflow key={props.caseUuid} {...props} />
}

function CaseAnalysisDocumentWorkflow({
  caseUuid,
  savedBy,
  disabled = false,
  autoOpen = false,
  className,
  onAutoOpenHandled,
}: Props) {
  const generate = useGenerateAnalysisMutation()
  const save = useSaveAnalysisMutation()
  const [preview, setPreview] = useState<AnalysisPreviewPayload | null>(null)
  const [launchError, setLaunchError] = useState<string | null>(null)
  const [previewError, setPreviewError] = useState<string | null>(null)
  const [status, setStatus] = useState<string | null>(null)
  const [lastSavedAt, setLastSavedAt] = useState<string | null>(null)
  const [confirmMode, setConfirmMode] = useState<ConfirmMode>(null)
  const saveKeyRef = useRef<string | null>(null)
  const autoAttemptedRef = useRef(false)
  const windowSession = useDocumentWindow(!!preview, () => setConfirmMode('save'))
  const { previewWindow, setPreviewWindow, previewWindowRef, generationIdRef } = windowSession

  function closePreview() {
    generationIdRef.current += 1
    previewWindowRef.current?.close()
    previewWindowRef.current = null
    setPreviewWindow(null)
    setPreview(null)
    setPreviewError(null)
    setStatus(null)
    setConfirmMode(null)
    saveKeyRef.current = null
    generate.reset()
    save.reset()
  }

  async function beginGeneration() {
    if (disabled || generate.isPending) return
    if (preview && previewWindowRef.current && !previewWindowRef.current.closed && !previewError) {
      previewWindowRef.current.focus()
      return
    }
    if (!windowSession.acquire('generate')) return
    generationIdRef.current += 1
    const generationId = generationIdRef.current
    if (previewWindowRef.current && !previewWindowRef.current.closed) {
      previewWindowRef.current.close()
    }
    generate.reset()
    const child = openDocumentPreviewWindow('Analysis Report')
    if (!child) {
      windowSession.release('generate')
      setLaunchError(
        'The Analysis preview window was blocked. Allow popups for this application and try again.',
      )
      return
    }

    setLaunchError(null)
    setPreviewError(null)
    setPreview(null)
    setStatus(null)
    setConfirmMode(null)
    saveKeyRef.current = idempotencyKey()
    setPreviewWindow(child)
    previewWindowRef.current = child
    try {
      const result = await generate.mutateAsync({ caseUuid })
      if (generationIdRef.current !== generationId || child.closed) return
      setPreview(result.preview)
      child.focus()
    } catch (error) {
      if (generationIdRef.current !== generationId) return
      setPreviewError(
        errorMessage(error, 'Unable to generate the Analysis Report preview.'),
      )
    } finally {
      windowSession.release('generate')
      if (generationIdRef.current === generationId) {
        generate.reset()
      }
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
    // This is a one-shot command from case conversion.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoOpen, caseUuid])

  async function confirmAction() {
    if (!confirmMode || save.isPending) return
    if (confirmMode === 'discard') {
      closePreview()
      return
    }
    if (isInsufficientAnalysisPreview(preview) || !preview) return

    const generationId = generationIdRef.current
    const isCurrent = () => generationIdRef.current === generationId &&
      previewWindowRef.current === previewWindow && !!previewWindow && !previewWindow.closed
    if (!isCurrent() || !windowSession.acquire('save')) return
    const mode = confirmMode
    setStatus(null)
    setPreviewError(null)
    try {
      const result = await save.mutateAsync({
        caseUuid,
        body: {
          preview,
          prepare_pdf: mode === 'save_and_print',
          idempotency_key: saveKeyRef.current ?? (saveKeyRef.current = idempotencyKey()),
          saved_by: savedBy ?? undefined,
        },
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
          const pdf = await fetchArtifactPdf(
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
      setPreviewError(
        errorMessage(error, 'Unable to save the Analysis Report.'),
      )
    } finally {
      windowSession.release('save')
    }
  }

  const report = unwrapAnalysisReportData(preview?.report_data)
  const insufficient = isInsufficientAnalysisPreview(preview)
  const dialog =
    confirmMode === 'save' && !insufficient ? (
      <DocumentActionDialog
        open
        title="Save this Analysis Report?"
        description="This will save the current Analysis Report to this case."
        confirmLabel="Save"
        busyLabel="Saving…"
        busy={save.isPending}
        onDismiss={() => setConfirmMode(null)}
        onConfirm={() => void confirmAction()}
      />
    ) : confirmMode === 'save_and_print' && !insufficient ? (
      <DocumentActionDialog
        open
        title="Save and print this Analysis Report?"
        description="The report will be saved to this case and prepared for printing."
        confirmLabel="Save and Print"
        busyLabel="Saving and preparing…"
        busy={save.isPending}
        onDismiss={() => setConfirmMode(null)}
        onConfirm={() => void confirmAction()}
      />
    ) : confirmMode === 'discard' && !insufficient ? (
      <DocumentActionDialog
        open
        title="Discard this Analysis Report?"
        description="Any unsaved Analysis Report preview will be discarded. The case itself will remain unchanged."
        confirmLabel="Discard Analysis"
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
        Generate Analysis Report
      </button>
      {launchError ? (
        <p className={styles.triggerError} role="alert">
          {launchError}
        </p>
      ) : null}
      <DocumentPreviewWindow
        previewWindow={previewWindow}
        kind="Analysis Report"
        loading={generate.isPending && !preview}
        error={previewError}
        status={
          [status, lastSavedAt ? `Last saved ${formatDateTime(lastSavedAt)}` : null]
            .filter(Boolean)
            .join(' · ')
        }
        actionDescription={
          insufficient
            ? 'A valid Analysis Report has not been generated. Return to the case to add information, then generate again.'
            : undefined
        }
        document={
          insufficient ? (
            <InsufficientAnalysisView
              insufficiency={preview?.steward_insufficiency}
              fallbackMessage={preview?.steward_message}
            />
          ) : report ? (
            <AnalysisReportView
              report={report}
              mode="temporary"
              suggestedVersionNumber={
                preview?.suggested_version_number_if_saved ?? null
              }
            />
          ) : null
        }
        actions={
          insufficient ? (
            <button type="button" onClick={closePreview}>
              Return to Case
            </button>
          ) : (
            <>
              {previewError && (
                <button type="button" onClick={() => void beginGeneration()}>Generate again</button>
              )}
              <button
                type="button"
                className={styles.primaryButton}
                disabled={save.isPending || !report}
                onClick={() => setConfirmMode('save')}
              >
                Save
              </button>
              <button
                type="button"
                className={styles.primaryButton}
                disabled={save.isPending || !report}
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
          )
        }
        dialog={dialog}
      />
    </>
  )
}
