import { useQuery } from '@tanstack/react-query'
import { authApi, ApiError, USE_MOCKS } from '@/lib/api'
import { useUI } from '@/store/ui'

/** The signed-in user + workspaces. Disabled in mock mode (no backend). */
export function useMe() {
  const mode = useUI((s) => s.mode)
  const workspaceId = useUI((s) => s.workspaceId)
  const q = useQuery({
    queryKey: ['me', mode, workspaceId],
    queryFn: authApi.me,
    enabled: !USE_MOCKS,
    retry: false,
  })
  return { ...q, signedOut: q.error instanceof ApiError && q.error.status === 401 }
}

/** What this account may see. A sub-account has no wallet or prices unless the platform owner allowed it; everything else sees everything. */
export function useSees() {
  const w = useMe().data?.current_workspace
  return { wallet: w?.sees_wallet !== false, pricing: w?.sees_pricing !== false, sub: !!w?.sub_account }
}

/** The signed-in user if already loaded, without asking the server. Safe on the sign-in page: asking from there restarts the page in a loop. */
export function useCachedMe() {
  const mode = useUI((s) => s.mode)
  const workspaceId = useUI((s) => s.workspaceId)
  return useQuery({ queryKey: ['me', mode, workspaceId], queryFn: authApi.me, enabled: false })
}
