import * as React from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { ArrowLeft } from '@/components/icons'
import { agentsApi, toAgent } from '@/lib/api/agents'
import { queryClient } from '@/lib/query'
import { useData } from '@/store/data'
import { useUI } from '@/store/ui'

const freshStart = () => queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== 'me' && q.queryKey[0] !== 'site-brand' }) // nothing from one account shows in the other

/** Wraps an agent page opened from the main account with ?sub=<sub-account id>: every request on it goes to that sub-account,
 * while the sidebar and the rest of the app stay in the main account. Leaving the page puts everything back. */
export function SubScope({ children }: { children: React.ReactNode }) {
  const [sp] = useSearchParams()
  const [sub] = React.useState(() => (sp.get('sub') ? { id: sp.get('sub')!, name: sp.get('subName') || 'a sub-account' } : null))
  const [ready, setReady] = React.useState(!sub)
  React.useLayoutEffect(() => {
    if (!sub) return
    useUI.getState().set({ acting: sub }); freshStart(); setReady(true)
    return () => {
      useUI.getState().set({ acting: null }); freshStart()
      agentsApi.list().then((rows) => useData.getState().setAgents(rows.map((a) => toAgent(a)))).catch(() => {})
    }
  }, [sub])
  if (!ready) return null
  if (!sub) return <>{children}</>
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3 rounded-xl border border-accent/30 bg-accent-soft px-4 py-2.5 text-sm">
        <span>You're editing an agent in <b>{sub.name}</b>. Changes save to that sub-account.</span>
        <Link to="/agents" className="ml-auto flex items-center gap-1 font-medium text-accent"><ArrowLeft size={14} />Back to my agents</Link>
      </div>
      {children}
    </>
  )
}
