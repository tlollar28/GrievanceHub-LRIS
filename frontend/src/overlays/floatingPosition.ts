export type FloatingAlign = 'start' | 'end'

export type FloatingPlacement = 'above' | 'below'

export type FloatingRect = {
  top: number
  left: number
  width: number
  height: number
  bottom: number
  right: number
}

export type FloatingSize = {
  width: number
  height: number
}

export type ViewportSize = {
  width: number
  height: number
}

export type FloatingPosition = {
  top: number
  left: number
  placement: FloatingPlacement
}

const DEFAULT_PAD = 8
const DEFAULT_GAP = 6

function asRect(rect: FloatingRect | DOMRect): FloatingRect {
  return {
    top: rect.top,
    left: rect.left,
    width: rect.width,
    height: rect.height,
    bottom: rect.bottom,
    right: rect.right,
  }
}

export function computeFloatingPosition(
  trigger: FloatingRect | DOMRect,
  menu: FloatingSize,
  options: {
    align?: FloatingAlign
    pad?: number
    gap?: number
    viewport?: ViewportSize
  } = {},
): FloatingPosition {
  const triggerRect = asRect(trigger)
  const pad = options.pad ?? DEFAULT_PAD
  const gap = options.gap ?? DEFAULT_GAP
  const viewport = options.viewport ?? {
    width: typeof window === 'undefined' ? 1024 : window.innerWidth,
    height: typeof window === 'undefined' ? 768 : window.innerHeight,
  }
  const align = options.align ?? 'start'

  const spaceBelow = viewport.height - triggerRect.bottom - pad
  const spaceAbove = triggerRect.top - pad
  const placement: FloatingPlacement =
    menu.height > spaceBelow && spaceAbove > spaceBelow ? 'above' : 'below'

  let top =
    placement === 'above'
      ? triggerRect.top - menu.height - gap
      : triggerRect.bottom + gap
  let left =
    align === 'end'
      ? triggerRect.right - menu.width
      : triggerRect.left

  const maxLeft = Math.max(pad, viewport.width - menu.width - pad)
  left = Math.min(Math.max(pad, left), maxLeft)
  const maxTop = Math.max(pad, viewport.height - menu.height - pad)
  top = Math.min(Math.max(pad, top), maxTop)

  return { top, left, placement }
}

export function rectsOverlap(a: FloatingRect | DOMRect, b: FloatingRect | DOMRect): boolean {
  const left = asRect(a)
  const right = asRect(b)
  return !(
    left.right <= right.left ||
    left.left >= right.right ||
    left.bottom <= right.top ||
    left.top >= right.bottom
  )
}

export function isFullyWithinViewport(
  rect: FloatingRect | DOMRect,
  viewport: ViewportSize,
  pad = 0,
): boolean {
  const box = asRect(rect)
  return (
    box.left >= pad &&
    box.top >= pad &&
    box.right <= viewport.width - pad &&
    box.bottom <= viewport.height - pad
  )
}
