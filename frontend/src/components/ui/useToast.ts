import { useContext } from 'react'
import { ToastContext, type ToastContextValue } from './toastContext'

export function useToast(): ToastContextValue {
  const value = useContext(ToastContext)
  if (!value) {
    return { notify: () => undefined }
  }
  return value
}
