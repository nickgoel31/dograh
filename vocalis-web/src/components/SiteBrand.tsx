import * as React from 'react'
import { useQuery } from '@tanstack/react-query'
import { resellerApi, type SiteBrand } from '@/lib/api/reseller'
import { BRAND, TAGLINE } from '@/config/brand'

/** The look of the site being visited, known before anyone signs in: a reseller's own name, logo and colours on its web address. */
export function useSiteBrand(): SiteBrand & { name: string } {
  const q = useQuery({ queryKey: ['site-brand'], queryFn: resellerApi.brand, staleTime: Infinity, retry: false })
  return q.data ?? { reseller: false, name: BRAND, powered_by: false, tagline: TAGLINE }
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
    if (!b.reseller) return
    const root = document.documentElement
    const c = hsl(b.primary)
    if (c) { root.style.setProperty('--accent', c); root.style.setProperty('--accent-soft', c.replace(/\d+%$/, '94%')) }
    const a = hsl(b.accent)
    if (a) root.style.setProperty('--brand-accent', a)
    document.title = b.name
    if (b.logo) {
      let link = document.querySelector<HTMLLinkElement>('link[rel~="icon"]')
      if (!link) { link = document.createElement('link'); link.rel = 'icon'; document.head.appendChild(link) }
      link.href = b.logo
    }
  }, [b.reseller, b.primary, b.accent, b.name, b.logo])
  return null
}
