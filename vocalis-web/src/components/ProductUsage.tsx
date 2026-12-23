import { MessageSquare, Mic, Phone, Volume2 } from '@/components/icons'
import { cn } from '@/lib/utils'

export type Product = 'all' | 'voice' | 'ivr' | 'tts' | 'chat'
export type ProductRow = { product: Exclude<Product, 'all'>; count: number; minutes: number; value: number }

export const PRODUCT_INFO = {
  voice: { label: 'AI voice agents', icon: Mic, unit: 'calls' },
  ivr: { label: 'IVR menus', icon: Phone, unit: 'calls' },
  tts: { label: 'Text to speech', icon: Volume2, unit: 'requests' },
  chat: { label: 'Chat', icon: MessageSquare, unit: 'replies' },
} as const

/** What each product used in the chosen period. Choosing one shows only its spending below. */
export function ProductUsage({ rows, show, selected, onSelect, money }: { rows: ProductRow[]; show: ProductRow['product'][]; selected: Product; onSelect: (p: Product) => void; money: (n: number) => string }) {
  return (
    <div className={cn('grid gap-4 sm:grid-cols-2', show.length > 2 && 'xl:grid-cols-4')}>
      {show.map((k) => {
        const r = rows.find((x) => x.product === k) ?? { product: k, count: 0, minutes: 0, value: 0 }
        const { label, icon: Icon, unit } = PRODUCT_INFO[k]
        return (
          <button key={k} type="button" aria-pressed={selected === k} onClick={() => onSelect(selected === k ? 'all' : k)}
            className={cn('rounded-2xl border bg-surface p-4 text-left transition-colors hover:border-accent/50', selected === k && 'border-accent ring-1 ring-accent')}>
            <div className="flex items-center gap-2 text-sm font-medium"><Icon size={15} className="text-accent" />{label}</div>
            <div className="num mt-3 text-2xl font-semibold">{money(r.value)}</div>
            <div className="num mt-1 text-xs text-soft">{k === 'chat' ? `${r.count} ${unit}` : `${r.minutes} min · ${r.count} ${unit}`}</div>
          </button>
        )
      })}
    </div>
  )
}
