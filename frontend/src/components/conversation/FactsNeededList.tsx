import styles from './ConversationPanel.module.css'

type Props = {
  factsNeeded: string[]
}

export function FactsNeededList({ factsNeeded }: Props) {
  if (factsNeeded.length === 0) {
    return null
  }

  return (
    <ul className={styles.factsList} aria-label="Facts needed">
      {factsNeeded.map((fact) => (
        <li key={fact} className={styles.factsItem}>
          <span>{fact}</span>
        </li>
      ))}
    </ul>
  )
}
