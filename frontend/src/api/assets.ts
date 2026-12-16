import { apiMultipartRequest, apiRequest, getConfiguredApiBaseUrl } from './client'
import type {
  CaseAssetListResponse,
  CaseAssetMetadata,
  CaseAssetUploadResponse,
  ListCaseAssetsParams,
  UploadCaseAssetFields,
} from './types/assets'
import { EXECUTABLE_UPLOAD_CATEGORY } from './types/assets'

function assetsPath(caseUuid: string, query?: ListCaseAssetsParams): string {
  const base = `/cases/${encodeURIComponent(caseUuid)}/assets`
  if (!query?.category) {
    return base
  }
  const params = new URLSearchParams({ category: query.category })
  return `${base}?${params.toString()}`
}

/**
 * GET /cases/{case_uuid}/assets
 */
export function listCaseAssets(
  caseUuid: string,
  params: ListCaseAssetsParams = {},
  signal?: AbortSignal,
): Promise<CaseAssetListResponse> {
  return apiRequest<CaseAssetListResponse>(assetsPath(caseUuid, params), {
    signal,
  })
}

/**
 * GET /cases/{case_uuid}/assets/{asset_uuid}
 * Metadata only — no file body.
 */
export function getCaseAsset(
  caseUuid: string,
  assetUuid: string,
  signal?: AbortSignal,
): Promise<CaseAssetMetadata> {
  return apiRequest<CaseAssetMetadata>(
    `/cases/${encodeURIComponent(caseUuid)}/assets/${encodeURIComponent(assetUuid)}`,
    { signal },
  )
}

/**
 * GET /cases/{case_uuid}/assets/{asset_uuid}/content
 * Configured API origin + path. Not an SPA route.
 */
export function caseAssetContentUrl(
  caseUuid: string,
  assetUuid: string,
): string {
  return `${getConfiguredApiBaseUrl()}/cases/${encodeURIComponent(caseUuid)}/assets/${encodeURIComponent(assetUuid)}/content`
}

/**
 * POST /cases/{case_uuid}/assets (multipart).
 * Does not set Content-Type; browser supplies the boundary.
 */
export function uploadCaseAsset(
  caseUuid: string,
  fields: UploadCaseAssetFields,
  signal?: AbortSignal,
): Promise<CaseAssetUploadResponse> {
  const formData = new FormData()
  formData.append('file', fields.file, fields.file.name)
  formData.append('category', fields.category ?? EXECUTABLE_UPLOAD_CATEGORY)
  formData.append('source', fields.source ?? 'manual_ui')
  if (fields.uploaded_by != null && fields.uploaded_by.trim().length > 0) {
    formData.append('uploaded_by', fields.uploaded_by.trim())
  }
  if (fields.photos_only) {
    formData.append('photos_only', 'true')
  }
  if (fields.allow_duplicate) {
    formData.append('allow_duplicate', 'true')
  }

  return apiMultipartRequest<CaseAssetUploadResponse>(
    `/cases/${encodeURIComponent(caseUuid)}/assets`,
    {
      method: 'POST',
      formData,
      signal,
    },
  )
}
