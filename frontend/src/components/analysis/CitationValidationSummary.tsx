import type { CitationValidation } from '../../api/types/reports'
import styles from './AnalysisReportView.module.css'

type Props = {
  validation: CitationValidation | null | undefined
}

export function CitationValidationSummary({ validation }: Props) {
  if (!validation) {
    return null
  }

  const status = validation.status?.trim().toLowerCase()
  if (status !== 'needs review') {
    return null
  }

  const notes = validation.notes?.filter((n) => n.trim().length > 0) ?? []
  const stewardNotes = notes.filter(
    (note) =>
      !/status:\s*passed/i.test(note) &&
      !/evidence items checked/i.test(note) &&
      !/direct quotes found/i.test(note),
  )

  return (
    <section
      className={`${styles.block} ${styles.warningBlock}`}
      aria-label="Citation check"
    >
      <p className={styles.kindLabel}>Warning or limitation</p>
      <h3 className={styles.blockHeading}>Citation check</h3>
      <p>
        One or more displayed quotations could not be fully matched to the
        retrieved source passages. Verify citations against the source
        documents before use.
      </p>
      {stewardNotes.length > 0 ? (
        <ul className={styles.list}>
          {stewardNotes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      ) : null}
    </section>
  )
}
