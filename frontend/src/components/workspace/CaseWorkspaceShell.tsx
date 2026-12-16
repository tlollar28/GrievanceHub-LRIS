import type { ReactNode } from 'react'
import type { CaseWorkspace } from '../../api/types/workspace'
import { CaseContextHeader } from './CaseContextHeader'
import styles from './CaseWorkspaceShell.module.css'

type Props = {
  workspace: CaseWorkspace
  casesListHref?: string
  children?: ReactNode
}

export function CaseWorkspaceShell({
  workspace,
  casesListHref,
  children,
}: Props) {
  return (
    <div className={styles.shell}>
      <CaseContextHeader
        workspace={workspace}
        casesListHref={casesListHref}
        compact
      />
      <div className={styles.primaryBody}>
        <div className={styles.main}>
          <div className={styles.mainInner}>
            {children}
          </div>
        </div>
      </div>
    </div>
  )
}
