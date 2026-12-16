import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  SAMPLE_CASE_UUID,
  installApiMock,
  jsonResponse,
  makeListResponse,
  makeVersionListResponse,
  makeWorkspace,
} from './savedCasesFixtures'
import { renderApp } from './testUtils'
import { caseDraftScope, readDraft, writeDraft } from '../drafts/draftPersistence'

function installDeletionMock({ fail = false }: { fail?: boolean } = {}) {
  const deleteCalls: string[] = []
  installApiMock((input, init) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (url.includes(`/cases/${SAMPLE_CASE_UUID}/workspace`)) {
      return jsonResponse(makeWorkspace())
    }
    if (
      url.includes(`/cases/${SAMPLE_CASE_UUID}/versions`) &&
      method === 'GET'
    ) {
      return jsonResponse(makeVersionListResponse([]))
    }
    if (url.includes('/cases/saved')) {
      return jsonResponse(makeListResponse([]))
    }
    if (url.endsWith(`/cases/${SAMPLE_CASE_UUID}`) && method === 'DELETE') {
      deleteCalls.push(url)
      return fail
        ? jsonResponse({ detail: 'internal database details' }, 500)
        : jsonResponse({
            case_uuid: SAMPLE_CASE_UUID,
            deleted: true,
            deleted_row_count: 8,
          })
    }
    throw new Error(`Unexpected fetch: ${url} ${method}`)
  })
  return deleteCalls
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('case deletion', () => {
  it('requires confirmation, supports Escape cancellation, then navigates to Cases', async () => {
    const deleteCalls = installDeletionMock()
    const user = userEvent.setup()
    const { router, queryClient } = renderApp({
      initialEntries: [`/cases/${SAMPLE_CASE_UUID}`],
    })
    const opener = await screen.findByRole('button', { name: 'Delete Case' })
    writeDraft(caseDraftScope(SAMPLE_CASE_UUID), 'Owned draft')
    writeDraft(caseDraftScope('unrelated'), 'Keep this draft')
    queryClient.setQueryData(['caseMessages', 'list', SAMPLE_CASE_UUID, { offset: 50 }], { messages: ['private old page'] })
    queryClient.setQueryData(['caseArtifacts', 'history', SAMPLE_CASE_UUID], { events: ['private history'] })
    queryClient.setQueryData(['caseAssets', 'list', 'unrelated'], { assets: ['keep'] })

    await user.click(opener)
    const dialog = screen.getByRole('alertdialog', {
      name: 'Delete this case?',
    })
    expect(dialog).toBeInTheDocument()
    expect(deleteCalls).toHaveLength(0)
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toHaveFocus()

    await user.keyboard('{Escape}')
    expect(
      screen.queryByRole('alertdialog', { name: 'Delete this case?' }),
    ).not.toBeInTheDocument()
    expect(opener).toHaveFocus()
    expect(deleteCalls).toHaveLength(0)
    expect(readDraft(caseDraftScope(SAMPLE_CASE_UUID))).toBe('Owned draft')

    await user.click(opener)
    await user.click(
      within(
        screen.getByRole('alertdialog', { name: 'Delete this case?' }),
      ).getByRole('button', { name: 'Delete Case' }),
    )
    await waitFor(() => expect(deleteCalls).toHaveLength(1))
    await waitFor(() => expect(router.state.location.pathname).toBe('/cases'))
    expect(readDraft(caseDraftScope(SAMPLE_CASE_UUID))).toBe('')
    expect(readDraft(caseDraftScope('unrelated'))).toBe('Keep this draft')
    expect(queryClient.getQueryCache().findAll({ predicate: (query) => query.queryKey.includes(SAMPLE_CASE_UUID) })).toHaveLength(0)
    expect(queryClient.getQueryData(['caseAssets', 'list', 'unrelated'])).toEqual({ assets: ['keep'] })
    expect(
      await screen.findByText('Case deleted successfully.'),
    ).toHaveAttribute('role', 'status')
  })

  it('shows a safe error and leaves the case open when deletion fails', async () => {
    installDeletionMock({ fail: true })
    const user = userEvent.setup()
    const { router } = renderApp({
      initialEntries: [`/cases/${SAMPLE_CASE_UUID}`],
    })

    await user.click(await screen.findByRole('button', { name: 'Delete Case' }))
    await user.click(
      within(
        screen.getByRole('alertdialog', { name: 'Delete this case?' }),
      ).getByRole('button', { name: 'Delete Case' }),
    )

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'The API returned a server error.',
    )
    expect(screen.queryByText(/internal database details/i)).not.toBeInTheDocument()
    expect(router.state.location.pathname).toBe(`/cases/${SAMPLE_CASE_UUID}`)
  })
})
