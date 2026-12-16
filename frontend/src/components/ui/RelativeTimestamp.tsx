import { formatDateTime, formatRelativeTime } from '../../utils/formatDate'
import styles from './ui.module.css'

type Props = {
  value: string | null | undefined
}

export function RelativeTimestamp({ value }: Props) {
  const relative = formatRelativeTime(value)
  const exact = formatDateTime(value)
  return (
    <time className={styles.relativeTime} dateTime={value ?? undefined} title={exact}>
      {relative}
    </time>
  )
}
