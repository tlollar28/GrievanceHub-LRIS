import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AssistantInteractionResponse } from '../api/types/assistant'
import {
  installApiMock,
  jsonResponse,
  makeGenerateResponse,
  makeListResponse,
  makeVersionListResponse,
  makeWorkspace,
  SAMPLE_CASE_UUID,
} from './savedCasesFixtures'
import { renderApp } from './testUtils'

function installPopup() {
  const frame = document.createElement('iframe')
  document.body.append(frame)
  const child = frame.contentWindow!
  vi.spyOn(child, 'focus').mockImplementation(() => undefined)
  vi.spyOn(child, 'close').mockImplementation(() => undefined)
  const open = vi.spyOn(window, 'open').mockReturnValue(child)
  return open
}

function assistantResponse(): AssistantInteractionResponse {
  return {
    answer: 'The date and employee assignment are still unknown.',
    answer_type: 'missing_evidence',
    citations: [],
    disclosures: [],
    facts_needed: ['Date', 'Employee assignment'],
    retrieval_status: 'empty',
    retrieval_error: false,
    context_mode: 'general',
    context_label: 'General answer',
    current_case_uuid: null,
    case_context_available: false,
    case_context_used: false,
    attachments_used: 0,
  }
}

function installDashboardMock({
  conversionResponse = jsonResponse({
    case_uuid: SAMPLE_CASE_UUID,
    title: 'Overtime rotation concern',
    created: true,
    transferred_turn_count: 1,
    promoted_attachment_count: 1,
    asset_uuids: ['6b3ff60f-d312-4c97-8778-078375383430'],
  }),
}: {
  conversionResponse?: Response | Promise<Response>
} = {}) {
  const bodies: Array<{ url: string; body: Record<string, unknown> }> = []
  const fetchMock = installApiMock((input, init) => {
    const url = String(input)
    const body =
      typeof init?.body === 'string'
        ? (JSON.parse(init.body) as Record<string, unknown>)
        : {}

    if (url.includes('/cases/saved')) {
      return jsonResponse(makeListResponse([]))
    }
    if (url.includes('/assistant/interactions')) {
      bodies.push({ url, body })
      return jsonResponse(assistantResponse())
    }
    if (
      url.endsWith('/assistant/case-conversions') &&
      init?.method === 'POST'
    ) {
      bodies.push({ url, body })
      return conversionResponse
    }
    if (url.includes(`/cases/${SAMPLE_CASE_UUID}/workspace`)) {
      return jsonResponse(
        makeWorkspace({
          case_uuid: SAMPLE_CASE_UUID,
          title: 'Overtime rotation concern',
          initial_question: 'Management assigned overtime out of rotation.',
        }),
      )
    }
    if (
      url.includes(`/cases/${SAMPLE_CASE_UUID}/versions`) &&
      (init?.method ?? 'GET') === 'GET'
    ) {
      return jsonResponse(makeVersionListResponse([]))
    }
    if (
      url.includes(`/cases/${SAMPLE_CASE_UUID}/reports/generate`) &&
      init?.method === 'POST'
    ) {
      bodies.push({ url, body })
      return jsonResponse(makeGenerateResponse())
    }
    throw new Error(`Unexpected fetch: ${url}`)
  })
  return { bodies, fetchMock }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  window.localStorage.clear()
  document.querySelectorAll('iframe').forEach((frame) => frame.remove())
})

