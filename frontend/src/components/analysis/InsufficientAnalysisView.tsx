import type { StewardInsufficiency } from '../../api/types/reports'
import styles from './InsufficientAnalysisView.module.css'

type Props = {
  insufficiency?: StewardInsufficiency | null
  fallbackMessage?: string | null
}

function list(values: string[] | undefined): string[] {
  return (values ?? []).map((item) => item.trim()).filter(Boolean)
}

export function InsufficientAnalysisView({
  insufficiency,
  fallbackMessage,
}: Props) {
  const information = list(insufficiency?.information_still_needed)
  const evidence = list(insufficiency?.evidence_that_would_help)
  const authority = insufficiency?.authority_status?.trim()
  const summary =
    insufficiency?.summary?.trim() ||
    fallbackMessage?.trim() ||
    "There isn't enough information yet to generate a reliable Analysis Report."
  const nextSteps = insufficiency?.next_steps?.trim()
  const authorityOnly = Boolean(authority) && information.length === 0 && evidence.length === 0

  return (
    <article
      className={styles.review}
      aria-labelledby="insufficient-analysis-title"
    >
      <p className={styles.eyebrow}>Analysis Report</p>
      <h2 id="insufficient-analysis-title" className={styles.title}>
        {insufficiency?.heading?.trim() || 'More information needed'}
      </h2>
      <p className={styles.notice} role="status">
        Nothing has been saved to this case.
      </p>
      <p>{summary}</p>

      {information.length > 0 ? (
        <section aria-label="Please provide">
          <h3>Please provide</h3>
          <ul>
            {information.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      ) : null}

      {evidence.length > 0 ? (
        <section aria-label="Helpful evidence">
          <h3>Helpful evidence</h3>
          <ul>
            {evidence.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      ) : null}

      {authority && !authorityOnly ? <p>{authority}</p> : null}

      {nextSteps ? <p className={styles.next}>{nextSteps}</p> : null}
    </article>
  )
}
