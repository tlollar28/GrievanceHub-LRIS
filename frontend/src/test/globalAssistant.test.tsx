import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AssistantInteractionResponse } from '../api/types/assistant'
import {
  installApiMock,
  jsonResponse,
  makeListResponse,
  makeWorkspace,
  SAMPLE_CASE_UUID,
} from './savedCasesFixtures'
import { renderApp } from './testUtils'

function assistantResponse(
  overrides: Partial<AssistantInteractionResponse> = {},
): AssistantInteractionResponse {
  return {
    answer: 'A grievance is a dispute about rights under the agreement.',
    answer_type: 'fact',
    citations: [],
    disclosures: [],
    facts_needed: [],
    retrieval_status: 'empty',
    retrieval_error: false,
    context_mode: 'general',
    context_label: 'General answer',
    current_case_uuid: null,
    case_context_available: false,
    case_context_used: false,
    attachments_used: 0,
    ...overrides,
  }
}

function installShellMock(
  assistantHandler: (
    input: RequestInfo | URL,
    init?: RequestInit,
  ) => Response | Promise<Response> = () =>
    jsonResponse(assistantResponse()),
) {
  return installApiMock((input, init) => {
    const url = String(input)
    if (url.includes('/cases/saved')) {
      return jsonResponse(makeListResponse([]))
    }
    if (url.includes(`/cases/${SAMPLE_CASE_UUID}/workspace`)) {
      return jsonResponse(makeWorkspace())
    }
    if (url.includes('/assistant/interactions')) {
      return assistantHandler(input, init)
    }
    throw new Error(`Unexpected fetch: ${url}`)
  })
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('global assistant', () => {
  it('is mounted globally and restores trigger focus after Escape', async () => {
    installShellMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/help'] })

    const trigger = await screen.findByRole('button', { name: 'Ask the AI' })
    await user.click(trigger)

    const dialog = screen.getByRole('dialog', { name: 'Ask the AI' })
    expect(dialog).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Close' })).toHaveFocus()
    expect(
      screen.queryByText('General workspace — saved in Chat History, not a case'),
    ).not.toBeInTheDocument()

    await user.keyboard('{Escape}')
    expect(screen.queryByRole('dialog', { name: 'Ask the AI' })).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('shows current-case availability without claiming the case was used', async () => {
    installShellMock()
    const user = userEvent.setup()
    renderApp({
      initialEntries: [`/cases/${SAMPLE_CASE_UUID}`],
    })

    await screen.findByRole('heading', { name: 'Ask the AI' })
    await user.click(screen.getByRole('button', { name: 'Ask the AI' }))

    expect(
      screen.queryByText('Current case available — not used automatically'),
    ).not.toBeInTheDocument()
  })

  it('announces loading and renders a safe assistant response', async () => {
    let resolveRequest: ((response: Response) => void) | undefined
    installShellMock(
      () =>
        new Promise<Response>((resolve) => {
          resolveRequest = resolve
        }),
    )
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/help'] })

    await user.click(await screen.findByRole('button', { name: 'Ask the AI' }))
    await user.type(
      screen.getByLabelText('Message'),
      'What is a grievance?',
    )
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(screen.getByText('Assistant is responding…')).toHaveAttribute(
      'role',
      'status',
    )
    resolveRequest?.(
      jsonResponse(
        assistantResponse({
          answer: 'A grievance is an alleged contract violation.',
        }),
      ),
    )

    expect(
      await screen.findByText('A grievance is an alleged contract violation.'),
    ).toBeInTheDocument()
    expect(
      screen.getByText('General answer — current case not used'),
    ).toBeInTheDocument()
  })

  it('keeps transient history across route navigation without creating a case', async () => {
    const fetchMock = installShellMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/dashboard'] })

    await user.type(
      await screen.findByLabelText('Message'),
      'What is a grievance?',
    )
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText(
      'A grievance is a dispute about rights under the agreement.',
    )
    await user.click(screen.getByRole('link', { name: 'Help' }))
    await screen.findByRole('heading', { name: 'Help' })
    await user.click(screen.getByRole('button', { name: 'Ask the AI' }))

    expect(
      screen.getByText('A grievance is a dispute about rights under the agreement.'),
    ).toBeInTheDocument()
    const postUrls = fetchMock.mock.calls
      .filter(([, init]) => init?.method === 'POST')
      .map(([input]) => String(input))
    expect(postUrls.some((url) => url.includes('/assistant/interactions'))).toBe(true)
    expect(postUrls.some((url) => /\/cases(?:\/|$)/.test(url))).toBe(false)
    expect(postUrls.some((url) => url.includes('/assistant/case-conversions'))).toBe(
      false,
    )
  })

  it('attaches bounded text and supported photos without opening the file picker from +', async () => {
    let requestBody: Record<string, unknown> | undefined
    installShellMock((_input, init) => {
      requestBody = JSON.parse(String(init?.body)) as Record<string, unknown>
      return jsonResponse(assistantResponse({ attachments_used: 1 }))
    })
    const user = userEvent.setup({ applyAccept: false })
    renderApp({ initialEntries: ['/dashboard'] })

    const more = await screen.findByRole('button', { name: 'More actions' })
    const fileInput = screen.getByTestId('dashboard-assistant-file-input')
    expect(fileInput).not.toHaveFocus()
    await user.click(more)
    expect(screen.getByRole('menu', { name: 'More actions' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Attach File' })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Photos' })).toBeInTheDocument()
    expect(
      screen.getByRole('menuitem', { name: 'Start New Conversation' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('menuitem', { name: 'Discard Conversation' }),
    ).toBeInTheDocument()

    const input = screen.getByTestId('dashboard-assistant-file-input')
    await user.upload(
      input,
      new File(['Temporary overtime note'], 'notes.txt', {
        type: 'text/plain',
      }),
    )
    expect(await screen.findAllByText(/notes\.txt/)).not.toHaveLength(0)

    await user.type(screen.getByLabelText('Message'), 'Summarize this note.')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await waitFor(() => expect(requestBody).toBeDefined())
    expect(requestBody?.attachments).toEqual([])

    await user.upload(
      input,
      new File(['pixels'], 'photo.png', { type: 'image/png' }),
    )
    expect(await screen.findAllByText(/photo\.png/)).not.toHaveLength(0)
  })

  it('shows normalized API errors without exposing server details', async () => {
    installShellMock(() =>
      jsonResponse({ detail: 'database password leaked' }, 503),
    )
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/dashboard'] })

    await user.click(await screen.findByRole('button', { name: 'Ask the AI' }))
    await user.type(screen.getByLabelText('Message'), 'Question')
    await user.click(screen.getByRole('button', { name: 'Send' }))

    expect(
      await screen.findByRole('alert', { name: '' }),
    ).toHaveTextContent('The API returned a server error.')
    expect(screen.queryByText(/password leaked/i)).not.toBeInTheDocument()
  })

  it('shows Start New and Discard inside the global More actions menu only', async () => {
    installShellMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/dashboard'] })

    await user.click(await screen.findByRole('button', { name: 'More actions' }))
    expect(
      screen.getByRole('menuitem', { name: 'Start New Conversation' }),
    ).toBeInTheDocument()
    expect(
      screen.getByRole('menuitem', { name: 'Discard Conversation' }),
    ).toBeInTheDocument()
  })

  it('resets an empty Start New Conversation without confirmation', async () => {
    installShellMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/help'] })

    await user.click(await screen.findByRole('button', { name: 'Ask the AI' }))
    expect(screen.getByRole('dialog', { name: 'Ask the AI' })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Start New Conversation' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Ask the AI' })).toBeInTheDocument()
    expect(screen.getByLabelText('Message')).toHaveFocus()
  })

  it('starts a new conversation without confirmation after messages exist', async () => {
    const fetchMock = installShellMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/help'] })

    await user.click(await screen.findByRole('button', { name: 'Ask the AI' }))
    await user.type(screen.getByLabelText('Message'), 'What is a grievance?')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText(
      'A grievance is a dispute about rights under the agreement.',
    )

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Start New Conversation' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(
      screen.queryByText(
        'A grievance is a dispute about rights under the agreement.',
      ),
    ).not.toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Ask the AI' })).toBeInTheDocument()
    expect(screen.getByLabelText('Message')).toHaveValue('')
    expect(
      screen.queryByRole('button', { name: 'Create Case from Context' }),
    ).toBeDisabled()
    const postUrls = fetchMock.mock.calls
      .filter(([, init]) => init?.method === 'POST')
      .map(([input]) => String(input))
    expect(postUrls.some((url) => url.includes('/assistant/conversations/new'))).toBe(
      true,
    )
    expect(postUrls.some((url) => url.includes('/assistant/case-conversions'))).toBe(
      false,
    )
  })

  it('discards a floating conversation after confirmation and closes the popup', async () => {
    const fetchMock = installShellMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/help'] })

    await user.click(await screen.findByRole('button', { name: 'Ask the AI' }))
    await user.type(screen.getByLabelText('Message'), 'Unrelated question')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText(
      'A grievance is a dispute about rights under the agreement.',
    )

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Discard Conversation' }))
    await user.click(
      within(
        screen.getByRole('alertdialog', { name: 'Discard this conversation?' }),
      ).getByRole('button', { name: 'Keep Conversation' }),
    )
    expect(
      screen.getByText(
        'A grievance is a dispute about rights under the agreement.',
      ),
    ).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Discard Conversation' }))
    await user.click(
      within(
        screen.getByRole('alertdialog', { name: 'Discard this conversation?' }),
      ).getByRole('button', { name: 'Discard Conversation' }),
    )
    expect(screen.queryByRole('dialog', { name: 'Ask the AI' })).not.toBeInTheDocument()
    const postUrls = fetchMock.mock.calls
      .filter(([, init]) => init?.method === 'POST')
      .map(([input]) => String(input))
    expect(postUrls.some((url) => url.includes('/assistant/case-conversions'))).toBe(
      false,
    )
  })

  it('clears the same shared transient session from the floating assistant', async () => {
    installShellMock()
    const user = userEvent.setup()
    renderApp({ initialEntries: ['/dashboard'] })

    await user.type(
      await screen.findByLabelText('Message'),
      'What is a grievance?',
    )
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await screen.findByText(
      'A grievance is a dispute about rights under the agreement.',
    )
    await user.click(screen.getByRole('link', { name: 'Help' }))
    await screen.findByRole('heading', { name: 'Help' })
    await user.click(screen.getByRole('button', { name: 'Ask the AI' }))
    expect(
      screen.getByText(
        'A grievance is a dispute about rights under the agreement.',
      ),
    ).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'More actions' }))
    await user.click(screen.getByRole('menuitem', { name: 'Start New Conversation' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(
      screen.queryByText(
        'A grievance is a dispute about rights under the agreement.',
      ),
    ).not.toBeInTheDocument()
  })
})
