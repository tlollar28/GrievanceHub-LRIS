const PREFIX = 'gh.draft.v1'
// Local recovery is intentionally short-lived; it is not the case record.
export const DRAFT_TTL_MS = 24 * 60 * 60 * 1000

export function draftStorageKey(scope: string): string {
  return `${PREFIX}.${scope}`
}

export function readDraft(scope: string): string {
  try {
    const key = draftStorageKey(scope)
    const raw = window.localStorage.getItem(key)
    if (!raw) return ''
    try {
      const entry: unknown = JSON.parse(raw)
      if (entry && typeof entry === 'object' && 'value' in entry &&
          typeof entry.value === 'string' && 'expiresAt' in entry &&
          typeof entry.expiresAt === 'number' && entry.expiresAt > Date.now() &&
          entry.expiresAt <= Date.now() + DRAFT_TTL_MS) return entry.value
    } catch { /* Legacy drafts have no verifiable age and expire on read. */ }
    window.localStorage.removeItem(key)
    return ''
  } catch {
    return ''
  }
}

export function writeDraft(scope: string, value: string): void {
  try {
    const key = draftStorageKey(scope)
    if (!value) {
      window.localStorage.removeItem(key)
      return
    }
    window.localStorage.setItem(key, JSON.stringify({ value, expiresAt: Date.now() + DRAFT_TTL_MS }))
  } catch {
    // Private mode or quota — draft recovery is best-effort.
  }
}

export function clearDraft(scope: string): void {
  writeDraft(scope, '')
}

export function globalDraftScope(conversationUuid: string | null): string {
  return `global:${conversationUuid ?? 'new'}`
}

export function caseDraftScope(caseUuid: string): string {
  return `case:${caseUuid}`
}
