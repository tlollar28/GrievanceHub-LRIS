/** Backend timestamp-without-time-zone values are stored as UTC.
 * Preserve explicit offsets and date-only fields; normalize only naive timestamps.
 */
export function parseServerTimestamp(value: string): Date {
  return new Date(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?$/.test(value) ? `${value}Z` : value)
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = parseServerTimestamp(value)
  if (Number.isNaN(date.getTime())) return value
  return new Intl.DateTimeFormat(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  }).format(date)
}

export function formatRelativeTime(value: string | null | undefined): string {
  if (!value) return '—'
  const date = parseServerTimestamp(value)
  if (Number.isNaN(date.getTime())) return value
  const deltaSec = Math.round((date.getTime() - Date.now()) / 1000)
  const abs = Math.abs(deltaSec)
  const formatter = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })
  if (abs < 60) return formatter.format(deltaSec, 'second')
  if (abs < 3600) return formatter.format(Math.round(deltaSec / 60), 'minute')
  if (abs < 86400) return formatter.format(Math.round(deltaSec / 3600), 'hour')
  if (abs < 86400 * 30) return formatter.format(Math.round(deltaSec / 86400), 'day')
  return formatDateTime(value)
}
