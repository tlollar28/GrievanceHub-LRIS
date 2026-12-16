import { useQuery } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  bulkDeleteConversations,
  listChatHistory,
  restoreConversations,
  updateConversation,
} from '../../api/chatHistory'
import type {
  ChatHistorySort,
} from '../../api/types/chatHistory'
import { ApiError } from '../../api/client'
import { ActionMenu } from '../ui/ActionMenu'
import { EmptyState } from '../ui/EmptyState'
import { Icon } from '../ui/Icon'
import { RelativeTimestamp } from '../ui/RelativeTimestamp'
import { useToast } from '../ui/useToast'
import { ConfirmActionDialog } from '../ConfirmActionDialog'
import { useGlobalAssistantSession } from './useGlobalAssistantSession'
import styles from './ChatHistoryPanel.module.css'

const SORT_OPTIONS: { value: ChatHistorySort; label: string }[] = [
  { value: 'recently_updated', label: 'Recently updated' },
  { value: 'newest_created', label: 'Newest created' },
  { value: 'oldest', label: 'Oldest' },
  { value: 'title', label: 'Title' },
]

const PREFS_KEY = 'gh.ui.chatHistory'

function readPrefs() {
  try {
    const raw = window.localStorage.getItem(PREFS_KEY)
    if (!raw) return { open: true, width: 20, sort: 'recently_updated' as ChatHistorySort }
    return JSON.parse(raw) as {
      open: boolean
      width: number
      sort: ChatHistorySort
    }
  } catch {
    return { open: true, width: 20, sort: 'recently_updated' as ChatHistorySort }
  }
}

