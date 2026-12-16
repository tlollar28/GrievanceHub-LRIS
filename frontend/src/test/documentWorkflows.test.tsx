import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { workspaceKeys } from '../features/cases/savedCaseActions'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  installApiMock,
  jsonResponse,
  makeGenerateGrievanceResponse,
  makeGenerateResponse,
  makeGrievanceSaveResponse,
  makeMessagesResponse,
  makeSaveResponse,
  makeWorkspace,
  SAMPLE_CASE_UUID,
} from './savedCasesFixtures'
import { createTestQueryClient, renderApp } from './testUtils'

function installPopup() {
  const frame = document.createElement('iframe')
  document.body.append(frame)
  const child = frame.contentWindow!
  const focus = vi.spyOn(child, 'focus').mockImplementation(() => undefined)
  const close = vi.spyOn(child, 'close').mockImplementation(() => undefined)
  const open = vi.spyOn(window, 'open').mockReturnValue(child)
  return { child, close, focus, frame, open }
}

function workspaceResponse(input: RequestInfo | URL) {
  const url = String(input)
  if (url.includes(`/cases/${SAMPLE_CASE_UUID}/workspace`)) {
    return jsonResponse(makeWorkspace())
  }
  if (url.includes(`/cases/${SAMPLE_CASE_UUID}/messages`)) {
    return jsonResponse(makeMessagesResponse())
  }
  return null
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  document.querySelectorAll('iframe').forEach((frame) => frame.remove())
})

