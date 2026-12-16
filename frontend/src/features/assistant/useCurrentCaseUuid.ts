import { useLocation } from 'react-router-dom'

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i

export function caseUuidFromPathname(pathname: string): string | undefined {
  const match = /^\/cases\/([^/]+)(?:\/|$)/.exec(pathname)
  const candidate = match?.[1]
  return candidate && UUID_PATTERN.test(candidate) ? candidate : undefined
}

export function useCurrentCaseUuid(): string | undefined {
  return caseUuidFromPathname(useLocation().pathname)
}
