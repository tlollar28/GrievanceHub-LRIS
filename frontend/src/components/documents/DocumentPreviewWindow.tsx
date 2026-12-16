import { useEffect, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import styles from './DocumentPreviewWindow.module.css'
import type { PreviewKind } from './documentWindow'

type Props = {
  previewWindow: Window | null
  kind: PreviewKind
  loading: boolean
  error: string | null
  status: string | null
  document: ReactNode
  actions: ReactNode
  dialog?: ReactNode
  actionDescription?: string
}

function copyApplicationStyles(previewWindow: Window) {
  const target = previewWindow.document.head
  for (const node of document.head.querySelectorAll('style, link[rel="stylesheet"]')) {
    target.append(node.cloneNode(true))
  }
}

export function DocumentPreviewWindow({
  previewWindow,
  kind,
  loading,
  error,
  status,
  document: printableDocument,
  actions,
  dialog,
  actionDescription,
}: Props) {
  const root =
    previewWindow?.document.getElementById('document-preview-root') ?? null

  useEffect(() => {
    if (!previewWindow || !root) return
    copyApplicationStyles(previewWindow)
    previewWindow.document.body.className = styles.previewBody
    previewWindow.document.title = `${kind} preview`
  }, [kind, previewWindow, root])

  if (!previewWindow || !root || previewWindow.closed) return null

  return createPortal(
    <main className={styles.previewShell}>
      <header className={styles.previewHeader}>
        <p>GrievanceHub document review</p>
        <h1>{kind}</h1>
      </header>
      {loading ? (
        <section className={styles.loading} role="status" aria-busy="true">
          <span className={styles.spinner} aria-hidden="true" />
          Generating {kind.toLowerCase()}…
        </section>
      ) : null}
      {error ? (
        <div className={styles.error} role="alert">
          {error}
        </div>
      ) : null}
      {!loading && (!error || printableDocument) ? (
        <>
          <article className={styles.documentFrame} aria-label={`${kind} document`}>
            {printableDocument}
          </article>
          <section className={styles.actionBar} aria-label={`${kind} actions`}>
            <p>
              {actionDescription ??
                'Review the document above. Saving creates one official case version.'}
            </p>
            <div className={styles.actionButtons}>{actions}</div>
            {status ? (
              <p className={styles.status} role="status">
                {status}
              </p>
            ) : null}
          </section>
        </>
      ) : null}
      {dialog}
    </main>,
    root,
  )
}
