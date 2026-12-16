import { apiRequest, type ApiRequestOptions } from './client'
import type { StewardOperations } from './types/steward.generated'

/** Operation keys bind method, request and response to the exported OpenAPI.
 * Only this transport boundary asserts the type of JSON validated by FastAPI.
 */
export function stewardRequest<K extends keyof StewardOperations>(
  operation: K,
  caseUuid: string,
  options: Omit<ApiRequestOptions, 'method' | 'body'> & {
    body?: StewardOperations[K]['request']
    query?: string
  } = {},
): Promise<StewardOperations[K]['response']> {
  const [method, template] = operation.split(' ') as [string, string]
  const { query, ...request } = options
  const path = template.replace('{case_uuid}', encodeURIComponent(caseUuid))
  return apiRequest<StewardOperations[K]['response']>(query ? `${path}?${query}` : path, { ...request, method })
}
