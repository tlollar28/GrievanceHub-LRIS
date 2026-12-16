/**
 * Mirrors app/schemas/case_asset_schema.py.
 * The client upload limit matches the backend default in app/settings.py.
 */

export type CaseAssetCategory =
  | 'uploaded_document'
  | 'generated_report'
  | 'generated_grievance'
  | 'future_export'
  | 'future_attachment'

export type CaseAssetStatus = 'active' | 'superseded' | 'archived'

export type CaseAssetSource =
  | 'manual_ui'
  | 'api'
  | 'system'
  | 'update_analysis'
  | 'generate_grievance'
  | 'export'
  | string

/** Client upload limit, matching the backend default. */
export const CASE_ASSET_MAX_UPLOAD_BYTES = 25 * 1024 * 1024

/** Only uploaded_document is executable for steward uploads. */
export const EXECUTABLE_UPLOAD_CATEGORY: CaseAssetCategory = 'uploaded_document'

/** Browser-visible case attachment metadata. Storage details remain server-owned. */
export type CaseAssetMetadata = {
  asset_uuid: string
  case_uuid: string
  asset_category: CaseAssetCategory | string
  original_filename?: string | null
  mime_type?: string | null
  file_size?: number | null
  uploaded_by?: string | null
  source?: CaseAssetSource
  version_number?: number
  parent_asset_uuid?: string | null
  report_version_id?: number | null
  report_version_number?: number | null
  draft_record_uuid?: string | null
  status?: CaseAssetStatus | string
  created_at?: string | null
  updated_at?: string | null
}

export type CaseAssetListResponse = {
  case_uuid: string
  count: number
  assets: CaseAssetMetadata[]
}

export type CaseAssetUploadResponse = {
  case_uuid: string
  asset: CaseAssetMetadata
  message?: string
}

export type ListCaseAssetsParams = {
  category?: CaseAssetCategory
}

export type UploadCaseAssetFields = {
  file: File
  category?: CaseAssetCategory
  uploaded_by?: string | null
  source?: string
  photos_only?: boolean
  allow_duplicate?: boolean
}
