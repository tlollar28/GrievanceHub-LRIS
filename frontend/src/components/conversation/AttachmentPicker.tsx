import type { CaseAssetMetadata } from '../../api/types/assets'
import { formatFileSize } from '../../features/cases/assetValidation'
import { useCaseAssetsQuery } from '../../features/cases/useCaseAssetsQuery'
import styles from './ConversationPanel.module.css'

type Props = {
  caseUuid: string
  selectedAssetUuids: string[]
  disabled?: boolean
  onChange: (assetUuids: string[]) => void
}

function assetLabel(asset: CaseAssetMetadata): string {
  return asset.original_filename?.trim() || asset.asset_uuid
}

export function AttachmentPicker({
  caseUuid,
  selectedAssetUuids,
  disabled = false,
  onChange,
}: Props) {
  const assetsQuery = useCaseAssetsQuery(
    caseUuid,
    { category: 'uploaded_document' },
    selectedAssetUuids.length > 0,
  )

  const assets = assetsQuery.data?.assets ?? []
  const selectedAssets = assets.filter((asset) =>
    selectedAssetUuids.includes(asset.asset_uuid),
  )
  const orphanSelected = selectedAssetUuids.filter(
    (id) => !selectedAssets.some((asset) => asset.asset_uuid === id),
  )

  if (selectedAssetUuids.length === 0) {
    return null
  }

  return (
    <div className={styles.attachmentBlock}>
      <ul className={styles.selectedAttachments} aria-label="Selected attachments">
        {selectedAssets.map((asset) => (
          <li key={asset.asset_uuid}>
            <span>
              {assetLabel(asset)}
              {asset.file_size != null
                ? ` (${formatFileSize(asset.file_size)})`
                : ''}
            </span>
            <button
              type="button"
              className={styles.removeAttachment}
              disabled={disabled}
              aria-label={`Remove ${assetLabel(asset)}`}
              onClick={() =>
                onChange(selectedAssetUuids.filter((id) => id !== asset.asset_uuid))
              }
            >
              Remove
            </button>
          </li>
        ))}
        {orphanSelected.map((assetUuid) => (
          <li key={assetUuid}>
            <span>{assetUuid}</span>
            <button
              type="button"
              className={styles.removeAttachment}
              disabled={disabled}
              aria-label={`Remove ${assetUuid}`}
              onClick={() =>
                onChange(selectedAssetUuids.filter((id) => id !== assetUuid))
              }
            >
              Remove
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
