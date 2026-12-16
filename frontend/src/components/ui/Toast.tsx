import {
  type ReactNode,
  useCallback,
  useMemo,
  useState,
} from 'react'
import { ToastContext, type ToastAction, type ToastTone } from './toastContext'
import styles from './ui.module.css'

type ToastItem = {
  id: number
  message: string
  tone: ToastTone
  action?: ToastAction
}

let nextId = 1

export function ToastProvider({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<ToastItem[]>([])

  const notify = useCallback(
    (
      message: string,
      options: { tone?: ToastTone; action?: ToastAction; durationMs?: number } = {},
    ) => {
      const id = nextId++
      const item: ToastItem = {
        id,
        message,
        tone: options.tone ?? 'info',
        action: options.action,
      }
      setItems((current) => [...current, item])
      const duration = options.durationMs ?? (options.action ? 8000 : 4000)
      window.setTimeout(() => {
        setItems((current) => current.filter((entry) => entry.id !== id))
      }, duration)
    },
    [],
  )

  const value = useMemo(() => ({ notify }), [notify])

  return (
    <ToastContext.Provider value={value}>
      {children}
      <div className={styles.toastRegion} aria-live="polite" aria-relevant="additions">
        {items.map((item) => (
          <div
            key={item.id}
            className={`${styles.toast} ${item.tone === 'error' ? styles.toastError : ''} ${item.tone === 'success' ? styles.toastSuccess : ''}`}
            role={item.tone === 'error' ? 'alert' : 'status'}
          >
            <span>{item.message}</span>
            {item.action ? (
              <button type="button" onClick={item.action.onSelect}>
                {item.action.label}
              </button>
            ) : null}
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}
