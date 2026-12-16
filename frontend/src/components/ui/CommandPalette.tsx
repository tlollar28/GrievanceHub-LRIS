import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { listChatHistory } from '../../api/chatHistory'
import { listSavedCases } from '../../api/savedCases'
import { useGlobalAssistantSession } from '../assistant/useGlobalAssistantSession'
import { useModalDialogFocus } from '../useModalDialogFocus'
import { useShortcutRegistry } from '../../shortcuts/registry'
import { useToast } from './useToast'
import { readRecentCases } from './recentCases'
import styles from './ui.module.css'

type PaletteItem = {
  id: string
  label: string
  group: string
  run: () => void
}

function clickNamedButton(name: string): void {
  const match = Array.from(document.querySelectorAll('button')).find(
    (button) => button.textContent?.trim() === name && !button.disabled,
  )
  match?.click()
}

export function CommandPalette() {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [items, setItems] = useState<PaletteItem[]>([])
  const [active, setActive] = useState(0)
  const navigate = useNavigate()
  const location = useLocation()
  const assistant = useGlobalAssistantSession()
  const toast = useToast()
  const dialogRef = useModalDialogFocus({
    open,
    onClose: () => setOpen(false),
  })
  const caseMatch = location.pathname.match(/^\/cases\/([^/]+)/)
  const caseUuid = caseMatch?.[1]

  useEffect(() => {
    if (open) void load('')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  useShortcutRegistry([
    {
      id: 'palette',
      combo: 'mod+k',
      run: () => {
        setOpen(true)
        setQuery('')
      },
    },
  ])

  async function load(nextQuery: string) {
    const navigation: PaletteItem[] = [
      { id: 'dash', label: 'Dashboard', group: 'Navigation', run: () => navigate('/dashboard') },
      { id: 'cases', label: 'Cases', group: 'Navigation', run: () => navigate('/cases') },
      { id: 'help', label: 'Help', group: 'Navigation', run: () => navigate('/help') },
      {
        id: 'ask',
        label: 'Open Ask the AI',
        group: 'Global assistant',
        run: () => assistant.openAssistant(),
      },
      {
        id: 'new',
        label: 'Start New Conversation',
        group: 'Global assistant',
        run: () => assistant.requestStartNewConversation(),
      },
    ]
    const recent = readRecentCases().map((item) => ({
      id: `recent-${item.uuid}`,
      label: item.title,
      group: 'Recent cases',
      run: () => navigate(`/cases/${item.uuid}`),
    }))
    const contextual: PaletteItem[] = caseUuid
      ? [
          {
            id: 'copy-id',
            label: 'Copy Case ID',
            group: 'This case',
            run: () => {
              void navigator.clipboard.writeText(caseUuid).then(() => {
                toast.notify('Copied', { tone: 'success', durationMs: 1600 })
              })
            },
          },
          {
            id: 'analysis',
            label: 'Generate Analysis Report',
            group: 'This case',
            run: () => clickNamedButton('Generate Analysis Report'),
          },
          {
            id: 'grievance',
            label: 'Generate Grievance',
            group: 'This case',
            run: () => clickNamedButton('Generate Grievance'),
          },
        ]
      : []
    let cases: PaletteItem[] = []
    let chats: PaletteItem[] = []
    if (nextQuery.trim()) {
      const [caseResult, chatResult] = await Promise.all([
        listSavedCases({ search: nextQuery.trim(), limit: 8 }),
        listChatHistory({ search: nextQuery.trim() }),
      ])
      cases = caseResult.cases.map((item) => ({
        id: `case-${item.case_uuid}`,
        label: item.title || item.case_number || item.case_uuid,
        group: 'Cases',
        run: () => navigate(`/cases/${item.case_uuid}`),
      }))
      chats = chatResult.items.map((item) => ({
        id: `chat-${item.conversation_uuid}`,
        label: item.title,
        group: 'Chat History',
        run: () => void assistant.openConversation(item.conversation_uuid),
      }))
    }
    const merged = [...navigation, ...contextual, ...recent, ...cases, ...chats]
    const needle = nextQuery.trim().toLowerCase()
    setItems(
      needle
        ? merged.filter((item) => item.label.toLowerCase().includes(needle) || item.group.toLowerCase().includes(needle))
        : merged,
    )
    setActive(0)
  }

  const visible = items

  return open ? (
    <div className={styles.paletteBackdrop} onMouseDown={(event) => {
      if (event.target === event.currentTarget) setOpen(false)
    }}>
      <div
        ref={dialogRef}
        className={styles.palette}
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
      >
        <input
          className={styles.paletteInput}
          value={query}
          placeholder="Search cases, chats, and commands"
          aria-label="Search commands"
          onChange={(event) => {
            const value = event.target.value
            setQuery(value)
            void load(value)
          }}
          onKeyDown={(event) => {
            if (event.key === 'ArrowDown') {
              event.preventDefault()
              setActive((current) => Math.min(visible.length - 1, current + 1))
            }
            if (event.key === 'ArrowUp') {
              event.preventDefault()
              setActive((current) => Math.max(0, current - 1))
            }
            if (event.key === 'Enter') {
              event.preventDefault()
              visible[active]?.run()
              setOpen(false)
            }
          }}
        />
        <ul className={styles.paletteList} role="listbox">
          {visible.map((item, index) => (
            <li key={item.id}>
              <button
                type="button"
                role="option"
                aria-selected={index === active}
                className={styles.paletteItem}
                onMouseEnter={() => setActive(index)}
                onClick={() => {
                  item.run()
                  setOpen(false)
                }}
              >
                <span>{item.label}</span>
                <span className={styles.paletteMeta}>{item.group}</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  ) : null
}
