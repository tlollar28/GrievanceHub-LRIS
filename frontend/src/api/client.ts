export class ApiError extends Error {
  readonly status: number
  readonly code?: string
  readonly path: string
  readonly details?: Record<string, unknown>

  constructor(options: {
    status: number
    message: string
    path: string
    code?: string
    details?: Record<string, unknown>
  }) {
    super(options.message)
    this.name = 'ApiError'
    this.status = options.status
    this.path = options.path
    this.code = options.code
    this.details = options.details
  }
}

export type ApiRequestOptions = {
  method?: string
  body?: unknown
  signal?: AbortSignal
  headers?: Record<string, string>
}

function getApiBaseUrl(): string {
  const configured = import.meta.env.VITE_API_BASE_URL?.trim()
  if (configured && configured.length > 0) {
    return configured.replace(/\/$/, '')
  }
  return '/api'
}

function joinPath(base: string, path: string): string {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`
  return `${base}${normalizedPath}`
}

const INTERNAL_ERROR_PATTERN =
  /traceback|stack trace|sqlalchemy|psycopg|database driver|\bselect\b.+\bfrom\b|\binsert\s+into\b|\bupdate\b.+\bset\b|\bdelete\s+from\b|[a-z]:\\|\/(?:home|users|var|tmp|etc)\/|api[_-]?key|process\.env|environment variable|password|secret|access[_-]?token/i

function safeErrorMessage(status: number, fallback?: string): string {
  const candidate = fallback?.trim()
  if (
    status < 500 &&
    candidate &&
    candidate.length < 300 &&
    !INTERNAL_ERROR_PATTERN.test(candidate)
  ) {
    return candidate
  }
  if (status >= 500) {
    return 'The API returned a server error.'
  }
  if (status === 404) {
    return 'The requested resource was not found.'
  }
  if (status >= 400) {
    return 'The API rejected the request.'
  }
  return 'The API request failed.'
}

async function parseErrorBody(
  response: Response,
): Promise<{
  message?: string
  code?: string
  details?: Record<string, unknown>
  validationMessages?: string[]
}> {
  const contentType = response.headers.get('content-type') ?? ''
  if (!contentType.includes('application/json')) {
    return {}
  }

  try {
    const payload: unknown = await response.json()
    if (!payload || typeof payload !== 'object') {
      return {}
    }

    const record = payload as Record<string, unknown>
    const detail = record.detail
    let message: string | undefined
    let code = typeof record.code === 'string' ? record.code : undefined
    let details: Record<string, unknown> | undefined
    let validationMessages: string[] | undefined
    if (typeof record.message === 'string') {
      message = record.message
    } else if (typeof detail === 'string') {
      message = detail
    } else if (Array.isArray(detail)) {
      // FastAPI 422 errors contain field locations, not a single message.
      // Never echo rejected inputs or validator context (which can be private).
      const messages = detail.flatMap((item: unknown) => {
        if (!item || typeof item !== 'object') return []
        const entry = item as Record<string, unknown>
        const field = Array.isArray(entry.loc)
          ? entry.loc.filter((part) => typeof part === 'string' || typeof part === 'number').join('.')
          : 'Request'
        if (typeof entry.msg !== 'string') return []
        return [safeErrorMessage(response.status, `${field}: ${entry.msg}`)]
      })
      message = messages.join('; ')
      details = { validation_errors: messages }
      validationMessages = messages
    } else if (detail && typeof detail === 'object') {
      const nested = detail as Record<string, unknown>
      details = nested
      message = typeof nested.message === 'string' ? nested.message : undefined
      if (typeof nested.code === 'string') {
        code = nested.code
      }
    }
    return { message, code, details, validationMessages }
  } catch {
    return {}
  }
}

export type ApiMultipartRequestOptions = {
  method?: string
  formData: FormData
  signal?: AbortSignal
  headers?: Record<string, string>
}

async function handleApiResponse<T>(
  response: Response,
  path: string,
): Promise<T> {
  if (!response.ok) {
    const parsed = await parseErrorBody(response)
    throw new ApiError({
      status: response.status,
      path,
      code: parsed.code,
      details: parsed.details,
      message: parsed.validationMessages?.join('; ') || safeErrorMessage(response.status, parsed.message),
    })
  }

  if (response.status === 204) {
    return undefined as T
  }

  const contentType = response.headers.get('content-type') ?? ''
  if (!contentType.includes('application/json')) {
    const text = await response.text()
    if (!text) {
      return undefined as T
    }
    throw new ApiError({
      status: response.status,
      path,
      message: 'The API returned a non-JSON response.',
    })
  }

  return (await response.json()) as T
}

export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const baseUrl = getApiBaseUrl()
  const url = joinPath(baseUrl, path)
  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...options.headers,
  }

  let body: string | undefined
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json'
    body = JSON.stringify(options.body)
  }

  let response: Response
  try {
    response = await fetch(url, {
      method: options.method ?? 'GET',
      headers,
      body,
      signal: options.signal,
      credentials: 'include',
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error
    }
    throw new ApiError({
      status: 0,
      path,
      message: 'Unable to reach the API.',
    })
  }

  return handleApiResponse<T>(response, path)
}

/**
 * Multipart upload helper. Does not set Content-Type so the browser can
 * supply the multipart boundary.
 */
export async function apiMultipartRequest<T>(
  path: string,
  options: ApiMultipartRequestOptions,
): Promise<T> {
  const baseUrl = getApiBaseUrl()
  const url = joinPath(baseUrl, path)
  const headers: Record<string, string> = {
    Accept: 'application/json',
    ...options.headers,
  }
  // Intentionally omit Content-Type for FormData.
  delete headers['Content-Type']
  delete headers['content-type']

  let response: Response
  try {
    response = await fetch(url, {
      method: options.method ?? 'POST',
      headers,
      body: options.formData,
      signal: options.signal,
      credentials: 'include',
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error
    }
    throw new ApiError({
      status: 0,
      path,
      message: 'Unable to reach the API.',
    })
  }

  return handleApiResponse<T>(response, path)
}

export type ApiBinaryRequestOptions = {
  method?: string
  signal?: AbortSignal
  headers?: Record<string, string>
  /** Expected content-type family, e.g. application/pdf or text/html. */
  accept?: string
}

export type ApiBinaryResult = {
  blob: Blob
  contentType: string
  filename: string | null
  printMode: string | null
}

function parseFilename(disposition: string | null): string | null {
  if (!disposition) {
    return null
  }
  const utfMatch = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
  if (utfMatch?.[1]) {
    try {
      return decodeURIComponent(utfMatch[1].trim())
    } catch {
      return utfMatch[1].trim()
    }
  }
  const plainMatch = /filename="?([^";]+)"?/i.exec(disposition)
  return plainMatch?.[1]?.trim() ?? null
}

/**
 * Binary/HTML export helper. Preserves ApiError normalization for failures.
 * Does not log response bodies.
 */
export async function apiBinaryRequest(
  path: string,
  options: ApiBinaryRequestOptions = {},
): Promise<ApiBinaryResult> {
  const baseUrl = getApiBaseUrl()
  const url = joinPath(baseUrl, path)
  const headers: Record<string, string> = {
    Accept: options.accept ?? '*/*',
    ...options.headers,
  }

  let response: Response
  try {
    response = await fetch(url, {
      method: options.method ?? 'GET',
      headers,
      signal: options.signal,
      credentials: 'include',
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') {
      throw error
    }
    throw new ApiError({
      status: 0,
      path,
      message: 'Unable to reach the API.',
    })
  }

  if (!response.ok) {
    const parsed = await parseErrorBody(response)
    throw new ApiError({
      status: response.status,
      path,
      code: parsed.code,
      details: parsed.details,
      message: parsed.validationMessages?.join('; ') || safeErrorMessage(response.status, parsed.message),
    })
  }

  const contentType = response.headers.get('content-type') ?? ''
  const blob = await response.blob()
  return {
    blob,
    contentType,
    filename: parseFilename(response.headers.get('content-disposition')),
    printMode: response.headers.get('x-grievancehub-print-mode'),
  }
}

export function getConfiguredApiBaseUrl(): string {
  return getApiBaseUrl()
}
