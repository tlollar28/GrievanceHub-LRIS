const RECENT_CASES_KEY = 'gh.recent.cases'

export function readRecentCases(): Array<{ uuid: string; title: string }> {
  try {
    const raw = window.localStorage.getItem(RECENT_CASES_KEY)
    return raw ? (JSON.parse(raw) as Array<{ uuid: string; title: string }>) : []
  } catch {
    return []
  }
}

export function rememberRecentCase(uuid: string, title: string): void {
  const next = [{ uuid, title }, ...readRecentCases().filter((item) => item.uuid !== uuid)].slice(0, 8)
  window.localStorage.setItem(RECENT_CASES_KEY, JSON.stringify(next))
}
