import { AssistantConversationSurface } from '../components/assistant/AssistantConversationSurface'
import { ChatHistoryPanel } from '../components/assistant/ChatHistoryPanel'
import { SavedCasesPanel } from '../components/cases/SavedCasesPanel'
import { DEFAULT_DASHBOARD_LIMIT } from '../features/cases/savedCaseFilters'
import styles from './DashboardPage.module.css'

export function DashboardPage() {
  return (
    <div className={styles.page}>
      <header className={styles.intro}>
        <h1 id="dashboard-heading">Dashboard</h1>
      </header>

      <div className={styles.workspace}>
        <AssistantConversationSurface
          variant="dashboard"
          titleId="dashboard-assistant-title"
          inputId="dashboard-assistant-message"
          fileInputTestId="dashboard-assistant-file-input"
        />
        <ChatHistoryPanel />
      </div>

      <div className={styles.recentCases}>
        <SavedCasesPanel
          headingId="dashboard-recent-cases-heading"
          headingLevel="h2"
          title="Recent Cases"
          filters={{ limit: DEFAULT_DASHBOARD_LIMIT, offset: 0 }}
          showFilters={false}
          showPagination={false}
          compact
          viewAllHref="/cases"
        />
      </div>
    </div>
  )
}