export function ChatHistoryPanel() {
  const session = useGlobalAssistantSession()
  const toast = useToast()
  const prefs = readPrefs()
  const [open, setOpen] = useState(prefs.open)
  const [width, setWidth] = useState(prefs.width)
  const [sort, setSort] = useState<ChatHistorySort>(prefs.sort)
  const [search, setSearch] = useState('')
  const history = useQuery({
    queryKey: [...session.historyQueryKey, { search, sort }],
    queryFn: ({ signal }) => listChatHistory({ search, sort }, signal),
    retry: false,
    gcTime: 0,
  })
  const items = useMemo(() => history.data?.items ?? [], [history.data?.items])
  const loading = history.isFetching
  const error = history.error
    ? history.error instanceof ApiError ? history.error.message : 'Unable to load Chat History.'
    : null
  const [selecting, setSelecting] = useState(false)
  const [selected, setSelected] = useState<Set<string>>(new Set())
  const [confirmCount, setConfirmCount] = useState<number | null>(null)
  const [renameId, setRenameId] = useState<string | null>(null)
  const [renameValue, setRenameValue] = useState('')

  useEffect(() => {
    window.localStorage.setItem(
      PREFS_KEY,
      JSON.stringify({ open, width, sort }),
    )
  }, [open, width, sort])

  const allSelected = items.length > 0 && selected.size === items.length

  const desktop =
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(min-width: 64rem)').matches

  const body = useMemo(() => {
    if (loading) {
      return <p role="status">Loading Chat History…</p>
    }
    if (error) {
      return (
        <div role="alert">
          <p>{error}</p>
          <button type="button" onClick={() => session.refreshHistory()}>
            Retry
          </button>
        </div>
      )
    }
    if (items.length === 0) {
      return <EmptyState>No previous conversations yet.</EmptyState>
    }
    return (
      <ul className={styles.list}>
        {items.map((item) => (
          <li
            key={item.conversation_uuid}
            className={`${styles.row} ${item.conversation_uuid === session.conversationUuid ? styles.active : ''}`}
            onContextMenu={(event) => {
              event.preventDefault()
              document
                .getElementById(`history-menu-${item.conversation_uuid}`)
                ?.querySelector('button')
                ?.click()
            }}
          >
            {selecting ? (
              <input
                type="checkbox"
                checked={selected.has(item.conversation_uuid)}
                aria-label={`Select ${item.title}`}
                onChange={(event) => {
                  setSelected((current) => {
                    const next = new Set(current)
                    if (event.target.checked) next.add(item.conversation_uuid)
                    else next.delete(item.conversation_uuid)
                    return next
                  })
                }}
              />
            ) : null}
            <button
              type="button"
              className={styles.openButton}
              onClick={() => void session.openConversation(item.conversation_uuid)}
            >
              <strong>
                {item.pinned ? 'Pinned · ' : ''}
                {item.title}
              </strong>
              <span>
                <RelativeTimestamp value={item.updated_at} />
                {item.preview ? ` · ${item.preview}` : ''}
              </span>
              {item.converted_case_id ? (
                <Link
                  to={`/cases/${item.converted_case_uuid}`}
                  onClick={(event) => event.stopPropagation()}
                >
                  Converted to Case {item.converted_case_id}
                </Link>
              ) : null}
            </button>
            <span id={`history-menu-${item.conversation_uuid}`}>
              <ActionMenu
                label="More options"
                align="end"
                items={[
                  {
                    id: 'open',
                    label: 'Open / Continue',
                    onSelect: () => void session.openConversation(item.conversation_uuid),
                  },
                  {
                    id: 'rename',
                    label: 'Rename',
                    icon: 'pencil',
                    onSelect: () => {
                      setRenameId(item.conversation_uuid)
                      setRenameValue(item.title)
                    },
                  },
                  {
                    id: 'pin',
                    label: item.pinned ? 'Unpin' : 'Pin',
                    icon: 'pin',
                    onSelect: () => {
                      void updateConversation(item.conversation_uuid, {
                        pinned: !item.pinned,
                      }).then(() => session.refreshHistory())
                    },
                  },
                  {
                    id: 'delete',
                    label: 'Delete',
                    icon: 'trash',
                    destructive: true,
                    onSelect: () => {
                      setSelected(new Set([item.conversation_uuid]))
                      setConfirmCount(1)
                    },
                  },
                ]}
              />
            </span>
          </li>
        ))}
      </ul>
    )
  }, [error, items, loading, selecting, selected, session])

  return (
    <aside
      className={`${styles.panel} ${open ? '' : styles.collapsed}`}
      style={desktop && open ? { width: `${width}rem` } : undefined}
      aria-labelledby="chat-history-heading"
    >
      <header className={styles.header}>
        <h2 id="chat-history-heading">Chat History</h2>
        <button
          type="button"
          onClick={() => setOpen((current) => !current)}
          aria-expanded={open}
        >
          {open ? 'Hide' : 'Show'}
        </button>
      </header>
      {open ? (
        <>
          <div className={styles.tools}>
            <label className={styles.search}>
              <Icon name="search" />
              <span className={styles.visuallyHidden}>Search Chat History</span>
              <input
                type="search"
                value={search}
                placeholder="Search Chat History"
                onChange={(event) => setSearch(event.target.value)}
              />
            </label>
            <label>
              <span className={styles.visuallyHidden}>Sort</span>
              <span className={styles.sortField}>
                <Icon name="sort" />
                <select
                value={sort}
                aria-label="Sort Chat History"
                onChange={(event) => setSort(event.target.value as ChatHistorySort)}
              >
                {SORT_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              </span>
            </label>
          </div>
          {selecting ? (
            <div className={styles.bulk}>
              <span>{selected.size} selected</span>
              <button
                type="button"
                onClick={() =>
                  setSelected(allSelected ? new Set() : new Set(items.map((item) => item.conversation_uuid)))
                }
              >
                {allSelected ? 'Clear' : 'Select All'}
              </button>
              <button
                type="button"
                disabled={selected.size === 0}
                onClick={() => setConfirmCount(selected.size)}
              >
                Delete Selected
              </button>
              <button
                type="button"
                onClick={() => {
                  setSelecting(false)
                  setSelected(new Set())
                }}
              >
                Cancel Selection
              </button>
            </div>
          ) : (
            <button type="button" className={styles.selectToggle} onClick={() => setSelecting(true)}>
              Select
            </button>
          )}
          {body}
          {desktop ? (
            <button
              type="button"
              className={styles.resizer}
              aria-label="Resize Chat History"
              onMouseDown={(event) => {
                const startX = event.clientX
                const startWidth = width
                function onMove(move: MouseEvent) {
                  const next = Math.min(28, Math.max(16, startWidth + (startX - move.clientX) / 16))
                  setWidth(next)
                }
                function onUp() {
                  window.removeEventListener('mousemove', onMove)
                  window.removeEventListener('mouseup', onUp)
                }
                window.addEventListener('mousemove', onMove)
                window.addEventListener('mouseup', onUp)
              }}
            />
          ) : null}
        </>
      ) : null}
      {renameId ? (
        <form
          className={styles.rename}
          onSubmit={(event) => {
            event.preventDefault()
            void updateConversation(renameId, { title: renameValue }).then(() => {
              toast.notify('Conversation renamed', { tone: 'success' })
              setRenameId(null)
              session.refreshHistory()
            })
          }}
        >
          <label>
            Rename conversation
            <input
              value={renameValue}
              onChange={(event) => setRenameValue(event.target.value)}
            />
          </label>
          <button type="submit">Save</button>
          <button type="button" onClick={() => setRenameId(null)}>
            Cancel
          </button>
        </form>
      ) : null}
      <ConfirmActionDialog
        open={confirmCount != null}
        title="Delete conversations?"
        description={`This will remove ${confirmCount ?? 0} conversation${(confirmCount ?? 0) === 1 ? '' : 's'} from Chat History. Cases created from these chats are not deleted.`}
        dismissLabel="Cancel"
        confirmLabel="Delete Selected"
        busyLabel="Deleting…"
        destructive
        onDismiss={() => setConfirmCount(null)}
        onConfirm={() => {
          const ids = Array.from(selected)
          void bulkDeleteConversations(ids).then((result) => {
            setConfirmCount(null)
            setSelecting(false)
            setSelected(new Set())
            session.refreshHistory()
            toast.notify(`${result.deleted_count} conversations deleted`, {
              tone: 'info',
              action: {
                label: 'Undo',
                onSelect: () => {
                  void restoreConversations(result.conversation_uuids).then(() => {
                    toast.notify('Conversations restored')
                    session.refreshHistory()
                  })
                },
              },
            })
          })
        }}
      />
    </aside>
  )
}
