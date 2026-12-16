import { useEffect, useRef, useState } from 'react'

/** Window lifetime and operation exclusion shared by both reviewed documents.
 * Payloads and save identities remain owned by the individual document workflow.
 */
export function useDocumentWindow(hasDocument: boolean, onSave: () => void) {
  const [previewWindow, setPreviewWindow] = useState<Window | null>(null)
  const previewWindowRef = useRef<Window | null>(null)
  const generationIdRef = useRef(0)
  const operations = useRef(new Set<'generate' | 'save'>())
  const saveRef = useRef(onSave)
  saveRef.current = onSave

  useEffect(() => () => {
    generationIdRef.current += 1
    previewWindowRef.current?.close()
    previewWindowRef.current = null
    operations.current.clear()
  }, [])

  useEffect(() => {
    if (!previewWindow || !hasDocument) return
    function beforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault()
      event.returnValue = ''
    }
    function keyDown(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's') {
        event.preventDefault()
        if (!operations.current.has('save')) saveRef.current()
      }
    }
    previewWindow.addEventListener('beforeunload', beforeUnload)
    previewWindow.addEventListener('keydown', keyDown)
    return () => {
      previewWindow.removeEventListener('beforeunload', beforeUnload)
      previewWindow.removeEventListener('keydown', keyDown)
    }
  }, [previewWindow, hasDocument])

  return {
    previewWindow, setPreviewWindow, previewWindowRef, generationIdRef,
    acquire(operation: 'generate' | 'save') {
      if (operations.current.size) return false
      operations.current.add(operation)
      return true
    },
    release(operation: 'generate' | 'save') { operations.current.delete(operation) },
  }
}
