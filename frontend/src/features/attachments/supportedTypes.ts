export const SUPPORTED_IMAGE_ACCEPT =
  'image/jpeg,image/png,image/webp,.jpg,.jpeg,.png,.webp'

export const SUPPORTED_FILE_ACCEPT =
  '.pdf,.txt,.md,application/pdf,text/plain,text/markdown,.jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp'

export const SUPPORTED_ATTACHMENT_MESSAGE =
  'PDF, TXT, MD, JPG, PNG, and WebP are supported.'

const IMAGE_TYPES = new Set(['image/jpeg', 'image/png', 'image/webp', 'image/jpg'])
const IMAGE_EXTENSIONS = ['.jpg', '.jpeg', '.png', '.webp']
const FILE_EXTENSIONS = ['.pdf', '.txt', '.md', ...IMAGE_EXTENSIONS]

export function isSupportedImageFile(file: File): boolean {
  const type = file.type.toLowerCase()
  const name = file.name.toLowerCase()
  return IMAGE_TYPES.has(type) || IMAGE_EXTENSIONS.some((ext) => name.endsWith(ext))
}

export function isSupportedAttachmentFile(file: File): boolean {
  const type = file.type.toLowerCase()
  const name = file.name.toLowerCase()
  if (isSupportedImageFile(file)) return true
  if (type === 'application/pdf' || type === 'text/plain' || type === 'text/markdown') {
    return true
  }
  return FILE_EXTENSIONS.some((ext) => name.endsWith(ext))
}
