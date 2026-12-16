import type {
  AuthorityReportItem,
  EvidenceItem,
  GrievanceHubReportData,
} from '../../api/types/reports'
import { AuthoritySection } from './AuthoritySection'
import { LimitationsPanel } from './LimitationsPanel'
import styles from './AnalysisReportView.module.css'

type Props = {
  report: GrievanceHubReportData
  mode: 'temporary' | 'saved'
  versionNumber?: number | null
  suggestedVersionNumber?: number | null
}

function formatWhen(value: string | undefined): string | null {
  if (!value?.trim()) return null
  const parsed = Date.parse(value)
  if (Number.isNaN(parsed)) return value
  return new Date(parsed).toLocaleString()
}

function templateLabel(item: unknown): string | null {
  if (typeof item === 'string' && item.trim()) return item.trim()
  if (!item || typeof item !== 'object') return null
  const record = item as Record<string, unknown>
  for (const key of ['title', 'name', 'pattern_name', 'template_name', 'label']) {
    const value = record[key]
    if (typeof value === 'string' && value.trim()) return value.trim()
  }
  return null
}

function evidenceAuthority(item: EvidenceItem): AuthorityReportItem {
  return {
    article_or_section: item.article_or_section,
    issue: item.what_it_supports,
    why_relevant: item.how_to_use,
    direct_quote: item.direct_quote,
    role_title: item.authority_role || 'Supporting authority',
    citation: {
      document_name: item.document_name,
      document_type: item.document_type,
      page: item.page,
      chunk: item.chunk,
      source_id: item.source_id,
      source_document_id: item.source_document_id,
      source_chunk_id: item.source_chunk_id,
      authority_role: item.authority_role,
    },
  }
}

const CITATION_GROUPS = [
  ['CONTRACT', 'Controlling contract authority — National Agreement'],
  ['CIM', 'Contract interpretation — CIM'],
  ['ELM', 'Related employment / labor rules — ELM'],
  ['LMOU', 'Local contract authority — LMOU'],
  ['SUPERVISOR_MANUAL', 'Management-duty / supervisory guidance'],
  ['ARBITRATION', 'Persuasive authority — Arbitration'],
] as const

function citationType(item: AuthorityReportItem): string {
  return String(
    item.citation?.document_type || item.document_type || '',
  ).toUpperCase()
}

