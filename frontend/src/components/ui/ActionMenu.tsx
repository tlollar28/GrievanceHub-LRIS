import {
  type KeyboardEvent as ReactKeyboardEvent,
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
} from 'react'
import { createPortal } from 'react-dom'
import {
  computeFloatingPosition,
  type FloatingPlacement,
} from '../../overlays/floatingPosition'
import { registerEscapeHandler } from '../../overlays/escapeStack'
import { Icon, type IconName } from './Icon'
import { Tooltip } from './Tooltip'
import styles from './ui.module.css'

export type ActionMenuItem = {
  id: string
  label: string
  icon?: IconName
  destructive?: boolean
  disabled?: boolean
  disabledReason?: string
  shortcut?: string
  onSelect: () => void
}

type Props = {
  label: string
  tooltip?: string
  icon?: IconName
  items: ActionMenuItem[]
  align?: 'start' | 'end'
  triggerClassName?: string
  testId?: string
}

export function ActionMenu({
  label,
  tooltip,
  icon = 'ellipsis',
  items,
  align = 'start',
  triggerClassName,
  testId,
}: Props) {
  const [open, setOpen] = useState(false)
  const [coords, setCoords] = useState({ top: 0, left: 0 })
  const [placement, setPlacement] = useState<FloatingPlacement>('below')
  const wrapRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)
  const menuRef = useRef<HTMLDivElement>(null)
  const menuId = useId()

  function close(restoreFocus = true) {
    setOpen(false)
    if (restoreFocus) {
      triggerRef.current?.focus()
    }
  }

  const updatePosition = useCallback(() => {
    const trigger = triggerRef.current
    const menu = menuRef.current
    if (!trigger || !menu) return
    const next = computeFloatingPosition(
      trigger.getBoundingClientRect(),
      {
        width: menu.offsetWidth || 256,
        height: menu.offsetHeight || 160,
      },
      {
        align,
        viewport: { width: window.innerWidth, height: window.innerHeight },
      },
    )
    setCoords({ top: next.top, left: next.left })
    setPlacement(next.placement)
  }, [align])

  useLayoutEffect(() => {
    if (!open) return
    updatePosition()
  }, [open, items.length, updatePosition])

  useEffect(() => {
    if (!open) return
    function onPointer(event: MouseEvent) {
      const target = event.target as Node
      if (wrapRef.current?.contains(target) || menuRef.current?.contains(target)) {
        return
      }
      close()
    }
    const unregisterEscape = registerEscapeHandler(() => close())
    document.addEventListener('mousedown', onPointer)
    window.addEventListener('resize', updatePosition)
    window.addEventListener('scroll', updatePosition, true)
    return () => {
      unregisterEscape()
      document.removeEventListener('mousedown', onPointer)
      window.removeEventListener('resize', updatePosition)
      window.removeEventListener('scroll', updatePosition, true)
    }
  }, [open, updatePosition])

  function onTriggerKey(event: ReactKeyboardEvent<HTMLButtonElement>) {
    if (event.key === 'ArrowDown' || event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      setOpen(true)
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault()
      setOpen(true)
    }
  }

  function onMenuKey(event: ReactKeyboardEvent<HTMLDivElement>) {
    const buttons = Array.from(
      event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitem"]'),
    )
    const index = buttons.indexOf(document.activeElement as HTMLButtonElement)
    if (event.key === 'ArrowDown') {
      event.preventDefault()
      buttons[(index + 1 + buttons.length) % buttons.length]?.focus()
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault()
      buttons[(index - 1 + buttons.length) % buttons.length]?.focus()
    }
    if (event.key === 'Home') {
      event.preventDefault()
      buttons[0]?.focus()
    }
    if (event.key === 'End') {
      event.preventDefault()
      buttons[buttons.length - 1]?.focus()
    }
    if (event.key === 'Tab') {
      event.preventDefault()
      close()
    }
  }

  useEffect(() => {
    if (!open) return
    const first = menuRef.current?.querySelector<HTMLButtonElement>('[role="menuitem"]')
    first?.focus()
  }, [open])

  const trigger = (
    <button
      ref={triggerRef}
      type="button"
      className={`${styles.iconButton} ${triggerClassName ?? ''}`}
      aria-label={label}
      aria-haspopup="menu"
      aria-expanded={open}
      aria-controls={menuId}
      data-testid={testId}
      onClick={() => setOpen((current) => !current)}
      onKeyDown={onTriggerKey}
    >
      <Icon name={icon} />
    </button>
  )

  const menu =
    open && typeof document !== 'undefined'
      ? createPortal(
          <div
            ref={menuRef}
            id={menuId}
            role="menu"
            aria-label={label}
            data-placement={placement}
            className={`${styles.menu} ${styles.menuPortal}`}
            style={{ top: coords.top, left: coords.left }}
            onKeyDown={onMenuKey}
          >
            {items.map((item) => {
              const button = (
                <button
                  key={item.id}
                  type="button"
                  role="menuitem"
                  className={`${styles.menuItem} ${item.destructive ? styles.menuDanger : ''}`}
                  disabled={item.disabled}
                  onClick={() => {
                    if (item.disabled) return
                    close()
                    item.onSelect()
                  }}
                >
                  {item.icon ? <Icon name={item.icon} /> : null}
                  <span>{item.label}</span>
                  {item.shortcut ? (
                    <span className={styles.menuShortcut}>{item.shortcut}</span>
                  ) : null}
                </button>
              )
              if (item.disabled && item.disabledReason) {
                return (
                  <Tooltip key={item.id} label={item.disabledReason}>
                    {button}
                  </Tooltip>
                )
              }
              return button
            })}
          </div>,
          document.body,
        )
      : null

  return (
    <div ref={wrapRef} className={styles.menuWrap}>
      <Tooltip label={tooltip ?? label} disabled={open}>
        {trigger}
      </Tooltip>
      {menu}
    </div>
  )
}
