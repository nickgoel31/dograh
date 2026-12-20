import * as React from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { http } from '@/lib/api/http'
import { USE_MOCKS } from '@/lib/api/env'
import { loadSetup, saveSetup, EMPTY } from '@/pages/OnboardingPage'
import { useMe } from '@/lib/useMe'
import { useData } from '@/store/data'
import { useUI } from '@/store/ui'

export { loadSetup }

/** Opens by itself for a new account with no agents (once). Set to false to leave it one tap away on Home instead. */
const AUTO_OPEN = true

/** Sends a new account to the /onboarding page once, and anyone who asks for the setup guide (Home page, search bar). */
export function GetStarted() {
  const me = useMe().data
  const userId = me?.user.id ?? ''
  const nav = useNavigate()
  const { pathname } = useLocation()
  const guide = useUI((s) => s.guide)
  const setUI = useUI((s) => s.set)
  const agents = useData((s) => s.agents)
  const agentsLoaded = useData((s) => s.agentsLoaded)
  const welcome = useQuery({ queryKey: ['welcome'], queryFn: () => http<{ bonus: number; currency: string; minutes_available: number }>('/billing/welcome'), enabled: !USE_MOCKS && !!userId, staleTime: Infinity })
  React.useEffect(() => { if (guide) { setUI({ guide: false }); nav('/onboarding') } }, [guide, setUI, nav])
  React.useEffect(() => {
    if (!userId || !agentsLoaded || !welcome.data || pathname === '/onboarding') return
    const s = loadSetup(userId)
    let oldSeen = false
    try { oldSeen = localStorage.getItem(`swarvo-welcome:${userId}`) === '1' } catch { oldSeen = true }
    if (AUTO_OPEN && useUI.getState().platform !== 'api' && me?.home_product !== 'api' && !s?.autoShown && !s?.finished && !oldSeen && agents.length === 0) {
      saveSetup(userId, { ...(s ?? { step: 0, form: EMPTY }), autoShown: true })
      nav('/onboarding')
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [userId, agentsLoaded, welcome.data])
  return null
}
