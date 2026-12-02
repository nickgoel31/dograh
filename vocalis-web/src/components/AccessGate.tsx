import * as React from 'react'
import { EmptyState } from '@/components/shared'
import { USE_MOCKS } from '@/lib/api'
import { useMe, useSees } from '@/lib/useMe'

/**
 * Shows a page only when this account may see it. A sub-account sees neither the wallet nor prices unless the platform owner switched them on;
 * the server refuses those requests too, so this is the friendly version of the same rule.
 */
export function AccessGate({ need, children }: { need: 'wallet' | 'pricing'; children: React.ReactNode }) {
  const me = useMe()
  const sees = useSees()
  if (me.isPending && !USE_MOCKS) return null
  if (need === 'wallet' ? sees.wallet : sees.pricing) return <>{children}</>
  return (
    <EmptyState emoji="🔒" title={need === 'wallet' ? 'Billing is managed from the main account' : 'Prices are shown on the main account'}
      text="Calls from this account are paid for by the main account. Ask the owner of the main account if you need to see this." />
  )
}
