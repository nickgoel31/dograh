import { useMe } from '@/lib/useMe'
import { useUI } from '@/store/ui'

export const ALL_PRODUCTS = ['voice', 'chat', 'ivr', 'api'] as const
export type ProductId = (typeof ALL_PRODUCTS)[number]
/** A company's customers only get these two. */
export const COMPANY_PRODUCTS: string[] = ['voice', 'ivr']

/** Products this account is allowed to use at all (sub-accounts may have fewer; a company's customers have two). */
export function useAllowedProducts(): string[] {
  const me = useMe().data
  const company = !!me?.branding?.reseller
  return (me?.current_workspace?.products ?? [...ALL_PRODUCTS]).filter((x) => !company || COMPANY_PRODUCTS.includes(x))
}

/** What the sidebar shows: the allowed products the person switched on (during onboarding or in Settings). Nothing saved yet: all allowed. */
export function useEnabledProducts(): string[] {
  const me = useMe().data
  const allowed = useAllowedProducts()
  const chosen = useUI((s) => s.chosen)
  const mine = me?.user.id ? chosen[me.user.id] : undefined
  const list = mine ? allowed.filter((x) => mine.includes(x)) : allowed
  return list.length ? list : allowed
}

/** Save the products a person wants in their sidebar (at least one). */
export function useSaveProducts() {
  const me = useMe().data
  const set = useUI((s) => s.set)
  return (list: string[]) => {
    const id = me?.user.id
    if (!id || !list.length) return
    set({ chosen: { ...useUI.getState().chosen, [id]: ALL_PRODUCTS.filter((x) => list.includes(x)) } })
  }
}
