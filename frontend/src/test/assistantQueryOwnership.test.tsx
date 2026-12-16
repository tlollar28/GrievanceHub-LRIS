import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import * as api from '../api/chatHistory'
import type { ActiveConversationResponse, GlobalAttachmentSummary } from '../api/types/chatHistory'
import { useAssistantConversation } from '../features/assistant/useAssistantConversation'

vi.mock('../api/chatHistory', () => ({
  fetchStewardSession: vi.fn(), fetchActiveConversation: vi.fn(),
  startNewConversation: vi.fn(), activateConversation: vi.fn(),
  discardActiveConversation: vi.fn(), deleteConversationAttachment: vi.fn(),
}))

function deferred<T>() {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail })
  return { promise, resolve, reject }
}
const attachment: GlobalAttachmentSummary = {
  attachment_uuid: 'attachment-a', filename: 'evidence.txt', mime_type: 'text/plain',
  file_size: 12, kind: 'file', status: 'ready',
}
function active(uuid: string | null, attachments: GlobalAttachmentSummary[] = []): ActiveConversationResponse {
  return {
    conversation: uuid ? {
      conversation_uuid: uuid, title: uuid, title_source: 'fallback', preview: null,
      pinned: false, status: 'active', converted_case_uuid: null, converted_case_id: null,
      created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
      message_count: 0, attachment_count: attachments.length,
    } : null,
    messages: [], attachments,
  }
}
function setup(client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })) {
  const view = renderHook(() => useAssistantConversation(), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  })
  return { ...view, client }
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(api.fetchStewardSession).mockResolvedValue({ identity_kind: 'test', ready: true })
  vi.mocked(api.fetchActiveConversation).mockResolvedValue(active('a'))
})

