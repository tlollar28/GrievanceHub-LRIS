import { caseAssetContentUrl } from '../../api/assets'
import { ApiError, getConfiguredApiBaseUrl } from '../../api/client'
import { formatFileSize } from '../../features/cases/assetValidation'
import { formatDateTime } from '../../utils/formatDate'
import { RelativeTimestamp } from '../ui/RelativeTimestamp'
import { useCaseArtifactsQuery } from '../../features/cases/useCaseArtifactsQuery'
import { useCaseAssetsQuery } from '../../features/cases/useCaseAssetsQuery'
import { useCaseHistoryQuery } from '../../features/cases/useCaseHistoryQuery'
import styles from './CaseResources.module.css'

type Props = {
  caseUuid: string
}

function formatDate(value: string | null | undefined): string {
  return formatDateTime(value)
}

function artifactLabel(type: string): string {
  return type === 'analysis_report'
    ? 'Analysis report'
    : type === 'grievance_form'
      ? 'Grievance'
      : 'Saved document'
}

export function CaseResources({ caseUuid }: Props) {
  const assets = useCaseAssetsQuery(caseUuid, { category: 'uploaded_document' })
  const artifacts = useCaseArtifactsQuery(caseUuid)
  const history = useCaseHistoryQuery(caseUuid, {
    order: 'newest_first',
    limit: 5,
  })

  const error = [assets, artifacts, history].find(
    (query) => query.isError && !query.data,
  )?.error
  const loading = [assets, artifacts, history].some(
    (query) => query.isLoading && !query.data,
  )

  return (
    <section className={styles.panel} aria-labelledby="case-resources-heading">
      <header>
        <h2 id="case-resources-heading">Case Resources</h2>
        <p>
          Uploaded material, saved work, and recent meaningful case activity.
        </p>
      </header>

      {loading ? <p role="status">Loading case resources…</p> : null}
      {error ? (
        <div className={styles.error} role="alert">
          <p>
            {error instanceof ApiError
              ? error.message
              : 'Unable to load case resources.'}
          </p>
          <button
            type="button"
            onClick={() => {
              void assets.refetch()
              void artifacts.refetch()
              void history.refetch()
            }}
          >
            Retry
          </button>
        </div>
      ) : null}

      {!loading && !error ? (
        <div className={styles.grid}>
          <section aria-labelledby="case-files-heading">
            <h3 id="case-files-heading">Uploaded material</h3>
            {(assets.data?.assets.length ?? 0) === 0 ? (
              <p className={styles.empty}>No uploaded material yet.</p>
            ) : (
              <ul className={styles.list}>
                {assets.data?.assets.map((asset) => (
                  <li key={asset.asset_uuid} className={styles.item}>
                    <div>
                      <strong>
                        {asset.original_filename?.trim() || 'Uploaded material'}
                      </strong>
                      <p>
                        {asset.mime_type || 'File'}
                        {asset.file_size != null
                          ? ` · ${formatFileSize(asset.file_size)}`
                          : ''}
                        {' · '}
                        {formatDate(asset.created_at)}
                      </p>
                    </div>
                    <a
                      href={caseAssetContentUrl(caseUuid, asset.asset_uuid)}
                      target="_blank"
                      rel="noreferrer"
                    >
                      Open
                    </a>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-labelledby="saved-work-heading">
            <h3 id="saved-work-heading">Saved work</h3>
            {(artifacts.data?.artifacts.length ?? 0) === 0 ? (
              <p className={styles.empty}>
                No saved Analysis reports or Grievances yet.
              </p>
            ) : (
              <ul className={styles.list}>
                {artifacts.data?.artifacts.map((artifact) => (
                  <li key={artifact.artifact_uuid} className={styles.item}>
                    <div>
                      <strong>
                        {artifact.title || artifactLabel(artifact.artifact_type)}
                      </strong>
                      <p>
                        {artifactLabel(artifact.artifact_type)} · Version{' '}
                        {artifact.version_number} ·{' '}
                        {formatDate(artifact.saved_at)}
                      </p>
                    </div>
                    {artifact.pdf_status === 'ready' ? (
                      <div className={styles.resourceActions}>
                        <a
                          href={`${getConfiguredApiBaseUrl()}/cases/${caseUuid}/artifacts/${artifact.artifact_uuid}/pdf`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Open
                        </a>
                        <a
                          href={`${getConfiguredApiBaseUrl()}/cases/${caseUuid}/artifacts/${artifact.artifact_uuid}/pdf?download=1`}
                          download
                        >
                          Download
                        </a>
                        <a
                          href={`${getConfiguredApiBaseUrl()}/cases/${caseUuid}/artifacts/${artifact.artifact_uuid}/pdf`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          Print
                        </a>
                      </div>
                    ) : (
                      <span className={styles.resourceState}>Saved</span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className={styles.history} aria-labelledby="recent-activity-heading">
            <h3 id="recent-activity-heading">Recent Activity</h3>
            {(history.data?.events.length ?? 0) === 0 ? (
              <p className={styles.empty}>No recent activity yet.</p>
            ) : (
              <ol className={styles.list}>
                {history.data?.events.map((event) => (
                  <li key={event.event_id} className={styles.historyItem}>
                    <strong>{event.display_label || event.title}</strong>
                    {event.details ? <p>{event.details}</p> : null}
                    <time dateTime={event.event_timestamp}>
                      <RelativeTimestamp value={event.event_timestamp} />
                    </time>
                  </li>
                ))}
              </ol>
            )}
          </section>
        </div>
      ) : null}
    </section>
  )
}
