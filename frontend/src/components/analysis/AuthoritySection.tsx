import { useRef, useState } from 'react'
import type { AuthorityReportItem } from '../../api/types/reports'
import type { InteractionCitation } from '../../api/types/interactions'
import { SourceDetails } from '../conversation/SourceDetails'
import styles from './AnalysisReportView.module.css'

type Props = {
  heading: string
  items: AuthorityReportItem[] | undefined
  headingLevel?: 'h3' | 'h4'
  showQuotes?: boolean
}

function authorityItemToCitation(
  item: AuthorityReportItem,
): InteractionCitation {
  const citation = item.citation
  return {
    document_type: citation?.document_type || String(item.document_type || ''),
    document_name: citation?.document_name || String(item.document_name || ''),
    article_or_section: item.article_or_section,
    page: citation?.page ?? null,
    quote: item.direct_quote,
    grounded: true,
    grounding_provenance: 'saved_report_authority',
    source_id: citation?.source_id,
    source_document_id: citation?.source_document_id,
    source_chunk_id: citation?.source_chunk_id,
    authority_role:
      citation?.authority_role || item.role_title || item.role || undefined,
  }
}

function citationLabel(item: AuthorityReportItem): string | null {
  const citation = item.citation
  const parts: string[] = []
  const docType = citation?.document_type?.trim()
  const name = citation?.document_name?.trim()
  const section = item.article_or_section?.trim()
  if (docType) parts.push(docType)
  if (name) parts.push(name)
  if (section) parts.push(section)
  if (citation?.page != null) parts.push(`p. ${citation.page}`)
  return parts.length > 0 ? parts.join(' · ') : null
}

export function AuthoritySection({
  heading,
  items,
  headingLevel = 'h3',
  showQuotes = true,
}: Props) {
  const [selectedIndex, setSelectedIndex] = useState<number | null>(null)
  const chipRefs = useRef<Array<HTMLButtonElement | null>>([])

  if (!items || items.length === 0) {
    return null
  }

  const HeadingTag = headingLevel
  const selected =
    selectedIndex != null ? items[selectedIndex] : undefined

  return (
    <section className={styles.block} aria-label={heading}>
      <p className={styles.kindLabel}>Citation reference · authority</p>
      <HeadingTag className={styles.blockHeading}>{heading}</HeadingTag>
      <div>
        {items.map((item, index) => {
          const role =
            item.role_title?.trim() ||
            item.role?.trim() ||
            'Authority'
          const quote = item.direct_quote?.trim()
          const why = item.why_relevant?.trim()
          const label = citationLabel(item)
          const key = `${heading}-${index}-${label ?? item.issue ?? 'item'}`

          return (
            <article key={key} className={styles.authorityItem}>
              <p className={styles.roleLabel}>{role}</p>
              {item.issue?.trim() ? <p>{item.issue.trim()}</p> : null}
              {why ? <p>{why}</p> : null}
              {quote && showQuotes ? (
                <blockquote className={styles.quote}>{quote}</blockquote>
              ) : null}
              {label ? (
                <p className={styles.citationRef}>
                  <span className={styles.kindLabel}>Citation reference</span>
                  {' — '}
                  <button
                    ref={(node) => {
                      chipRefs.current[index] = node
                    }}
                    type="button"
                    className={styles.citationButton}
                    aria-pressed={selectedIndex === index}
                    onClick={() =>
                      setSelectedIndex(selectedIndex === index ? null : index)
                    }
                  >
                    {label}
                  </button>
                </p>
              ) : null}
            </article>
          )
        })}
      </div>
      <SourceDetails
        citation={selected ? authorityItemToCitation(selected) : null}
        anchor={
          selectedIndex != null ? chipRefs.current[selectedIndex] ?? null : null
        }
        onClose={() => setSelectedIndex(null)}
      />
    </section>
  )
}
