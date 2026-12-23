/** '#2e33cc' -> [hue, saturation %, lightness %] */
function hsl(hex?: string | null): [number, number, number] | null {
  const m = /^#([0-9a-f]{6})$/i.exec(hex ?? '')
  if (!m) return null
  const n = parseInt(m[1], 16), r = (n >> 16) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255
  const max = Math.max(r, g, b), min = Math.min(r, g, b), l = (max + min) / 2, d = max - min
  const s = d === 0 ? 0 : d / (1 - Math.abs(2 * l - 1))
  const h = d === 0 ? 0 : max === r ? ((g - b) / d) % 6 : max === g ? (b - r) / d + 2 : (r - g) / d + 4
  return [Math.round((h * 60 + 360) % 360), Math.round(s * 100), Math.round(l * 100)]
}

/** Text on top of a colour: dark on a bright one (yellow, cyan...), white otherwise. */
function textOn(hex: string): string {
  const n = parseInt(hex.slice(1), 16)
  const lin = (v: number) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4)
  const lum = 0.2126 * lin((n >> 16) / 255) + 0.7152 * lin(((n >> 8) & 255) / 255) + 0.0722 * lin((n & 255) / 255)
  return lum > 0.35 ? '228 40% 6%' : '0 0% 100%'
}

const VARS = ['--accent', '--accent-soft', '--accent-fg', '--accent-2']

/** Paints the main and second colour across the app. `buttons` also colours the solid buttons (company sites). */
export function paintBrand(main: string | null | undefined, second: string | null | undefined, dark: boolean, buttons: boolean) {
  const root = document.documentElement
  VARS.forEach((v) => root.style.removeProperty(v))
  const c = hsl(main), a = hsl(second)
  // A colour picked for a white page can vanish on a dark one, so lift it there.
  const value = ([h, s, l]: [number, number, number]) => `${h} ${s}% ${dark ? Math.max(l, 66) : l}%`
  if (c) {
    root.style.setProperty('--accent', value(c))
    root.style.setProperty('--accent-soft', `${c[0]} ${dark ? '40% 16%' : `${c[1]}% 95%`}`)
    root.style.setProperty('--accent-fg', dark ? '228 40% 6%' : textOn(main!))
  }
  if (a) root.style.setProperty('--accent-2', value(a))
  root.classList.toggle('brand-buttons', buttons && !!c)
}
