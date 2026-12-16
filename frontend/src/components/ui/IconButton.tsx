import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react'
import { Icon, type IconName } from './Icon'
import { Tooltip } from './Tooltip'
import styles from './ui.module.css'

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  label: string
  icon: IconName
  tooltip?: string
  extra?: ReactNode
}

export const IconButton = forwardRef<HTMLButtonElement, Props>(function IconButton(
  { label, icon, tooltip, extra, className, ...props },
  ref,
) {
  const button = (
    <button
      ref={ref}
      type="button"
      className={`${styles.iconButton} ${className ?? ''}`}
      aria-label={label}
      {...props}
    >
      <Icon name={icon} />
      {extra}
    </button>
  )
  return <Tooltip label={tooltip ?? label}>{button}</Tooltip>
})
