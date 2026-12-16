import { useMutation, useQueryClient } from '@tanstack/react-query'
import { reopenSavedCase } from '../../api/savedCases'
import type { ReopenCaseRequest } from '../../api/types/savedCases'
import type {
  CaseArchiveRequest,
  CaseCloseRequest,
  CaseSettleRequest,
  RecordStepOutcomeRequest,
} from '../../api/types/workflow'
import {
  archiveSavedCase,
  closeSavedCase,
  settleSavedCase,
  recordCaseOutcome,
} from '../../api/workflow'
import {
  artifactKeys,
  savedCaseKeys,
  workflowKeys,
  workspaceKeys,
} from './savedCaseActions'

function invalidateLifecycleQueries(
  queryClient: ReturnType<typeof useQueryClient>,
  caseUuid: string,
) {
  return Promise.all([
    queryClient.invalidateQueries({ queryKey: workflowKeys.detail(caseUuid) }),
    queryClient.invalidateQueries({ queryKey: workspaceKeys.detail(caseUuid) }),
    queryClient.invalidateQueries({ queryKey: savedCaseKeys.all }),
    queryClient.invalidateQueries({ queryKey: [...artifactKeys.timelines(), caseUuid] }),
    queryClient.invalidateQueries({ queryKey: [...artifactKeys.histories(), caseUuid] }),
  ])
}

export function useRecordOutcomeMutation(caseUuid: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: RecordStepOutcomeRequest) => recordCaseOutcome(caseUuid, body),
    retry: false,
    onSuccess: (data) => {
      queryClient.setQueryData(workspaceKeys.detail(caseUuid), data.workspace)
    },
    onSettled: () => invalidateLifecycleQueries(queryClient, caseUuid),
  })
}

export function useCloseCaseMutation(caseUuid: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: CaseCloseRequest) => closeSavedCase(caseUuid, body),
    retry: false,
    onError: () => invalidateLifecycleQueries(queryClient, caseUuid),
    onSuccess: (data) => {
      if (data.workspace) {
        queryClient.setQueryData(workspaceKeys.detail(caseUuid), data.workspace)
      }
      return invalidateLifecycleQueries(queryClient, caseUuid)
    },
  })
}

export function useSettleCaseMutation(caseUuid: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: CaseSettleRequest) => settleSavedCase(caseUuid, body),
    retry: false,
    onError: () => invalidateLifecycleQueries(queryClient, caseUuid),
    onSuccess: (data) => {
      if (data.workspace) {
        queryClient.setQueryData(workspaceKeys.detail(caseUuid), data.workspace)
      }
      return invalidateLifecycleQueries(queryClient, caseUuid)
    },
  })
}

export function useArchiveCaseMutation(caseUuid: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body?: CaseArchiveRequest | null) =>
      archiveSavedCase(caseUuid, body ?? null),
    retry: false,
    onError: () => invalidateLifecycleQueries(queryClient, caseUuid),
    onSuccess: (data) => {
      if (data.workspace) {
        queryClient.setQueryData(workspaceKeys.detail(caseUuid), data.workspace)
      }
      return invalidateLifecycleQueries(queryClient, caseUuid)
    },
  })
}

export function useReopenCaseMutation(caseUuid: string) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: (body: ReopenCaseRequest = { source: 'manual_ui' }) =>
      reopenSavedCase(caseUuid, body),
    retry: false,
    onError: () => invalidateLifecycleQueries(queryClient, caseUuid),
    onSuccess: (data) => {
      if (data.workspace) {
        queryClient.setQueryData(workspaceKeys.detail(caseUuid), data.workspace)
      }
      return invalidateLifecycleQueries(queryClient, caseUuid)
    },
  })
}