describe('assistant query ownership', () => {
  it('deduplicates concurrent first-conversation creation after recovery', async () => {
    vi.mocked(api.fetchActiveConversation).mockResolvedValue(active(null))
    vi.mocked(api.startNewConversation).mockResolvedValue(active('created'))
    const { result } = setup()
    await act(async () => {
      expect(await Promise.all([result.current.ensureConversation(), result.current.ensureConversation()])).toEqual(['created', 'created'])
    })
    expect(api.startNewConversation).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(result.current.conversationUuid).toBe('created'))
  })

  it('prevents a late recovery read from replacing an explicit selection', async () => {
    const recovery = deferred<ActiveConversationResponse>()
    vi.mocked(api.fetchActiveConversation).mockReturnValue(recovery.promise)
    vi.mocked(api.activateConversation).mockResolvedValue(active('selected'))
    const { result } = setup()
    await waitFor(() => expect(api.fetchActiveConversation).toHaveBeenCalled())
    await act(async () => { await result.current.select({ kind: 'open', uuid: 'selected' }) })
    await act(async () => { recovery.resolve(active('old')) })
    await waitFor(() => expect(result.current.conversationUuid).toBe('selected'))
  })

  it('serializes active-pointer writes and keeps the newest selection', async () => {
    const first = deferred<ActiveConversationResponse>()
    vi.mocked(api.activateConversation).mockImplementation((uuid) => uuid === 'first' ? first.promise : Promise.resolve(active(uuid)))
    const { result } = setup()
    await waitFor(() => expect(result.current.conversationUuid).toBe('a'))
    let one!: Promise<ActiveConversationResponse | null>
    let two!: Promise<ActiveConversationResponse | null>
    act(() => {
      one = result.current.select({ kind: 'open', uuid: 'first' })
      two = result.current.select({ kind: 'open', uuid: 'second' })
    })
    await waitFor(() => expect(api.activateConversation).toHaveBeenCalledWith('first'))
    expect(api.activateConversation).not.toHaveBeenCalledWith('second')
    await act(async () => { first.resolve(active('first')); await Promise.all([one, two]) })
    await waitFor(() => expect(result.current.conversationUuid).toBe('second'))
  })

  it('reconciles the committed first selection when the queued second selection fails', async () => {
    const first = deferred<ActiveConversationResponse>()
    const second = deferred<ActiveConversationResponse>()
    let backendActive = 'a'
    vi.mocked(api.fetchActiveConversation).mockImplementation(async () => active(backendActive))
    vi.mocked(api.activateConversation).mockImplementation((uuid) => uuid === 'b' ? first.promise : second.promise)
    const { result, client } = setup()
    await waitFor(() => expect(result.current.conversationUuid).toBe('a'))
    const selectionError = new Error('Conversation C was deleted')
    let one!: Promise<ActiveConversationResponse | null>
    let two!: Promise<unknown>
    act(() => {
      one = result.current.select({ kind: 'open', uuid: 'b' })
      two = result.current.select({ kind: 'open', uuid: 'c' }).catch((error: unknown) => error)
    })
    await waitFor(() => expect(api.activateConversation).toHaveBeenCalledWith('b'))
    expect(api.activateConversation).not.toHaveBeenCalledWith('c')
    await act(async () => {
      backendActive = 'b'
      first.resolve(active(backendActive))
      expect(await one).toBeNull()
    })
    await waitFor(() => expect(api.activateConversation).toHaveBeenCalledWith('c'))
    await act(async () => {
      second.reject(selectionError)
      expect(await two).toBe(selectionError)
    })
    await waitFor(() => expect(result.current.conversationUuid).toBe(backendActive))
    expect(api.fetchActiveConversation).toHaveBeenCalledTimes(2)
    expect(client.getQueriesData({ queryKey: ['assistant-conversation'] }).map(([, state]) => state))
      .toEqual([expect.objectContaining({ conversationUuid: 'b' })])
  })

  it('does not let a late failure reconciliation replace a newer successful selection', async () => {
    const canonical = deferred<ActiveConversationResponse>()
    vi.mocked(api.fetchActiveConversation).mockResolvedValueOnce(active('a')).mockReturnValueOnce(canonical.promise)
    const selectionError = new Error('Selection failed')
    vi.mocked(api.activateConversation).mockRejectedValueOnce(selectionError).mockResolvedValueOnce(active('d'))
    const { result, client } = setup()
    await waitFor(() => expect(result.current.conversationUuid).toBe('a'))
    let failed!: Promise<unknown>
    act(() => { failed = result.current.select({ kind: 'open', uuid: 'c' }).catch((error: unknown) => error) })
    await waitFor(() => expect(api.fetchActiveConversation).toHaveBeenCalledTimes(2))
    await act(async () => { await result.current.select({ kind: 'open', uuid: 'd' }) })
    await waitFor(() => expect(result.current.conversationUuid).toBe('d'))
    await act(async () => {
      canonical.resolve(active('b'))
      expect(await failed).toBe(selectionError)
    })
    expect(result.current.conversationUuid).toBe('d')
    expect(client.getQueriesData({ queryKey: ['assistant-conversation'] }).map(([, state]) => state))
      .toEqual([expect.objectContaining({ conversationUuid: 'd' })])
  })

  it('does not restore an unmounted session from a late failure reconciliation', async () => {
    const canonical = deferred<ActiveConversationResponse>()
    vi.mocked(api.fetchActiveConversation).mockResolvedValueOnce(active('a'))
      .mockReturnValueOnce(canonical.promise).mockResolvedValue(active('new-steward'))
    const selectionError = new Error('Selection failed')
    vi.mocked(api.activateConversation).mockRejectedValue(selectionError)
    const old = setup()
    await waitFor(() => expect(old.result.current.conversationUuid).toBe('a'))
    const oldKey = old.client.getQueryCache().find({ queryKey: ['assistant-conversation'], exact: false })!.queryKey
    let failed!: Promise<unknown>
    act(() => { failed = old.result.current.select({ kind: 'open', uuid: 'c' }).catch((error: unknown) => error) })
    await waitFor(() => expect(api.fetchActiveConversation).toHaveBeenCalledTimes(2))
    old.unmount()
    const next = setup(old.client)
    await waitFor(() => expect(next.result.current.conversationUuid).toBe('new-steward'))
    await waitFor(() => expect(old.client.getQueryData(oldKey)).toBeUndefined())
    await act(async () => {
      canonical.resolve(active('private-old'))
      expect(await failed).toBe(selectionError)
    })
    expect(next.result.current.conversationUuid).toBe('new-steward')
    expect(old.client.getQueryData(oldKey)).toBeUndefined()
  })

  it('preserves the selection error when canonical reconciliation also fails', async () => {
    vi.mocked(api.fetchActiveConversation).mockResolvedValueOnce(active('a'))
      .mockRejectedValueOnce(new Error('Canonical read failed'))
    const selectionError = new Error('Selection failed')
    vi.mocked(api.activateConversation).mockRejectedValue(selectionError)
    const { result } = setup()
    await waitFor(() => expect(result.current.conversationUuid).toBe('a'))
    await act(async () => {
      await expect(result.current.select({ kind: 'open', uuid: 'c' })).rejects.toBe(selectionError)
    })
    expect(api.fetchActiveConversation).toHaveBeenCalledTimes(2)
    expect(result.current.conversationUuid).toBe('a')
  })

  it('does not append old replies or uploads to a newly opened conversation', async () => {
    vi.mocked(api.activateConversation).mockResolvedValue(active('b'))
    const { result } = setup()
    await waitFor(() => expect(result.current.conversationUuid).toBe('a'))
    await act(async () => { await result.current.select({ kind: 'open', uuid: 'b' }) })
    act(() => {
      result.current.appendMessage('a', { id: 'old', role: 'assistant', content: 'Old reply' })
      result.current.recordAttachment('a', attachment)
    })
    expect(result.current.messages).toEqual([])
    expect(result.current.attachments).toEqual([])
  })

  it('retains an attachment when server deletion fails and removes it only on success', async () => {
    vi.mocked(api.fetchActiveConversation).mockResolvedValue(active('a', [attachment]))
    vi.mocked(api.deleteConversationAttachment).mockRejectedValueOnce(new Error('Delete failed')).mockResolvedValueOnce(undefined)
    const { result } = setup()
    await waitFor(() => expect(result.current.attachments).toHaveLength(1))
    await act(async () => { await expect(result.current.removeAttachment('a', attachment.attachment_uuid)).rejects.toThrow('Delete failed') })
    expect(result.current.attachments).toHaveLength(1)
    await act(async () => { await result.current.removeAttachment('a', attachment.attachment_uuid) })
    await waitFor(() => expect(result.current.attachments).toEqual([]))
  })

  it('isolates remounted steward sessions even when the query client is reused', async () => {
    const late = deferred<ActiveConversationResponse>()
    vi.mocked(api.activateConversation).mockReturnValue(late.promise)
    const old = setup()
    await waitFor(() => expect(old.result.current.conversationUuid).toBe('a'))
    let pending!: Promise<ActiveConversationResponse | null>
    act(() => { pending = old.result.current.select({ kind: 'open', uuid: 'private-old' }) })
    await waitFor(() => expect(api.activateConversation).toHaveBeenCalled())
    old.unmount()
    vi.mocked(api.fetchActiveConversation).mockResolvedValue(active('new-steward'))
    const next = setup(old.client)
    await waitFor(() => expect(next.result.current.conversationUuid).toBe('new-steward'))
    await act(async () => { late.resolve(active('private-old')); await pending })
    expect(next.result.current.conversationUuid).toBe('new-steward')
    expect(next.result.current.messages).toEqual([])
  })

  it('reloads server state after an active conversation is deleted elsewhere', async () => {
    const { result } = setup()
    await waitFor(() => expect(result.current.conversationUuid).toBe('a'))
    vi.mocked(api.fetchActiveConversation).mockResolvedValue(active(null))
    await act(async () => { await result.current.reload() })
    await waitFor(() => expect(result.current.conversationUuid).toBeNull())
    expect(result.current.messages).toEqual([])
  })
})
