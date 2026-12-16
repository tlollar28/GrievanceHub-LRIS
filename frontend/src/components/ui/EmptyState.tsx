import styles from './ui.module.css'

type Props = {
  children: string
  action?: {
    label: string
    onSelect: () => void
  }
}

export function EmptyState({ children, action }: Props) {
  return (
    <div className={styles.empty}>
      <p>{children}</p>
      {action ? (
        <button type="button" onClick={action.onSelect}>
          {action.label}
        </button>
      ) : null}
    </div>
  )
}
