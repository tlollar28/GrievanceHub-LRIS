import type { AnalysisPreviewPayload, GrievanceHubReportData } from '../../api/types/reports'

export const ANALYSIS_INTERNAL_DIAGNOSTIC_IDS = [
  'missing_source_types',
  'issues_without_supporting_authority',
  'facts_still_needed',
  'found_source_types',
  'unindexed_sources_requested',
  'authority_topics_unavailable_in_index',
  'source_coverage_audit',
] as const

export function unwrapAnalysisReportData(
  data: unknown,
): GrievanceHubReportData | null {
  if (!data || typeof data !== 'object') return null
  const record = data as Record<string, unknown>
  const nested = record.report
  const nestedReport =
    nested && typeof nested === 'object' && !Array.isArray(nested)
      ? (nested as GrievanceHubReportData)
      : null
  const base = nestedReport ?? (record as GrievanceHubReportData)
  const fallbackQuestion =
    typeof record.question === 'string' ? record.question : undefined
  const looksLikeDump =
    Boolean(fallbackQuestion) &&
    (/^(user|assistant)\s*:/im.test(fallbackQuestion || '') ||
      /known facts:\s*\{/i.test(fallbackQuestion || '') ||
      /initial question:/i.test(fallbackQuestion || ''))
  return {
    ...base,
    report_title:
      base.report_title ||
      (typeof record.title === 'string' ? record.title : undefined),
    research_draft_notice:
      base.research_draft_notice ||
      (typeof record.research_draft_notice === 'string'
        ? record.research_draft_notice
        : undefined),
    generated_at:
      base.generated_at ||
      (typeof record.generated_at === 'string' ? record.generated_at : undefined),
    your_question:
      base.your_question || (looksLikeDump ? undefined : fallbackQuestion),
  }
}

export function previewHasInternalDiagnosticLeak(text: string): boolean {
  return ANALYSIS_INTERNAL_DIAGNOSTIC_IDS.some((id) => text.includes(id))
}

export function isInsufficientAnalysisPreview(
  preview: AnalysisPreviewPayload | null | undefined,
): boolean {
  if (!preview) return false
  if (preview.support_status === 'insufficient_evidence') return true
  if (preview.steward_insufficiency && preview.steward_insufficiency.valid_report === false) {
    return true
  }
  return !unwrapAnalysisReportData(preview.report_data) && Boolean(preview.steward_message)
}