function citationIndex(report: GrievanceHubReportData): AuthorityReportItem[] {
  const raw =
    report.supporting_authority_citations?.length
      ? report.supporting_authority_citations
      : [
          ...(report.supporting_evidence ?? []).map(evidenceAuthority),
          ...(report.union_supporting_authority ?? []),
          ...(report.procedural_requirements ?? []),
          ...(report.information_rights ?? []),
          ...(report.timeline_requirements ?? []),
          ...(report.remedy_authority ?? []),
          ...(report.management_limiting_authority ?? []),
          ...(report.background_authority ?? []),
        ]
  const seen = new Set<string>()
  return raw.filter((item) => {
    const citation = item.citation
    const key = [
      citation?.source_document_id ?? citation?.document_name ?? '',
      citation?.source_chunk_id ?? `${citation?.page ?? ''}:${citation?.chunk ?? ''}`,
      item.article_or_section ?? '',
    ].join('|')
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

export function AnalysisReportView({
  report,
  mode,
  versionNumber,
  suggestedVersionNumber,
}: Props) {
  // A popup has its own h1; embedded saved reports sit below a section heading.
  const TitleHeading = mode === 'temporary' ? 'h2' : 'h3'
  const SectionHeading = mode === 'temporary' ? 'h3' : 'h4'
  const Subheading = mode === 'temporary' ? 'h4' : 'h5'
  const IssueHeading = mode === 'temporary' ? 'h5' : 'h6'
  const title =
    report.report_title?.trim() ||
    (mode === 'temporary' ? 'Analysis Report' : 'Saved Analysis Report')
  const assessment = report.quick_assessment
  const remedy = report.recommended_remedy
  const detailed = report.detailed_analysis
  const detailedIssues = detailed?.issues ?? []
  const citations = citationIndex(report)
  const secondary = (report.secondary_issues ?? []).filter(
    (s) => s.trim().length > 0,
  )
  const templates = (report.matching_grievance_templates ?? [])
    .map((item) => templateLabel(item))
    .filter((label): label is string => Boolean(label))
  const evidenceToGather = (detailed?.evidence_to_gather ?? []).filter((s) =>
    s.trim(),
  )
  const generatedLabel = formatWhen(
    typeof report.generated_at === 'string' ? report.generated_at : undefined,
  )

  return (
    <article className={styles.report} aria-label={title}>
      <header className={styles.reportHeader}>
        <div className={styles.metaRow}>
          {mode === 'temporary' ? (
            <span className={styles.tempBadge}>Temporary preview</span>
          ) : (
            <span className={styles.officialBadge}>Official saved version</span>
          )}
          {mode === 'saved' && versionNumber != null ? (
            <span>Version {versionNumber}</span>
          ) : null}
          {mode === 'temporary' && suggestedVersionNumber != null ? (
            <span>
              Would become version {suggestedVersionNumber} if saved
            </span>
          ) : null}
        </div>
        <TitleHeading className={styles.reportTitle}>{title}</TitleHeading>
        <div className={styles.metaRow}>
          {report.brand?.trim() ? <span>{report.brand.trim()}</span> : null}
          {generatedLabel ? <span>Generated {generatedLabel}</span> : null}
          {report.case_information?.case_title?.trim() ? (
            <span>{report.case_information.case_title.trim()}</span>
          ) : null}
          {report.case_information?.case_id?.trim() ? (
            <span>Case ID {report.case_information.case_id.trim()}</span>
          ) : null}
        </div>
      </header>

      {report.research_draft_notice?.trim() ? (
        <section className={styles.block} aria-label="Research disclaimer">
          <p className={styles.kindLabel}>Research starting point</p>
          <SectionHeading className={styles.blockHeading}>Review this analysis</SectionHeading>
          <p>{report.research_draft_notice.trim()}</p>
        </section>
      ) : null}

      {report.your_question?.trim() ? (
        <section className={styles.block} aria-label="Your question or case issue">
          <p className={styles.kindLabel}>Case issue</p>
          <SectionHeading className={styles.blockHeading}>Your question / case issue</SectionHeading>
          <p>{report.your_question.trim()}</p>
        </section>
      ) : null}

      {assessment &&
      (assessment.summary?.trim() ||
        assessment.grievability?.trim() ||
        assessment.why?.trim()) ? (
        <section className={styles.block} aria-label="Quick assessment">
          <p className={styles.kindLabel}>Generated analysis</p>
          <SectionHeading className={styles.blockHeading}>Quick assessment</SectionHeading>
          <div className={styles.generated}>
            {assessment.summary?.trim() ? (
              <p>{assessment.summary.trim()}</p>
            ) : null}
            {assessment.why?.trim() ? <p>{assessment.why.trim()}</p> : null}
          </div>
        </section>
      ) : null}

      {secondary.length > 0 ? (
        <section className={styles.block} aria-label="Related issues">
          <p className={styles.kindLabel}>Generated analysis</p>
          <SectionHeading className={styles.blockHeading}>Related issues</SectionHeading>
          <ul className={styles.list}>
            {secondary.map((issue) => (
              <li key={issue}>{issue}</li>
            ))}
          </ul>
        </section>
      ) : null}

      <AuthoritySection
        heading={
          assessment?.confidence === 'High'
            ? 'Key contract / authority violations'
            : 'Potential contract / authority issues'
        }
        items={report.key_contract_violations}
        showQuotes={false}
      />

      {remedy &&
      ((remedy.statements ?? []).length > 0 ||
        remedy.insufficient_notice?.trim()) ? (
        <section className={styles.block} aria-label="Recommended remedy">
          <p className={styles.kindLabel}>Generated recommendation</p>
          <SectionHeading className={styles.blockHeading}>Recommended remedy</SectionHeading>
          <div className={styles.recommendation}>
            {(remedy.statements ?? []).filter((s) => s.trim()).length > 0 ? (
              <ul className={styles.list}>
                {(remedy.statements ?? [])
                  .filter((s) => s.trim())
                  .map((statement) => (
                    <li key={statement}>{statement}</li>
                  ))}
              </ul>
            ) : null}
            {remedy.insufficient_notice?.trim() ? (
              <p>{remedy.insufficient_notice.trim()}</p>
            ) : null}
          </div>
        </section>
      ) : null}

      {templates.length > 0 ? (
        <section className={styles.block} aria-label="Relevant grievance patterns">
          <p className={styles.kindLabel}>Issue pattern</p>
          <SectionHeading className={styles.blockHeading}>
            Relevant grievance patterns / templates
          </SectionHeading>
          <ul className={styles.list}>
            {templates.map((label) => (
              <li key={label}>{label}</li>
            ))}
          </ul>
        </section>
      ) : null}

      {detailed?.grievance_framework?.trim() || detailedIssues.length > 0 ? (
        <section
          className={`${styles.block} ${styles.detailedBlock}`}
          aria-label="Detailed analysis"
        >
          <p className={styles.kindLabel}>Generated analysis</p>
          <SectionHeading className={styles.blockHeading}>Detailed analysis</SectionHeading>
          {detailed?.grievance_framework?.trim() ? (
            <div className={styles.framework}>
              <Subheading>Grievance framework / issue statement</Subheading>
              <p>{detailed.grievance_framework.trim()}</p>
            </div>
          ) : null}
          <div className={styles.issueList}>
            {detailedIssues.map((issue, index) => {
              const heading =
                issue.heading?.trim() || issue.issue?.trim() || `Issue ${index + 1}`
              return (
                <section
                  key={`${heading}-${index}`}
                  className={styles.issueCard}
                  aria-label={heading}
                >
                  <Subheading>
                    {String.fromCharCode(65 + (index % 26))}. {heading}
                  </Subheading>
                  {issue.issue?.trim() && issue.issue.trim() !== heading ? (
                    <>
                      <IssueHeading>Issue</IssueHeading>
                      <p>{issue.issue.trim()}</p>
                    </>
                  ) : null}
                  {(issue.relevant_facts ?? []).length > 0 ? (
                    <>
                      <IssueHeading>Relevant facts</IssueHeading>
                      <ul className={styles.list}>
                        {(issue.relevant_facts ?? []).map((fact) => (
                          <li key={fact}>{fact}</li>
                        ))}
                      </ul>
                    </>
                  ) : null}
                  {(issue.governing_authorities ?? []).length > 0 ? (
                    <>
                      <IssueHeading>Governing authority</IssueHeading>
                      <ul className={styles.list}>
                        {(issue.governing_authorities ?? []).map((authority) => (
                          <li key={authority}>{authority}</li>
                        ))}
                      </ul>
                    </>
                  ) : null}
                  {issue.application_to_facts?.trim() ? (
                    <>
                      <IssueHeading>Application to the facts</IssueHeading>
                      <p>{issue.application_to_facts.trim()}</p>
                    </>
                  ) : null}
                  {issue.union_position?.trim() ? (
                    <>
                      <IssueHeading>Union position</IssueHeading>
                      <p>{issue.union_position.trim()}</p>
                    </>
                  ) : null}
                  {(issue.management_limiting_authority ?? []).length > 0 ? (
                    <>
                      <IssueHeading>Management-limiting / adverse authority</IssueHeading>
                      <ul className={styles.list}>
                        {(issue.management_limiting_authority ?? []).map(
                          (authority) => (
                            <li key={authority}>{authority}</li>
                          ),
                        )}
                      </ul>
                    </>
                  ) : null}
                  {(issue.unresolved_facts ?? []).length > 0 ? (
                    <>
                      <IssueHeading>Unresolved facts</IssueHeading>
                      <ul className={styles.list}>
                        {(issue.unresolved_facts ?? []).map((fact) => (
                          <li key={fact}>{fact}</li>
                        ))}
                      </ul>
                    </>
                  ) : null}
                  {issue.research_finding?.trim() ? (
                    <p className={styles.researchFinding}>
                      {issue.research_finding.trim()}
                    </p>
                  ) : null}
                </section>
              )
            })}
          </div>
        </section>
      ) : null}

      {evidenceToGather.length > 0 ? (
        <section className={styles.block} aria-label="Evidence to gather">
          <p className={styles.kindLabel}>Case-specific checklist</p>
          <SectionHeading className={styles.blockHeading}>Evidence to gather</SectionHeading>
          <ul className={styles.checklist}>
            {evidenceToGather.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </section>
      ) : null}

      {(detailed?.strategic_tips ?? []).length > 0 ? (
        <section className={styles.block} aria-label="Strategic considerations">
          <p className={styles.kindLabel}>Next-step considerations</p>
          <SectionHeading className={styles.blockHeading}>Strategic considerations</SectionHeading>
          <ul className={styles.list}>
            {(detailed?.strategic_tips ?? []).map((tip, index) => (
              <li key={`${tip.title ?? 'tip'}-${index}`}>
                {tip.title?.trim() ? <strong>{tip.title.trim()}: </strong> : null}
                {tip.text?.trim() ?? ''}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <LimitationsPanel
        limitations={report.limitations}
        researchDraftNotice={null}
      />
      {citations.length > 0 ? (
        <div
          className={styles.citationsPage}
          aria-label="Supporting authority and citations"
        >
          <section className={styles.citationHeading}>
            <p className={styles.kindLabel}>Grounded source index</p>
            <SectionHeading className={styles.blockHeading}>
              Supporting authority / citations
            </SectionHeading>
            <p>
              Full excerpts appear once here. Select a citation to review its
              source details.
            </p>
          </section>
          {CITATION_GROUPS.map(([type, heading]) => (
            <AuthoritySection
              key={type}
              heading={heading}
              headingLevel="h4"
              items={citations.filter((item) => citationType(item) === type)}
            />
          ))}
          <AuthoritySection
            heading="Other grounded authority"
            headingLevel="h4"
            items={citations.filter(
              (item) =>
                !CITATION_GROUPS.some(([type]) => citationType(item) === type),
            )}
          />
        </div>
      ) : null}
    </article>
  )
}
