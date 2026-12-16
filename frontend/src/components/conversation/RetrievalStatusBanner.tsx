import type { RetrievalStatus } from '../../api/types/interactions'
import styles from './ConversationPanel.module.css'

type Props = {
  status: RetrievalStatus | null | undefined
  retrievalError?: boolean
  onRetry?: () => void
}

export function RetrievalStatusBanner({
  status,
  retrievalError,
  onRetry,
}: Props) {
  if (status === 'failed' || retrievalError) {
    return (
      <div
        className={`${styles.statusBanner} ${styles.statusFailed}`}
        role="alert"
      >
        <p>Unable to look up supporting authority.</p>
        {onRetry ? (
          <button
            type="button"
            className={styles.retryButton}
            onClick={onRetry}
          >
            Retry
          </button>
        ) : null}
      </div>
    )
  }

  if (status === 'empty') {
    return (
      <p
        className={`${styles.statusBanner} ${styles.statusEmpty}`}
        role="status"
      >
        No supporting authority was found for this answer.
      </p>
    )
  }

  return null
}
