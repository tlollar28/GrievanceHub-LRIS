import { createContext } from 'react'

export type ToastTone = 'info' | 'success' | 'error'

export type ToastAction = {
  label: string
  onSelect: () => void
}

export type ToastContextValue = {
  notify: (message: string, options?: { tone?: ToastTone; action?: ToastAction; durationMs?: number }) => void
}

export const ToastContext = createContext<ToastContextValue | null>(null)