describe('final document preview workflows', () => {
  it.each(['Analysis Report', 'Grievance'])('does not generate %s when the popup is blocked', async (kind) => {
    const requests: string[] = []
    installApiMock((input, init) => {
      if (init?.method === 'POST') requests.push(String(input))
      const common = workspaceResponse(input)
      if (common) return common
      throw new Error(String(input))
    })
    vi.spyOn(window, 'open').mockReturnValue(null)
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    fireEvent.click(await screen.findByRole('button', { name: `Generate ${kind}` }))
    expect(await screen.findByRole('alert')).toHaveTextContent('window was blocked')
    expect(requests).toEqual([])
  })

  it.each(['Analysis Report', 'Grievance'])('excludes duplicate %s generation and binds shortcuts to the child', async (kind) => {
    let resolve!: (response: Response) => void
    let requests = 0
    installApiMock((input) => {
      const common = workspaceResponse(input)
      if (common) return common
      if (String(input).endsWith('/reports/generate') || String(input).endsWith('/actions')) {
        requests += 1
        return new Promise<Response>((done) => { resolve = done })
      }
      throw new Error(String(input))
    })
    const popup = installPopup()
    const app = renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    const trigger = await screen.findByRole('button', { name: `Generate ${kind}` })
    fireEvent.click(trigger)
    fireEvent.click(trigger)
    await waitFor(() => expect(requests).toBe(1))
    await act(async () => { resolve(jsonResponse(kind === 'Grievance' ? makeGenerateGrievanceResponse() : makeGenerateResponse())) })
    const view = within(popup.child.document.body)
    await view.findByRole('button', { name: 'Save' })
    fireEvent.keyDown(window, { key: 's', ctrlKey: true })
    expect(view.queryByRole('alertdialog')).not.toBeInTheDocument()
    fireEvent.keyDown(popup.child, { key: 's', ctrlKey: true })
    expect(view.getByRole('alertdialog')).toBeInTheDocument()
    fireEvent.keyDown(popup.child.document, { key: 'Escape' })
    expect(view.queryByRole('alertdialog')).not.toBeInTheDocument()
    const parentUnload = new Event('beforeunload', { cancelable: true })
    const childUnload = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(parentUnload)
    popup.child.dispatchEvent(childUnload)
    expect(parentUnload.defaultPrevented).toBe(false)
    expect(childUnload.defaultPrevented).toBe(true)
    app.unmount()
    expect(popup.close).toHaveBeenCalled()
  })

  it('regenerates a rejected Analysis preview and reports print failure truthfully', async () => {
    let rejected = false
    let generations = 0
    installApiMock((input) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (url.endsWith('/reports/generate')) {
        generations += 1
        return jsonResponse(makeGenerateResponse())
      }
      if (url.endsWith('/reports/save-and-print')) {
        if (!rejected) {
          rejected = true
          return jsonResponse({ detail: 'Analysis preview expired. Generate again.' }, 400)
        }
        return jsonResponse({ ...makeSaveResponse(), status: 'saved_pdf_failed', print_ready: false, export_path: null })
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    await user.click(await screen.findByRole('button', { name: 'Generate Analysis Report' }))
    const view = within(popup.child.document.body)
    const popupUser = userEvent.setup({ document: popup.child.document })
    await view.findByRole('button', { name: 'Save' })
    await popupUser.click(view.getByRole('button', { name: 'Save' }))
    await popupUser.click(within(view.getByRole('alertdialog')).getByRole('button', { name: 'Save' }))
    expect(await view.findByRole('alert')).toHaveTextContent('Analysis preview expired')
    const retryPopup = installPopup()
    await popupUser.click(view.getByRole('button', { name: 'Generate again' }))
    await waitFor(() => expect(generations).toBe(2))
    const retryView = within(retryPopup.child.document.body)
    const retryUser = userEvent.setup({ document: retryPopup.child.document })
    await retryView.findByRole('button', { name: 'Save and Print' })
    await retryUser.click(retryView.getByRole('button', { name: 'Save and Print' }))
    await retryUser.click(within(retryView.getByRole('alertdialog')).getByRole('button', { name: 'Save and Print' }))
    expect(await retryView.findByText(/PDF unavailable/)).toBeInTheDocument()
    expect(retryView.getByRole('button', { name: 'Save and Print' })).toBeEnabled()
  }, 10_000)

  it('edits the union-facing Case ID without changing the UUID route', async () => {
    let caseNumber: string | null = null
    installApiMock((input, init) => {
      const url = String(input)
      if (url.includes(`/cases/${SAMPLE_CASE_UUID}/workspace`)) {
        return jsonResponse(makeWorkspace({ case_number: caseNumber }))
      }
      if (url.includes(`/cases/${SAMPLE_CASE_UUID}/messages`)) {
        return jsonResponse(makeMessagesResponse())
      }
      if (
        url.endsWith(`/cases/${SAMPLE_CASE_UUID}`) &&
        init?.method === 'PATCH'
      ) {
        caseNumber = String(
          JSON.parse(String(init.body)).case_number ?? '',
        ).trim()
        return jsonResponse({
          case_uuid: SAMPLE_CASE_UUID,
          case_number: caseNumber,
        })
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    expect(await screen.findByText(/GH-11111111/i)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Edit' }))
    const input = screen.getByLabelText('Union case ID')
    await user.clear(input)
    await user.type(input, 'LOCAL-2026-44')
    await user.click(screen.getByRole('button', { name: 'Save' }))

    expect(await screen.findByText('LOCAL-2026-44')).toBeInTheDocument()
    expect(screen.getByText(SAMPLE_CASE_UUID)).toBeInTheDocument()
    expect(window.location.pathname).not.toContain('LOCAL-2026-44')
  })

  it('opens Analysis synchronously and confirms Save exactly once', async () => {
    const sequence: string[] = []
    let resolveGenerate: ((response: Response) => void) | undefined
    let saveCalls = 0
    installApiMock((input, init) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}/reports/generate`)) {
        sequence.push('generate')
        return new Promise<Response>((resolve) => {
          resolveGenerate = resolve
        })
      }
      if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}/reports/save-and-print`)) {
        saveCalls += 1
        return jsonResponse(makeSaveResponse())
      }
      throw new Error(`Unexpected fetch: ${url} ${init?.method ?? 'GET'}`)
    })
    const popup = installPopup()
    popup.open.mockImplementation(() => {
      sequence.push('open')
      return popup.child
    })

    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    fireEvent.click(
      await screen.findByRole('button', { name: 'Generate Analysis Report' }),
    )

    expect(sequence[0]).toBe('open')
    await waitFor(() => expect(sequence).toContain('generate'))
    expect(
      within(popup.child.document.body).getByRole('status'),
    ).toHaveTextContent('Generating analysis report')

    resolveGenerate?.(jsonResponse(makeGenerateResponse()))
    const popupView = within(popup.child.document.body)
    await popupView.findByRole('heading', { name: /Analysis Report/i })
    const popupUser = userEvent.setup({ document: popup.child.document })

    await popupUser.click(popupView.getByRole('button', { name: 'Save' }))
    expect(saveCalls).toBe(0)
    expect(
      popupView.getByRole('alertdialog', {
        name: 'Save this Analysis Report?',
      }),
    ).toBeInTheDocument()
    await popupUser.click(
      popupView.getByRole('button', { name: 'Keep Reviewing' }),
    )
    expect(saveCalls).toBe(0)

    await popupUser.click(popupView.getByRole('button', { name: 'Save' }))
    await popupUser.click(
      within(
        popupView.getByRole('alertdialog', {
          name: 'Save this Analysis Report?',
        }),
      ).getByRole('button', { name: 'Save' }),
    )
    await waitFor(() => expect(saveCalls).toBe(1))
    expect(screen.getByRole('heading', { name: 'Ask the AI' })).toBeInTheDocument()
  }, 10_000)

  it('renders structured Analysis sections and opens citation Source Details', async () => {
    installApiMock((input) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}/reports/generate`)) {
        return jsonResponse(makeGenerateResponse())
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    await user.click(
      await screen.findByRole('button', { name: 'Generate Analysis Report' }),
    )
    const view = within(popup.child.document.body)
    await view.findByRole('heading', { name: 'Quick assessment' })
    expect(
      view.getByRole('heading', { name: 'Potential contract / authority issues' }),
    ).toBeInTheDocument()
    expect(view.getByRole('heading', { name: 'Detailed analysis' })).toBeInTheDocument()
    expect(
      view.getByRole('heading', { name: 'A. Overtime assignment' }),
    ).toBeInTheDocument()
    expect(view.getByRole('heading', { name: 'Evidence to gather' })).toBeInTheDocument()
    expect(
      view.getByRole('heading', { name: 'Strategic considerations' }),
    ).toBeInTheDocument()
    expect(
      view.getByRole('heading', { name: 'Supporting authority / citations' }),
    ).toBeInTheDocument()
    expect(view.getAllByText('Overtime shall be distributed equitably.')).toHaveLength(1)

    const popupUser = userEvent.setup({ document: popup.child.document })
    const citationButtons = view.getAllByRole('button', {
      name: /CONTRACT · National Agreement · Article 8 · p\. 12/i,
    })
    await popupUser.click(citationButtons[citationButtons.length - 1])
    expect(
      view.getByRole('dialog', { name: 'Source Details' }),
    ).toBeInTheDocument()
    expect(view.getByText('Controlling contractual language')).toBeInTheDocument()
  })

  it('shows a More information needed Analysis state without Save actions', async () => {
    installApiMock((input) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}/reports/generate`)) {
        return jsonResponse(
          makeGenerateResponse({
            preview: {
              temporary: true,
              persisted: false,
              review_mode: 'read_only',
              editable: false,
              support_status: 'insufficient_evidence',
              steward_message:
                'GrievanceHub does not yet have enough reliable case information and/or supporting authority to produce a grounded Analysis Report.',
              steward_insufficiency: {
                heading: 'More information needed',
                valid_report: false,
                summary:
                  'GrievanceHub does not yet have enough reliable case information and/or supporting authority to produce a grounded Analysis Report.',
                information_still_needed: [
                  'What reason did management give for the action?',
                ],
                evidence_that_would_help: ['Discipline notice'],
                authority_status: null,
                next_steps:
                  'Add the missing information through Ask the AI or upload supporting case material, then generate the Analysis Report again.',
              },
              report_data: null,
              retrieval_gaps: {
                missing_source_types: ['ELM'],
                facts_still_needed: ['x'],
                source_coverage_audit: [{ source_type: 'ELM' }],
              },
            },
          }),
        )
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    fireEvent.click(
      await screen.findByRole('button', { name: 'Generate Analysis Report' }),
    )
    const popupView = within(popup.child.document.body)
    expect(
      await popupView.findByRole('heading', { name: 'More information needed' }),
    ).toBeInTheDocument()
    expect(
      popupView.getAllByText(/Nothing has been saved to this case/i).length,
    ).toBeGreaterThan(0)
    expect(
      popupView.getByText('What reason did management give for the action?'),
    ).toBeInTheDocument()
    expect(popupView.getByText('Discipline notice')).toBeInTheDocument()
    expect(popupView.queryByText('missing_source_types')).not.toBeInTheDocument()
    expect(popupView.queryByText('facts_still_needed')).not.toBeInTheDocument()
    expect(popupView.queryByText('source_coverage_audit')).not.toBeInTheDocument()
    expect(popupView.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
    expect(
      popupView.queryByRole('button', { name: 'Save and Print' }),
    ).not.toBeInTheDocument()
    expect(
      popupView.getByRole('button', { name: 'Return to Case' }),
    ).toBeInTheDocument()
  })

  it('requires confirmation before discarding an Analysis preview', async () => {
    let saveCalls = 0
    installApiMock((input) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}/reports/generate`)) {
        return jsonResponse(makeGenerateResponse())
      }
      if (url.includes('/reports/save-and-print')) {
        saveCalls += 1
        return jsonResponse(makeSaveResponse())
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    await user.click(
      await screen.findByRole('button', { name: 'Generate Analysis Report' }),
    )
    const popupView = within(popup.child.document.body)
    await popupView.findByRole('button', { name: 'Cancel' })
    const popupUser = userEvent.setup({ document: popup.child.document })
    await popupUser.click(popupView.getByRole('button', { name: 'Cancel' }))
    expect(popup.close).not.toHaveBeenCalled()
    await popupUser.click(
      popupView.getByRole('button', { name: 'Keep Reviewing' }),
    )
    expect(popup.close).not.toHaveBeenCalled()
    await popupUser.click(popupView.getByRole('button', { name: 'Cancel' }))
    await popupUser.click(
      popupView.getByRole('button', { name: 'Discard Analysis' }),
    )
    expect(popup.close).toHaveBeenCalledTimes(1)
    expect(saveCalls).toBe(0)
  })

  it('generates Analysis three times without a reload after preview close', async () => {
    let generateCalls = 0
    installApiMock((input) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}/reports/generate`)) {
        generateCalls += 1
        return jsonResponse(makeGenerateResponse())
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    const trigger = await screen.findByRole('button', {
      name: 'Generate Analysis Report',
    })

    for (let expected = 1; expected <= 3; expected += 1) {
      await user.click(trigger)
      const popupView = within(popup.child.document.body)
      await popupView.findByRole('button', { name: 'Cancel' })
      expect(generateCalls).toBe(expected)
      const popupUser = userEvent.setup({ document: popup.child.document })
      await popupUser.click(popupView.getByRole('button', { name: 'Cancel' }))
      await popupUser.click(
        popupView.getByRole('button', { name: 'Discard Analysis' }),
      )
      await waitFor(() => expect(trigger).toBeEnabled())
    }

    expect(popup.open).toHaveBeenCalledTimes(3)
    expect(generateCalls).toBe(3)
  }, 15_000)

  it('clears Analysis loading state after an error and allows retry', async () => {
    let generateCalls = 0
    installApiMock((input) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}/reports/generate`)) {
        generateCalls += 1
        if (generateCalls === 1) {
          return jsonResponse({ detail: 'temporary failure' }, 503)
        }
        return jsonResponse(makeGenerateResponse())
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    const trigger = await screen.findByRole('button', {
      name: 'Generate Analysis Report',
    })

    await user.click(trigger)
    expect(
      await within(popup.child.document.body).findByRole('alert'),
    ).toHaveTextContent('The API returned a server error.')
    await waitFor(() => expect(trigger).toBeEnabled())

    await user.click(trigger)
    expect(
      await within(popup.child.document.body).findByRole('heading', {
        name: /Analysis Report/i,
      }),
    ).toBeInTheDocument()
    expect(generateCalls).toBe(2)
  })

  it('shows API grievance field values in the official preview', async () => {
    installApiMock((input, init) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (
        url.endsWith(`/cases/${SAMPLE_CASE_UUID}/actions`) &&
        init?.method === 'POST'
      ) {
        return jsonResponse(makeGenerateGrievanceResponse())
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    await user.click(
      await screen.findByRole('button', { name: 'Generate Grievance' }),
    )
    const popupView = within(popup.child.document.body)
    expect(
      (await popupView.findAllByDisplayValue('Carrier A')).length,
    ).toBeGreaterThan(0)
    expect(popupView.getByDisplayValue('Mail Handler')).toBeInTheDocument()
    expect(popupView.getAllByDisplayValue('Station A').length).toBeGreaterThan(0)
    expect(popupView.getByDisplayValue('Article 8')).toBeInTheDocument()
    expect(popupView.queryByText(/Step 3/i)).not.toBeInTheDocument()
    const ssn = popupView.getByLabelText(/SSN or Employee ID/i)
    expect(ssn).toHaveValue('')
  })

  it('edits the official Grievance document and confirms Save', async () => {
    const savedBodies: Record<string, unknown>[] = []
    installApiMock((input, init) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (
        url.endsWith(`/cases/${SAMPLE_CASE_UUID}/actions`) &&
        init?.method === 'POST'
      ) {
        return jsonResponse(makeGenerateGrievanceResponse())
      }
      if (
        url.endsWith(`/cases/${SAMPLE_CASE_UUID}/grievances/save-and-print`)
      ) {
        savedBodies.push(JSON.parse(String(init?.body)))
        return jsonResponse({
          ...makeGrievanceSaveResponse(),
          print_ready: false, status: 'saved_pdf_failed',
        })
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    await user.click(
      await screen.findByRole('button', { name: 'Generate Grievance' }),
    )

    const popupView = within(popup.child.document.body)
    const facts = await popupView.findByRole('textbox', {
      name: 'Facts — What Happened',
    })
    expect(
      popupView.getAllByRole('heading', {
        name: 'Official Grievance Worksheet — Step 1',
      }),
    ).toHaveLength(2)
    expect(popupView.queryByText(/Step 3/i)).not.toBeInTheDocument()

    const popupUser = userEvent.setup({ document: popup.child.document })
    await popupUser.clear(facts)
    await popupUser.type(facts, 'Steward-approved facts and contentions.')
    await popupUser.click(popupView.getByRole('button', { name: 'Save' }))
    expect(savedBodies).toHaveLength(0)
    await popupUser.click(
      popupView.getByRole('button', { name: 'Keep Reviewing' }),
    )
    expect(facts).toHaveValue('Steward-approved facts and contentions.')

    await popupUser.click(popupView.getByRole('button', { name: 'Save' }))
    await popupUser.click(
      within(
        popupView.getByRole('alertdialog', { name: 'Save this Grievance?' }),
      ).getByRole('button', { name: 'Save' }),
    )
    await waitFor(() => expect(savedBodies).toHaveLength(1))
    expect(
      (savedBodies[0]!.field_values as Record<string, string>)
        .facts_what_happened,
    ).toBe('Steward-approved facts and contentions.')
    async function confirm(label: 'Save' | 'Save and Print') {
      await popupUser.click(popupView.getByRole('button', { name: label }))
      await popupUser.click(within(popupView.getByRole('alertdialog')).getByRole('button', { name: label }))
    }
    await confirm('Save and Print')
    expect(await popupView.findByText(/PDF unavailable/)).toBeInTheDocument()
    expect(savedBodies[1]!.idempotency_key).toBe(savedBodies[0]!.idempotency_key)
    fireEvent.change(facts, { target: { value: 'Second confirmed revision' } })
    await confirm('Save')
    await waitFor(() => expect(savedBodies).toHaveLength(3))
    expect(savedBodies[2]!.idempotency_key).not.toBe(savedBodies[0]!.idempotency_key)

  }, 10_000)

  it('preserves Grievance edits when Cancel is dismissed', async () => {
    installApiMock((input) => {
      const common = workspaceResponse(input)
      if (common) return common
      const url = String(input)
      if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}/actions`)) {
        return jsonResponse(makeGenerateGrievanceResponse())
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })
    const popup = installPopup()
    const user = userEvent.setup()
    renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
    await user.click(
      await screen.findByRole('button', { name: 'Generate Grievance' }),
    )
    const popupView = within(popup.child.document.body)
    const facts = await popupView.findByRole('textbox', {
      name: 'Facts — What Happened',
    })
    const popupUser = userEvent.setup({ document: popup.child.document })
    await popupUser.clear(facts)
    await popupUser.type(facts, 'Preserved edit')
    await popupUser.click(popupView.getByRole('button', { name: 'Cancel' }))
    await popupUser.click(
      popupView.getByRole('button', { name: 'Keep Reviewing' }),
    )
    expect(facts).toHaveValue('Preserved edit')
    expect(popup.close).not.toHaveBeenCalled()
  })
})


