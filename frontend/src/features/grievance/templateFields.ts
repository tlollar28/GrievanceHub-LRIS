/** Field policy is generated from the backend registry. */
import metadata from './templateFields.generated.json'

export const OFFICIAL_STEP_1_TEMPLATE_ID =
  'official_grievance_worksheet_step_1' as const
export const OFFICIAL_STEP_2_TEMPLATE_ID =
  'official_standard_grievance_form_step_2' as const

export type SupportedGrievanceTemplateId =
  | typeof OFFICIAL_STEP_1_TEMPLATE_ID
  | typeof OFFICIAL_STEP_2_TEMPLATE_ID

export const SUPPORTED_GRIEVANCE_TEMPLATE_IDS: readonly SupportedGrievanceTemplateId[] =
  [OFFICIAL_STEP_1_TEMPLATE_ID, OFFICIAL_STEP_2_TEMPLATE_ID]

export function isSupportedGrievanceTemplateId(
  templateId: string | null | undefined,
): templateId is SupportedGrievanceTemplateId {
  return (
    templateId === OFFICIAL_STEP_1_TEMPLATE_ID ||
    templateId === OFFICIAL_STEP_2_TEMPLATE_ID
  )
}

export type TemplateFieldMeta = {
  id: string
  label: string
  section: string
  page: number
  required: boolean
  protected: boolean
  editable: boolean
  multiline: boolean
}

export const STEP_1_FIELDS: readonly TemplateFieldMeta[] = metadata[OFFICIAL_STEP_1_TEMPLATE_ID]
export const STEP_2_FIELDS: readonly TemplateFieldMeta[] = metadata[OFFICIAL_STEP_2_TEMPLATE_ID]

export function getTemplateFields(
  templateId: SupportedGrievanceTemplateId,
): readonly TemplateFieldMeta[] {
  return templateId === OFFICIAL_STEP_1_TEMPLATE_ID
    ? STEP_1_FIELDS
    : STEP_2_FIELDS
}

export function templateDisplayName(templateId: string): string {
  if (templateId === OFFICIAL_STEP_1_TEMPLATE_ID) {
    return 'Official Grievance Worksheet — Step 1'
  }
  if (templateId === OFFICIAL_STEP_2_TEMPLATE_ID) {
    return 'Official Standard Grievance Form — Step 2'
  }
  return templateId
}

export function stepTypeLabel(stepType: string | null | undefined): string {
  if (stepType === 'step_1_initial') return 'Step 1 — Initial'
  if (stepType === 'step_2_appeal') return 'Step 2 — Appeal'
  if (!stepType) return 'Unknown step'
  return '—'
}
