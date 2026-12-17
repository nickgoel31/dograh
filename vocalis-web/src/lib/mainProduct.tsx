/** `?redirect=swarvo-tts-3` (or swarvo-api) on the sign-in link: the person lands in the Swarvo API, and it stays their main product. */
import * as React from 'react'
import { Navigate, useLocation } from 'react-router-dom'
import { http } from '@/lib/api/http'
import { useMe } from '@/lib/useMe'
import { useUI } from '@/store/ui'

const KEY = 'swarvo-intent'
const API_WORDS = ['swarvo-tts-3', 'swarvo-tts', 'swarvo-api', 'tts', 'api']

/** Remember what the link asked for before sign-in (sign-up, Google and a reload in between all keep it). Call once, at start-up. */
export function rememberIntent() {
  const p = new URLSearchParams(window.location.search)
  const want = (p.get('redirect') ?? p.get('product') ?? '').trim().toLowerCase().replace(/^\/+/, '')
  if (!API_WORDS.includes(want)) return
  try { localStorage.setItem(KEY, 'api') } catch { /* private browsing */ }
}

let decided: string | null | undefined

function decide(me: NonNullable<ReturnType<typeof useMe>['data']>, pathname: string): string | null {
  let asked = false
  try { asked = localStorage.getItem(KEY) === 'api'; if (asked) localStorage.removeItem(KEY) } catch { /* private browsing */ }
  if (!(me.current_workspace?.products ?? ['api']).includes('api')) return null
  if (asked) { if (me.home_product !== 'api') void http('/swarvo-api/home', { method: 'PUT', json: { home: true } }).catch(() => {}) }
  else if (me.home_product !== 'api' || (pathname !== '/' && pathname !== '/login')) return null
  useUI.getState().set({ platform: 'api' })
  return asked ? '/swarvo-api/text-to-speech' : '/swarvo-api'
}

/** Wraps the app's first page. Only decides once per visit, so switching to Voice Agents afterwards works as usual. */
export function MainProduct({ children }: { children: React.ReactNode }) {
  const me = useMe().data
  const { pathname } = useLocation()
  // Decided once and kept outside React, so a re-run of this component (React does that in development) gives the same answer.
  const [to] = React.useState(() => {
    if (!me) return null
    if (decided === undefined) decided = decide(me, pathname)
    return decided
  })
  const [gone, setGone] = React.useState(false)
  React.useEffect(() => { if (to && pathname === to) setGone(true) }, [to, pathname])
  if (to && !gone && pathname !== to) return <Navigate to={to} replace />
  return <>{children}</>
}
