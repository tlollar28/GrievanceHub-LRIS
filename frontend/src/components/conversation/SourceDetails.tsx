import { useEffect, useId, useRef } from 'react'
import { createPortal } from 'react-dom'
import type { InteractionCitation } from '../../api/types/interactions'
import { registerEscapeHandler } from '../../overlays/escapeStack'
import { computeFloatingPosition } from '../../overlays/floatingPosition'
import { IconButton } from '../ui/IconButton'
import styles from './SourceDetails.module.css'

type Props = {
  citation: InteractionCitation | null
  anchor: HTMLElement | null
  onClose: () => void
}

function optionalText(value: unknown): string | null {
  if (typeof value !== 'string') {
    return null
  }
  const trimmed = value.trim()
  return trimmed.length > 0 ? trimmed : null
}

function isNarrowViewport(targetWindow: Window | null): boolean {
  return (
    targetWindow !== null &&
    typeof targetWindow.matchMedia === 'function' &&
    targetWindow.matchMedia('(max-width: 40rem)').matches
  )
}

export function SourceDetails({ citation, anchor, onClose }: Props) {
  const headingId = useId()
  const panelRef = useRef<HTMLDivElement>(null)
  const closeRef = useRef<HTMLButtonElement>(null)
  const ownerDocument =
    anchor?.ownerDocument ?? (typeof document !== 'undefined' ? document : null)
  const ownerWindow = ownerDocument?.defaultView ?? null
  const narrow = isNarrowViewport(ownerWindow)

  useEffect(() => {
    if (!citation) return
    closeRef.current?.focus()
    const unregister = registerEscapeHandler(onClose)
    return unregister
  }, [citation, onClose])

  useEffect(() => {
    if (!citation || !panelRef.current) return
    if (narrow) return
    const trigger = anchor?.getBoundingClientRect()
    if (!trigger) return
    const next = computeFloatingPosition(
      trigger,
      {
        width: panelRef.current.offsetWidth || 360,
        height: panelRef.current.offsetHeight || 280,
      },
      {
        align: 'start',
        viewport: {
          width: ownerWindow?.innerWidth ?? 0,
          height: ownerWindow?.innerHeight ?? 0,
        },
      },
    )
    panelRef.current.style.top = `${next.top}px`
    panelRef.current.style.left = `${next.left}px`
  }, [citation, anchor, narrow, ownerWindow])

  if (!citation) return null

  const documentName = optionalText(citation.document_name)
  const documentType = optionalText(citation.document_type)
  const section = optionalText(citation.article_or_section)
  const quote = optionalText(citation.quote)
  const role = optionalText(
    typeof citation.authority_role === 'string'
      ? citation.authority_role
      : typeof citation.role === 'string'
        ? citation.role
        : null,
  )
  const page =
    typeof citation.page === 'number' && Number.isFinite(citation.page)
      ? citation.page
      : null
  const identity = [documentType, documentName].filter(Boolean).join(' · ')

  const panel = (
    <div
      className={styles.backdrop}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
    >
      <div
        ref={panelRef}
        className={`${styles.panel} ${narrow ? styles.drawer : styles.popover}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={headingId}
      >
        <header className={styles.header}>
          <h2 id={headingId} className={styles.heading}>
            Source Details
          </h2>
          <IconButton
            ref={closeRef}
            label="Close"
            icon="close"
            onClick={onClose}
          />
        </header>
        <div className={styles.body}>
          {identity ? (
            <div className={styles.block}>
              <p className={styles.label}>Source</p>
              <p className={styles.value}>{identity}</p>
            </div>
          ) : null}
          {documentType ? (
            <div className={styles.block}>
              <p className={styles.label}>Source type</p>
              <p className={styles.value}>{documentType}</p>
            </div>
          ) : null}
          {role ? (
            <div className={styles.block}>
              <p className={styles.label}>Authority role</p>
              <p className={styles.value}>{role}</p>
            </div>
          ) : null}
          {section ? (
            <div className={styles.block}>
              <p className={styles.label}>Article or section</p>
              <p className={styles.value}>{section}</p>
            </div>
          ) : null}
          {page !== null ? (
            <div className={styles.block}>
              <p className={styles.label}>Page</p>
              <p className={styles.value}>{page}</p>
            </div>
          ) : null}
          {quote ? (
            <div className={styles.block}>
              <p className={styles.label}>Excerpt</p>
              <blockquote className={styles.excerpt}>{quote}</blockquote>
            </div>
          ) : (
            <p className={styles.value}>No excerpt is available for this source.</p>
          )}
        </div>
      </div>
    </div>
  )

  if (!ownerDocument) return null
  if (typeof document !== 'undefined' && ownerDocument !== document) {
    return panel
  }
  return createPortal(panel, ownerDocument.body)
}
