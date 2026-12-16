import { useMemo } from 'react'
import { useLocation, useSearchParams } from 'react-router-dom'
import { SavedCasesPanel } from '../components/cases/SavedCasesPanel'
import { useGlobalAssistantSession } from '../components/assistant/useGlobalAssistantSession'
import {
  DEFAULT_CASES_LIMIT,
  parseSavedCaseFilters,
  savedCaseFiltersToSearchParams,
} from '../features/cases/savedCaseFilters'
import type { ListSavedCasesParams } from '../api/types/savedCases'
import styles from './CasesPage.module.css'

export function CasesPage() {
  const assistant = useGlobalAssistantSession()
  const location = useLocation()
  const [searchParams, setSearchParams] = useSearchParams()
  const announcement =
    typeof location.state === 'object' &&
    location.state !== null &&
    'announcement' in location.state
      ? String(location.state.announcement)
      : null

  const filters = useMemo(
    () =>
      parseSavedCaseFilters(searchParams, {
        limit: DEFAULT_CASES_LIMIT,
      }),
    [searchParams],
  )

  function onFiltersChange(next: ListSavedCasesParams) {
    setSearchParams(
      savedCaseFiltersToSearchParams(next, {
        limit: DEFAULT_CASES_LIMIT,
      }),
      { replace: true },
    )
  }

  return (
    <>
      {announcement ? <p role="status">{announcement}</p> : null}
      <SavedCasesPanel
        headingId="cases-heading"
        title="Cases"
        description="Open an existing case or begin a new matter with the AI assistant."
        filters={{
          ...filters,
          limit: filters.limit ?? DEFAULT_CASES_LIMIT,
        }}
        onFiltersChange={onFiltersChange}
        showPagination
        simple
        primaryAction={
          <button
            type="button"
            className={styles.createButton}
            onClick={assistant.openAssistant}
          >
            Create New Case
          </button>
        }
        emptyAction={
          <button
            type="button"
            className={styles.createButton}
            onClick={assistant.openAssistant}
          >
            Create New Case
          </button>
        }
      />
    </>
  )
}