describe('case-isolated document windows', () => {
  const caseB = '22222222-2222-4222-8222-222222222222'
  const kinds = ['Grievance', 'Analysis Report'] as const
  function deferred() {
    let resolve!: (response: Response) => void
    const promise = new Promise<Response>((done) => { resolve = done })
    return { promise, resolve }
  }
  function generated(kind: typeof kinds[number], caseUuid: string) {
    if (kind === 'Grievance') {
      const response = makeGenerateGrievanceResponse({ case_uuid: caseUuid })
      response.grievance_generation!.field_values = { facts_what_happened: `Facts for ${caseUuid}` }
      return response
    }
    const response = makeGenerateResponse({ case_uuid: caseUuid })
    response.preview!.preview_id = `preview-${caseUuid}`
    return response
  }

  it.each(kinds.flatMap((kind) => ['pending generation', 'edited draft', 'pending save'].flatMap((phase) => [true, false].map((cached) => ({ kind, phase, cached })))))(
    '$kind isolates $phase across navigation (cached=$cached)', async ({ kind, phase, cached }) => {
      const generation = deferred()
      const saving = deferred()
      const refreshB = deferred()
      const submissions: { url: string; body: Record<string, unknown> }[] = []
      installApiMock((input, init) => {
        const url = String(input)
        const caseUuid = url.includes(caseB) ? caseB : SAMPLE_CASE_UUID
        if (url.includes('/workspace')) return caseUuid === caseB ? refreshB.promise : jsonResponse(makeWorkspace())
        if (url.includes('/messages')) return jsonResponse(makeMessagesResponse())
        if (url.endsWith('/actions') || url.endsWith('/reports/generate')) {
          return caseUuid === SAMPLE_CASE_UUID && phase === 'pending generation'
            ? generation.promise : jsonResponse(generated(kind, caseUuid))
        }
        if (url.endsWith('/save-and-print')) {
          submissions.push({ url, body: JSON.parse(String(init?.body)) })
          return caseUuid === SAMPLE_CASE_UUID && phase === 'pending save' ? saving.promise
            : jsonResponse(kind === 'Grievance' ? makeGrievanceSaveResponse({ case_uuid: caseUuid }) : makeSaveResponse({ case_uuid: caseUuid }))
        }
        throw new Error(`Unexpected fetch: ${url}`)
      })
      const queryClient = createTestQueryClient()
      if (cached) queryClient.setQueryData(workspaceKeys.detail(caseB), makeWorkspace({ case_uuid: caseB, title: 'Synthetic case B' }))
      const popup = installPopup()
      const app = renderApp({ queryClient, initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
      fireEvent.click(await screen.findByRole('button', { name: `Generate ${kind}` }))
      const view = within(popup.child.document.body)
      const confirm = () => {
        fireEvent.click(view.getByRole('button', { name: 'Save' }))
        fireEvent.click(within(view.getByRole('alertdialog')).getByRole('button', { name: 'Save' }))
      }
      if (phase !== 'pending generation') {
        await view.findByRole('button', { name: 'Save' })
        if (kind === 'Grievance') fireEvent.change(view.getByRole('textbox', { name: 'Facts — What Happened' }), { target: { value: 'Edited A only' } })
        if (phase === 'pending save') {
          confirm()
          await waitFor(() => expect(submissions).toHaveLength(1))
        }
      }
      const actions = screen.getByRole('region', { name: 'Case actions' })
      await act(async () => { await app.router.navigate(`/cases/${caseB}`) })
      if (cached) {
        expect(screen.getByRole('region', { name: 'Case actions' })).toBe(actions)
      } else {
        expect(screen.getByRole('heading', { name: 'Restoring case workspace…' })).toBeInTheDocument()
        await act(async () => { refreshB.resolve(jsonResponse(makeWorkspace({ case_uuid: caseB }))) })
        expect(await screen.findByRole('region', { name: 'Case actions' })).not.toBe(actions)
      }
      expect(screen.getByText(caseB)).toBeInTheDocument()
      await act(async () => {
        generation.resolve(jsonResponse(generated(kind, SAMPLE_CASE_UUID)))
      })
      // If obsolete actions survive, exercise them: this caught actual A-to-B submissions before the fix.
      const staleSave = view.queryByRole('button', { name: 'Save' })
      if (staleSave && !staleSave.hasAttribute('disabled')) {
        confirm()
        await act(async () => { await Promise.resolve() })
      }
      expect(submissions.filter(({ url }) => url.includes(caseB))).toEqual([])
      expect(popup.close).toHaveBeenCalled()
      expect(view.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
      const next = installPopup()
      fireEvent.click(screen.getByRole('button', { name: `Generate ${kind}` }))
      const nextView = within(next.child.document.body)
      await nextView.findByRole('button', { name: 'Save' })
      await act(async () => { saving.resolve(jsonResponse(kind === 'Grievance' ? makeGrievanceSaveResponse() : makeSaveResponse())) })
      expect(nextView.queryByText(/Last saved/)).not.toBeInTheDocument()
      if (kind === 'Grievance') expect(nextView.getByRole('textbox', { name: 'Facts — What Happened' })).toHaveValue(`Facts for ${caseB}`)
      if (kind === 'Grievance') fireEvent.keyDown(next.child, { key: 's', ctrlKey: true })
      else fireEvent.click(nextView.getByRole('button', { name: 'Save' }))
      fireEvent.click(within(nextView.getByRole('alertdialog')).getByRole('button', { name: 'Save' }))
      await waitFor(() => expect(submissions.filter(({ url }) => url.includes(caseB))).toHaveLength(1))
      const bPayload = submissions.at(-1)!.body
      if (kind === 'Grievance') expect((bPayload.field_values as Record<string, string>).facts_what_happened).toBe(`Facts for ${caseB}`)
      else expect((bPayload.preview as Record<string, unknown>).preview_id).toBe(`preview-${caseB}`)
      if (phase === 'pending save') expect(bPayload.idempotency_key).not.toBe(submissions[0].body.idempotency_key)

      await act(async () => { refreshB.resolve(jsonResponse(makeWorkspace({ case_uuid: caseB }))) })
    }, 10_000,
  )


  it.each(kinds.flatMap((kind) => ['generate', 'save', 'pdf'].flatMap((phase) => [false, true].map((fails) => ({ kind, phase, fails })))))(
    '$kind ignores pending $phase after unmount (fails=$fails)', async ({ kind, phase, fails }) => {
      const pending = deferred()
      let pdfRequests = 0
      installApiMock((input) => {
        const common = workspaceResponse(input)
        if (common) return common
        const url = String(input)
        if (url.endsWith('/actions') || url.endsWith('/reports/generate')) return phase === 'generate' ? pending.promise : jsonResponse(generated(kind, SAMPLE_CASE_UUID))
        if (url.endsWith('/save-and-print')) {
          if (phase === 'save') return pending.promise
          return jsonResponse({ ...(kind === 'Grievance' ? makeGrievanceSaveResponse() : makeSaveResponse()), print_ready: true })
        }
        if (url.endsWith('/pdf')) { pdfRequests += 1; return pending.promise }
        throw new Error(`Unexpected fetch: ${url}`)
      })
      const popup = installPopup()
      const app = renderApp({ initialEntries: [`/cases/${SAMPLE_CASE_UUID}`] })
      fireEvent.click(await screen.findByRole('button', { name: `Generate ${kind}` }))
      const view = within(popup.child.document.body)
      if (phase !== 'generate') {
        await view.findByRole('button', { name: 'Save and Print' })
        fireEvent.click(view.getByRole('button', { name: 'Save and Print' }))
        fireEvent.click(within(view.getByRole('alertdialog')).getByRole('button', { name: 'Save and Print' }))
        await waitFor(() => expect(view.getByRole('button', { name: 'Saving and preparing…' })).toBeDisabled())
        if (phase === 'pdf') await waitFor(() => expect(pdfRequests).toBe(1))
      }
      const focuses = popup.focus.mock.calls.length
      app.unmount()
      expect(popup.close).toHaveBeenCalled()
      await act(async () => {
        pending.resolve(fails ? jsonResponse({ detail: 'Obsolete operation failed' }, 500)
          : phase === 'generate' ? jsonResponse(generated(kind, SAMPLE_CASE_UUID))
          : phase === 'save' ? jsonResponse({ ...(kind === 'Grievance' ? makeGrievanceSaveResponse() : makeSaveResponse()), print_ready: true })
          : new Response(new Blob(['synthetic PDF'], { type: 'application/pdf' })))
      })
      expect(popup.focus).toHaveBeenCalledTimes(focuses)
      expect(pdfRequests).toBe(phase === 'pdf' ? 1 : 0)
      expect(view.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument()
      expect(popup.child.document.querySelector('iframe')).toBeNull()
    }, 10_000,
  )
})
