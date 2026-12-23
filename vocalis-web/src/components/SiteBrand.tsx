import * as React from 'react'
import { useQuery } from '@tanstack/react-query'
import { resellerApi, type SiteBrand } from '@/lib/api/reseller'
import { BRAND, TAGLINE } from '@/config/brand'
import { useCachedMe } from '@/lib/useMe'
import { cn } from '@/lib/utils'

/** The look of the site being visited, known before anyone signs in: a reseller's own name, logo and colours on its web address. */
export function useSiteBrand(): SiteBrand & { name: string } {
  const q = useQuery({ queryKey: ['site-brand'], queryFn: resellerApi.brand, staleTime: Infinity, retry: false })
  // While a company's site is still finding out whose it is, it shows no name and no logo of ours.
  if (q.isPending && !/(^|\.)swarvoai\.com$|^localhost$|^[0-9.]+$/.test(location.hostname)) return { reseller: true, name: '', powered_by: false, tagline: '' }
  return q.data ?? { reseller: false, name: BRAND, powered_by: false, tagline: TAGLINE }
}

/** Who the page belongs to: a reseller's own name and logo when the site (or the signed-in account) is a reseller's, otherwise the platform's. */
export function useBrandIdentity() {
  const site = useSiteBrand()
  const mine = useCachedMe().data?.branding
  const reseller = !!(mine?.reseller || site.reseller)
  return { reseller, name: mine?.name || site.name || (site.reseller ? '' : BRAND), logo: mine?.logo || (site.reseller ? site.logo ?? null : null), email: (mine?.support_email || (site.reseller ? site.support_email : null)) ?? null, phone: (mine?.support_phone || (site.reseller ? site.support_phone : null)) ?? null }
}

export function BrandName() {
  return <>{useBrandIdentity().name}</>
}

/** The logo: a reseller's own, or (when it has none) a plain initial in its colour. The platform's logo only ever shows on the platform's own site. */
export function BrandMark({ size = 40, className }: { size?: number; className?: string }) {
  const { reseller, name, logo } = useBrandIdentity()
  const box = { width: size, height: size }
  if (logo) return <img src={logo} alt="" style={box} className={cn('shrink-0 rounded-xl object-contain', className)} />
  if (reseller) return <div style={{ ...box, fontSize: size * 0.5 }} className={cn('grid shrink-0 place-items-center rounded-xl bg-accent font-bold text-accent-fg', className)}>{(name || '?').trim()[0]?.toUpperCase()}</div>
  return <img src={`${import.meta.env.BASE_URL}swarvo-logo.webp`} alt="" style={box} className={cn('shrink-0 rounded-xl object-contain dark:invert', className)} />
}

function hsl(hex?: string | null): string | null {
  const m = /^#([0-9a-f]{6})$/i.exec(hex ?? '')
  if (!m) return null
  const n = parseInt(m[1], 16), r = (n >> 16) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2, d = max - min
  let h = 0, s = 0
  if (d) {
    s = d / (1 - Math.abs(2 * l - 1))
    h = max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4
    h = Math.round(h * 60); if (h < 0) h += 360
  }
  return `${h} ${Math.round(s * 100)}% ${Math.round(l * 100)}%`
}

/** Paints a reseller's colours, title and icon on the page as soon as the site is known (the signed-in app keeps them via the account's own branding). */
export function SiteBrandApplier() {
  const b = useSiteBrand()
  React.useEffect(() => {
    if (!b.reseller || !b.name) return
    const root = document.documentElement
    const c = hsl(b.primary)
    if (c) { root.style.setProperty('--accent', c); root.style.setProperty('--accent-soft', c.replace(/\d+%$/, '94%')) }
    const a = hsl(b.accent)
    if (a) root.style.setProperty('--brand-accent', a)
    document.title = b.name
    // The browser tab shows the reseller's logo, or a plain initial in its colour, never the platform's icon.
    // Every icon link goes: the page ships two, and the browser would keep using whichever still points at the platform's.
    document.querySelectorAll('link[rel~="icon"]').forEach((l) => l.remove())
    const link = document.createElement('link')
    link.rel = 'icon'
    document.head.appendChild(link)
    const initial = (b.name || '?').trim()[0]?.toUpperCase() ?? '?'
    link.href = b.logo || `data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="${b.primary || '#2563eb'}"/><text x="32" y="44" font-size="34" font-family="Arial" font-weight="700" text-anchor="middle" fill="#fff">${initial.replace(/[<>&"]/g, '')}</text></svg>`)}`
    try { localStorage.setItem('site-tab', JSON.stringify({ name: b.name, icon: link.href })) } catch { /* private browsing */ }
  }, [b.reseller, b.primary, b.accent, b.name, b.logo])
  return null
}
