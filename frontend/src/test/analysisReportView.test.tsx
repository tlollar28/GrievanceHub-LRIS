import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { AnalysisReportView } from '../components/analysis/AnalysisReportView'
import {
  ANALYSIS_INTERNAL_DIAGNOSTIC_IDS,
  previewHasInternalDiagnosticLeak,
} from '../components/analysis/analysisPreview'
import { InsufficientAnalysisView } from '../components/analysis/InsufficientAnalysisView'
import { makeReportData } from './savedCasesFixtures'

describe('analysis report steward presentation', () => {
  it('renders successful report sections from case-specific content', () => {
    const overtime = makeReportData({
      your_question: 'Was overtime equitably assigned on Tour 2?',
      quick_assessment: {
        summary: 'The overtime assignment may be grievable.',
        grievability: 'Potentially grievable',
        why: 'National Agreement overtime language may apply.',
      },
      key_contract_violations: [
        {
          article_or_section: 'Article 8',
          issue: 'Overtime distribution',
          why_relevant: 'Equitable overtime is required.',
          direct_quote: 'Overtime shall be distributed equitably.',
        },
      ],
      detailed_analysis: {
        grievance_framework: 'FACT → AUTHORITY: overtime rotation dispute.',
        evidence_to_gather: ['Overtime desired list'],
        strategic_tips: [
          { title: 'Timing', text: 'Confirm the overtime posting date.' },
        ],
      },
      recommended_remedy: {
        statements: ['Request overtime compensation if the violation is proven.'],
      },
    })

    const { container } = render(
      <AnalysisReportView report={overtime} mode="temporary" />,
    )

    expect(
      screen.getByRole('heading', { name: 'Your question / case issue' }),
    ).toBeInTheDocument()
    expect(
      screen.getByText('Was overtime equitably assigned on Tour 2?'),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Quick assessment' })).toBeInTheDocument()
    expect(
      screen.getByRole('heading', { name: /contract \/ authority issues/i }),
    ).toBeInTheDocument()
    expect(screen.getAllByText(/Article 8/).length).toBeGreaterThan(0)
    expect(screen.getByRole('heading', { name: 'Recommended remedy' })).toBeInTheDocument()
    expect(
      screen.getByRole('heading', {
        name: 'Detailed analysis',
      }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('heading', {
        name: 'Grievance framework / issue statement',
      }),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Evidence to gather' })).toBeInTheDocument()
    expect(
      screen.getByRole('heading', { name: 'Strategic considerations' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Article 16')).not.toBeInTheDocument()
    expect(screen.queryByText(/Grievability:/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Support: High/i)).not.toBeInTheDocument()
    expect(
      previewHasInternalDiagnosticLeak(container.textContent || ''),
    ).toBe(false)
  })

  it('opens Source Details from a clickable analysis citation', async () => {
    const { default: userEvent } = await import('@testing-library/user-event')
    const user = userEvent.setup()
    const report = makeReportData({
      key_contract_violations: [
        {
          article_or_section: 'Article 17.3',
          issue: 'Information request',
          role_title: 'Information Right',
          why_relevant: 'Union information access.',
          direct_quote: 'The Employer will provide relevant information.',
          citation: {
            document_name: 'National Agreement',
            document_type: 'CONTRACT',
            page: 80,
            source_document_id: 11,
            source_chunk_id: 44,
            authority_role: 'Information-rights authority',
          },
        },
      ],
    })
    render(<AnalysisReportView report={report} mode="temporary" />)
    await user.click(
      screen.getByRole('button', { name: /CONTRACT · National Agreement · Article 17.3/i }),
    )
    const details = screen.getByRole('dialog', { name: 'Source Details' })
    expect(details).toHaveTextContent('National Agreement')
    expect(details).toHaveTextContent('CONTRACT')
    expect(details).toHaveTextContent('Article 17.3')
    expect(details).toHaveTextContent('The Employer will provide relevant information.')
    expect(details).toHaveTextContent('Information-rights authority')
    expect(details).not.toHaveTextContent('embedding')
    expect(details).not.toHaveTextContent('relevance_score')
  })

  it('adapts section content to a different case instead of a hardcoded example', () => {
    const discipline = makeReportData({
      your_question: 'Was the emergency placement supported?',
      quick_assessment: {
        summary: 'Emergency placement facts remain incomplete.',
        grievability: 'Not enough information',
        why: 'The placement notice has not been reviewed.',
      },
      key_contract_violations: [
        {
          article_or_section: 'Article 16',
          issue: 'Article 16 discipline procedure',
          why_relevant: 'Discipline must follow contractual process.',
          direct_quote: 'Discipline shall be for just cause.',
          citation: {
            document_name: 'National Agreement',
            document_type: 'CONTRACT',
            page: 40,
          },
        },
      ],
      detailed_analysis: {
        grievance_framework: 'Placement must be tied to just cause facts.',
        evidence_to_gather: ['Emergency placement notice'],
        strategic_tips: [
          { title: 'Information request', text: 'Request the investigative file.' },
        ],
      },
      recommended_remedy: {
        statements: [],
        insufficient_notice:
          'A remedy cannot be determined until the placement facts are confirmed.',
      },
      supporting_evidence: [],
    })

    render(<AnalysisReportView report={discipline} mode="temporary" />)

    expect(
      screen.getByText('Was the emergency placement supported?'),
    ).toBeInTheDocument()
    expect(screen.getAllByText(/Article 16/).length).toBeGreaterThan(0)
    expect(screen.getByText('Emergency placement notice')).toBeInTheDocument()
    expect(
      screen.queryByText('Was overtime equitably assigned on Tour 2?'),
    ).not.toBeInTheDocument()
    expect(screen.queryByText('Overtime desired list')).not.toBeInTheDocument()
  })

  it('hides internal diagnostic identifiers from insufficient steward copy', () => {
    const { container } = render(
      <InsufficientAnalysisView
        insufficiency={{
          heading: 'More information needed',
          valid_report: false,
          summary:
            "There isn't enough information yet to generate a reliable Analysis Report.",
          information_still_needed: [
            'What reason did management give for the action?',
          ],
          evidence_that_would_help: ['Witness statement'],
          authority_status:
            'GrievanceHub has not yet identified enough reliable supporting authority in the available sources to complete this Analysis Report.',
          next_steps:
            'Add the missing information in Ask the AI or upload supporting material, then generate the Analysis Report again.',
        }}
      />,
    )

    const text = container.textContent || ''
    for (const identifier of ANALYSIS_INTERNAL_DIAGNOSTIC_IDS) {
      expect(text).not.toContain(identifier)
    }
    expect(screen.getByText(/More information needed/i)).toBeInTheDocument()
    expect(
      screen.getByText('What reason did management give for the action?'),
    ).toBeInTheDocument()
  })

  it('does not show citation-validation QA language on a passing report', () => {
    const report = makeReportData({
      citation_validation: {
        status: 'Passed',
        evidence_items_checked: 4,
        direct_quotes_found: 4,
        notes: [],
      },
    })
    render(<AnalysisReportView report={report} mode="temporary" />)
    expect(screen.queryByText(/Status: Passed/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Evidence items checked/i)).not.toBeInTheDocument()
    expect(screen.queryByText(/Direct quotes found/i)).not.toBeInTheDocument()
    expect(screen.queryByText('Citation validation')).not.toBeInTheDocument()
  })
})
