import {
  type ReactNode,
  useEffect,
  useId,
  useRef,
  useState,
} from 'react'
import styles from './ui.module.css'

type Props = {
  label: string
  children: ReactNode
  disabled?: boolean
}

export function Tooltip({ label, children, disabled = false }: Props) {
  const id = useId()
  const rootRef = useRef<HTMLSpanElement>(null)
  const [open, setOpen] = useState(false)
  const [shift, setShift] = useState(0)

  useEffect(() => {
    if (disabled) setOpen(false)
  }, [disabled])

  useEffect(() => {
    if (!open) return
    const node = rootRef.current?.querySelector('[data-tooltip-bubble]')
    if (!(node instanceof HTMLElement)) return
    const rect = node.getBoundingClientRect()
    let next = 0
    if (rect.left < 8) next = 8 - rect.left
    if (rect.right > window.innerWidth - 8) {
      next = window.innerWidth - 8 - rect.right
    }
    setShift(next)
  }, [open])

  return (
    <span
      ref={rootRef}
      className={styles.tooltipWrap}
      onMouseEnter={() => {
        if (!disabled) setOpen(true)
      }}
      onMouseLeave={() => setOpen(false)}
      onFocus={() => {
        if (!disabled) setOpen(true)
      }}
      onBlur={() => setOpen(false)}
    >
      {children}
      {open && !disabled ? (
        <span
          role="tooltip"
          id={id}
          data-tooltip-bubble
          className={styles.tooltip}
          style={{ transform: `translateX(calc(-50% + ${shift}px))` }}
        >
          {label}
        </span>
      ) : null}
    </span>
  )
}
