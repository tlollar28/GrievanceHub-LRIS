import { useMemo } from 'react'
import type { TemporaryGrievanceDraft } from '../../api/types/grievances'
import {
  getTemplateFields,
  stepTypeLabel,
  templateDisplayName,
  type TemplateFieldMeta,
} from '../../features/grievance/templateFields'
import styles from './OfficialGrievanceDocument.module.css'

type Props = {
  draft: TemporaryGrievanceDraft
  busy: boolean
  onChangeField: (fieldId: string, value: string) => void
}

export function OfficialGrievanceDocument({
  draft,
  busy,
  onChangeField,
}: Props) {
  const fieldsByPage = useMemo(() => {
    const pages = new Map<number, TemplateFieldMeta[]>()
    for (const field of getTemplateFields(draft.template_id)) {
      const page = pages.get(field.page) ?? []
      page.push(field)
      pages.set(field.page, page)
    }
    return Array.from(pages.entries()).sort(([left], [right]) => left - right)
  }, [draft.template_id])

  return (
    <div className={styles.document}>
      {fieldsByPage.map(([pageNumber, fields]) => (
        <section
          key={pageNumber}
          className={styles.page}
          aria-label={`${templateDisplayName(draft.template_id)} page ${pageNumber}`}
        >
          <header className={styles.formHeader}>
            <div>
              <p className={styles.organization}>NPMHU official grievance document</p>
              <h2>{templateDisplayName(draft.template_id)}</h2>
            </div>
            <div className={styles.formMeta}>
              <span>{stepTypeLabel(draft.step_type)}</span>
              <span>Page {pageNumber}</span>
            </div>
          </header>
          <p className={styles.editNotice}>
            Review and edit values directly in the official document. Blank
            fields remain intentionally unknown.
          </p>
          <div className={styles.formGrid}>
            {fields.map((field) => {
              const inputId = `official-grievance-${pageNumber}-${field.id}`
              const value = draft.field_values[field.id] ?? ''
              return (
                <label
                  key={field.id}
                  className={`${styles.officialField} ${
                    field.multiline ? styles.wideField : ''
                  }`}
                  htmlFor={inputId}
                >
                  <span>
                    {field.label}
                    {field.required ? (
                      <span className={styles.required} aria-hidden="true">
                        {' '}
                        *
                      </span>
                    ) : null}
                  </span>
                  {field.multiline ? (
                    <textarea
                      id={inputId}
                      value={value}
                      disabled={busy}
                      aria-required={field.required}
                      aria-label={field.label}
                      onChange={(event) =>
                        onChangeField(field.id, event.target.value)
                      }
                    />
                  ) : (
                    <input
                      id={inputId}
                      type="text"
                      value={value}
                      disabled={busy}
                      aria-required={field.required}
                      aria-label={field.label}
                      onChange={(event) =>
                        onChangeField(field.id, event.target.value)
                      }
                    />
                  )}
                </label>
              )
            })}
          </div>
          <footer className={styles.formFooter}>
            <span>Official template field model</span>
            <span>Unknown facts are left blank</span>
          </footer>
        </section>
      ))}
    </div>
  )
}