describe('W7.3 AI-first Dashboard case conversion', () => {
  it('uses the existing global session and never creates a case from chat alone', async () => {
    const { bodies } = installDashboardMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/dashboard'] })

    const input = await screen.findByLabelText('Message')
    await user.click(screen.getByRole('button', { name: 'Ask the AI' }))
    expect(input).toHaveFocus()

    await user.type(input, 'Management assigned overtime out of rotation.')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('The date and employee assignment are still unknown.')

    expect(
      screen.getByRole('button', { name: 'Create Case from Context' }),
    ).toBeEnabled()
    expect(bodies.map((entry) => entry.url)).toEqual([
      expect.stringContaining('/assistant/interactions'),
    ])

    await user.click(screen.getByRole('link', { name: 'Help' }))
    await screen.findByRole('heading', { name: 'Help' })
    await user.click(screen.getByRole('button', { name: 'Ask the AI' }))
    expect(
      screen.getByText('Management assigned overtime out of rotation.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('The date and employee assignment are still unknown.'),
    ).toBeInTheDocument()
  }, 15_000)

  it('keeps a supported upload transient until the one-click action', async () => {
    const { bodies } = installDashboardMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/dashboard'] })

    await user.upload(
      screen.getByTestId('dashboard-assistant-file-input'),
      new File(['Temporary overtime notes.'], 'notes.txt', {
        type: 'text/plain',
      }),
    )
    const opener = screen.getByRole('button', {
      name: 'Create Case from Context',
    })
    expect(opener).toBeEnabled()
    expect(await screen.findAllByText(/notes\.txt/)).not.toHaveLength(0)
    expect(
      bodies.filter((entry) =>
        entry.url.endsWith('/assistant/case-conversions'),
      ),
    ).toHaveLength(0)
    expect(
      screen.queryByRole('dialog', { name: /Create Case/i }),
    ).not.toBeInTheDocument()
  })

  it('transfers active context, stays in the current tab, and clears the session', async () => {
    const { bodies } = installDashboardMock()
    const open = installPopup()
    const user = userEvent.setup()
    const { router } = renderApp({ initialEntries: ['/dashboard'] })

    await user.type(
      await screen.findByLabelText('Message'),
      'Management assigned overtime out of rotation.',
    )
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('The date and employee assignment are still unknown.')
    await user.upload(
      screen.getByTestId('dashboard-assistant-file-input'),
      new File(['Temporary overtime notes.'], 'notes.txt', {
        type: 'text/plain',
      }),
    )
    await user.click(
      screen.getByRole('button', { name: 'Create Case from Context' }),
    )

    await waitFor(() => {
      expect(router.state.location.pathname).toBe(
        `/cases/${SAMPLE_CASE_UUID}`,
      )
      expect(router.state.location.search).toBe('')
    })
    expect(open).not.toHaveBeenCalled()
    expect(
      bodies.some((entry) =>
        entry.url.endsWith(`/cases/${SAMPLE_CASE_UUID}/reports/generate`),
      ),
    ).toBe(false)
    expect(await screen.findByText(SAMPLE_CASE_UUID)).toBeInTheDocument()
    const conversion = bodies.find((entry) =>
      entry.url.endsWith('/assistant/case-conversions'),
    )
    expect(conversion?.body.turns).toEqual([
      {
        role: 'user',
        content: 'Management assigned overtime out of rotation.',
      },
      {
        role: 'assistant',
        content: 'The date and employee assignment are still unknown.',
      },
    ])
    expect(conversion?.body.attachments).toEqual([])
    expect(conversion?.body.conversation_uuid).toBeTruthy()
    expect(conversion?.body.idempotency_key).toMatch(
      /^[0-9a-f]{8}-[0-9a-f-]{27}$/i,
    )

    await user.click(screen.getByRole('button', { name: 'Ask the AI' }))
    expect(
      screen.queryByText('Management assigned overtime out of rotation.'),
    ).not.toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Create Case from Context' }),
    ).toBeDisabled()
  }, 15_000)

  it('keeps transient context available after a safe conversion error', async () => {
    installDashboardMock({
      conversionResponse: jsonResponse(
        { detail: 'database password leaked' },
        503,
      ),
    })
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/dashboard'] })

    await user.type(await screen.findByLabelText('Message'), 'Overtime issue')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('The date and employee assignment are still unknown.')
    await user.click(
      screen.getByRole('button', { name: 'Create Case from Context' }),
    )

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The API returned a server error.',
    )
    expect(screen.queryByText(/password leaked/i)).not.toBeInTheDocument()
    expect(screen.getByText('Overtime issue')).toBeInTheDocument()
    expect(
      screen.getByRole('button', { name: 'Create Case from Context' }),
    ).toBeEnabled()
  })

  it('disables duplicate submission and announces creation progress', async () => {
    const open = installPopup()
    let resolveConversion!: (response: Response) => void
    const conversionResponse = new Promise<Response>((resolve) => {
      resolveConversion = resolve
    })
    const { bodies } = installDashboardMock({ conversionResponse })
    const user = userEvent.setup()
    const { router } = renderApp({ initialEntries: ['/dashboard'] })

    await user.type(await screen.findByLabelText('Message'), 'Overtime issue')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText('The date and employee assignment are still unknown.')
    const create = screen.getByRole('button', {
      name: 'Create Case from Context',
    })
    await user.click(create)

    expect(
      screen.getByRole('button', { name: 'Creating case...' }),
    ).toBeDisabled()
    expect(
      bodies.filter((entry) =>
        entry.url.endsWith('/assistant/case-conversions'),
      ),
    ).toHaveLength(1)

    resolveConversion(
      jsonResponse({
        case_uuid: SAMPLE_CASE_UUID,
        title: 'Overtime issue',
        created: true,
        transferred_turn_count: 2,
        promoted_attachment_count: 0,
        asset_uuids: [],
      }),
    )
    await waitFor(() =>
      expect(router.state.location.pathname).toBe(`/cases/${SAMPLE_CASE_UUID}`),
    )
    expect(open).not.toHaveBeenCalled()
  })
})
