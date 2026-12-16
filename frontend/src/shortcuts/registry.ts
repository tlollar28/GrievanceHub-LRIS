import { useEffect } from 'react'

type Shortcut = {
  id: string
  combo: string
  run: () => void
  enabled?: boolean
}

function isMod(event: KeyboardEvent): boolean {
  return event.metaKey || event.ctrlKey
}

function matches(combo: string, event: KeyboardEvent): boolean {
  const parts = combo.toLowerCase().split('+')
  const key = parts[parts.length - 1]
  const wantsMod = parts.includes('mod')
  const wantsShift = parts.includes('shift')
  if (wantsMod !== isMod(event)) return false
  if (wantsShift !== event.shiftKey) return false
  return event.key.toLowerCase() === key
}

export const SHORTCUT_MAP = [
  { combo: 'Mod+K', action: 'Command Palette' },
  { combo: 'Enter', action: 'Send message (composer)' },
  { combo: 'Shift+Enter', action: 'New line (composer)' },
  { combo: 'Mod+S', action: 'Save document (opens confirmation)' },
  { combo: 'Escape', action: 'Close topmost overlay' },
] as const

export function useShortcutRegistry(shortcuts: Shortcut[]): void {
  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      for (const shortcut of shortcuts) {
        if (shortcut.enabled === false) continue
        if (!matches(shortcut.combo, event)) continue
        event.preventDefault()
        shortcut.run()
        return
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [shortcuts])
}
