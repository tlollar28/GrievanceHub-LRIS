import styles from './DocumentPreviewWindow.module.css'

export type PreviewKind = 'Analysis Report' | 'Grievance'

export function openDocumentPreviewWindow(kind: PreviewKind): Window | null {
  const previewWindow = window.open('', '_blank', 'popup=yes')
  if (!previewWindow) return null

  previewWindow.document.open()
  previewWindow.document.write(
    `<!doctype html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${kind} preview</title></head><body><div id="document-preview-root"></div></body></html>`,
  )
  previewWindow.document.close()
  return previewWindow
}

export async function printArtifactPdf(
  previewWindow: Window,
  blob: Blob,
): Promise<void> {
  const url = URL.createObjectURL(blob)
  const frame = previewWindow.document.createElement('iframe')
  frame.className = styles.printFrame
  frame.setAttribute('aria-hidden', 'true')
  previewWindow.document.body.append(frame)

  await new Promise<void>((resolve) => {
    frame.onload = () => {
      try {
        frame.contentWindow?.focus()
        frame.contentWindow?.print()
      } finally {
        resolve()
      }
    }
    frame.src = url
    window.setTimeout(resolve, 1500)
  })
  window.setTimeout(() => {
    frame.remove()
    URL.revokeObjectURL(url)
  }, 1000)
}
