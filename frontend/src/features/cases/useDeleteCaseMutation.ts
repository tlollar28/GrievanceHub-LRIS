import { useMutation, useQueryClient } from '@tanstack/react-query'
import { deleteCase } from '../../api/cases'
import { caseDraftScope, clearDraft } from '../../drafts/draftPersistence'
import { savedCaseKeys } from './savedCaseActions'

export function useDeleteCaseMutation() {
  const queryClient = useQueryClient()

  return useMutation({
    mutationFn: (caseUuid: string) => deleteCase(caseUuid),
    retry: false,
    onSuccess: async (_result, caseUuid) => {
      // Every case key contains the UUID as an exact segment. Cancel first so
      // an in-flight read cannot restore deleted data after cache removal.
      const scope = { predicate: (query: { queryKey: readonly unknown[] }) => query.queryKey.includes(caseUuid) }
      await queryClient.cancelQueries(scope)
      queryClient.removeQueries(scope)
      clearDraft(caseDraftScope(caseUuid))
      void queryClient.invalidateQueries({ queryKey: savedCaseKeys.all })
    },
  })
}
