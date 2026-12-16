type EscapeHandler = () => void

const stacks = new WeakMap<Document, { stack: EscapeHandler[]; listener: (event: KeyboardEvent) => void }>()

export function registerEscapeHandler(handler: EscapeHandler, ownerDocument = document): () => void {
  let entry = stacks.get(ownerDocument)
  if (!entry) {
    const stack: EscapeHandler[] = []
    const listener = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || !stack.length) return
      event.preventDefault()
      event.stopImmediatePropagation()
      stack[stack.length - 1]?.()
    }
    entry = { stack, listener }
    stacks.set(ownerDocument, entry)
    ownerDocument.addEventListener('keydown', listener, true)
  }
  const { stack, listener } = entry
  stack.push(handler)
  return () => {
    const index = stack.lastIndexOf(handler)
    if (index >= 0) {
      stack.splice(index, 1)
    }
    if (stack.length === 0) {
      ownerDocument.removeEventListener('keydown', listener, true)
      stacks.delete(ownerDocument)
    }
  }
}
