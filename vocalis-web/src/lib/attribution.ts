/** Which ad or page brought a visitor: the utm tags on the first page they open, kept until they sign up (first touch wins). */
import { http } from './api/http'

const KEY = 'swarvo_attribution'
const TAGS = ['source', 'medium', 'campaign', 'content', 'term'] as const

export function captureAttribution(): void {
  try {
    if (localStorage.getItem(KEY)) return
    const q = new URLSearchParams(window.location.search)
    const found: Record<string, string> = {}
    for (const t of TAGS) { const v = q.get(`utm_${t}`); if (v) found[t] = v.slice(0, 120) }
    if (!found.source) return // no tags: nothing to remember
    found.landing = (window.location.host + window.location.pathname).slice(0, 300)
    if (document.referrer) found.referrer = document.referrer.slice(0, 300)
    localStorage.setItem(KEY, JSON.stringify(found))
  } catch { /* private mode: skip */ }
}

/** Once signed in, hand the saved tags to the server (it keeps them only for brand-new accounts) and forget them here. */
export async function sendAttribution(): Promise<void> {
  try {
    const raw = localStorage.getItem(KEY)
    if (!raw) return
    await http('/auth/attribution', { method: 'POST', json: JSON.parse(raw) })
    localStorage.removeItem(KEY)
  } catch { /* try again next visit */ }
}
