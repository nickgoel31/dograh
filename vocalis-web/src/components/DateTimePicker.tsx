import * as React from 'react'
import { createPortal } from 'react-dom'
import { ArrowLeft, ArrowRight, CalendarCheck as Calendar, Clock } from '@/components/icons'
import { cn } from '@/lib/utils'

/* Date, time and date-and-time pickers. They take and give the same text the browser's own inputs do
   ("2026-03-31", "09:30", "2026-03-31T09:30"), so they drop in anywhere. A picker closes by itself as soon as the last choice is made
   (the day, or AM / PM), and also when you click away or press Escape. */

const pad = (n: number) => String(n).padStart(2, '0')
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December']
const WEEK = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su']
const isoDay = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
const parseDay = (s: string) => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s || ''); return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])) : null }
type Clock12 = { h: number; m: number; pm: boolean }
const parseClock = (s: string): Clock12 | null => { const m = /(\d{1,2}):(\d{2})$/.exec(s || ''); if (!m) return null; const h = Number(m[1]); return { h: h % 12 === 0 ? 12 : h % 12, m: Number(m[2]), pm: h >= 12 } }
const to24 = (c: Clock12) => `${pad((c.h % 12) + (c.pm ? 12 : 0))}:${pad(c.m)}`
const showClock = (c: Clock12) => `${c.h}:${pad(c.m)} ${c.pm ? 'PM' : 'AM'}`
const showDay = (d: Date) => d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })

/** A button that opens a floating panel under it. The panel lives on the page itself so a dialog never clips it. */
function Pop({ trigger, children, open, setOpen, width = 288 }: { trigger: React.ReactNode; children: React.ReactNode; open: boolean; setOpen: (o: boolean) => void; width?: number }) {
  const btn = React.useRef<HTMLButtonElement>(null)
  const box = React.useRef<HTMLDivElement>(null)
  const [at, setAt] = React.useState<{ top: number; left: number } | null>(null)
  React.useLayoutEffect(() => {
    if (!open || !btn.current) return
    const r = btn.current.getBoundingClientRect()
    const h = box.current?.offsetHeight ?? 340
    const below = window.innerHeight - r.bottom
    const top = below < h + 12 && r.top > h + 12 ? r.top - h - 6 : r.bottom + 6
    setAt({ top: Math.max(8, top), left: Math.min(Math.max(8, r.left), window.innerWidth - width - 8) })
  }, [open, width])
  React.useEffect(() => {
    if (!open) return
    const away = (e: PointerEvent) => { const t = e.target as Node; if (!box.current?.contains(t) && !btn.current?.contains(t)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setOpen(false); btn.current?.focus() } }
    const shut = () => setOpen(false)
    const moved = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('pointerdown', away); document.addEventListener('keydown', esc, true); window.addEventListener('scroll', moved, true)
    window.addEventListener('resize', shut)
    return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', esc, true); window.removeEventListener('scroll', moved, true); window.removeEventListener('resize', shut) }
  }, [open, setOpen])
  return (
    <>
      <button ref={btn} type="button" aria-haspopup="dialog" aria-expanded={open} onClick={() => setOpen(!open)}
        className={cn('flex h-10 w-full items-center gap-2 rounded-xl border bg-surface px-3 text-left text-sm transition hover:border-accent focus:outline-none focus-visible:ring-2 focus-visible:ring-accent/40', open && 'border-accent ring-2 ring-accent/20')}>{trigger}</button>
      {open && createPortal(
        <div ref={box} role="dialog" style={{ position: 'fixed', top: at?.top ?? -9999, left: at?.left ?? -9999, width, zIndex: 9999 }}
          className="overflow-hidden rounded-2xl border bg-surface p-3 shadow-2xl ring-1 ring-black/5">{children}</div>, document.body)}
    </>
  )
}

function Month({ value, onPick, min }: { value: Date | null; onPick: (d: Date) => void; min?: Date | null }) {
  const today = new Date(); today.setHours(0, 0, 0, 0)
  const [view, setView] = React.useState(() => { const b = value ?? today; return new Date(b.getFullYear(), b.getMonth(), 1) })
  const lead = (view.getDay() + 6) % 7 // weeks start on Monday
  const count = new Date(view.getFullYear(), view.getMonth() + 1, 0).getDate()
  const cells: (Date | null)[] = [...Array(lead).fill(null), ...Array.from({ length: count }, (_, i) => new Date(view.getFullYear(), view.getMonth(), i + 1))]
  const step = (n: number) => setView(new Date(view.getFullYear(), view.getMonth() + n, 1))
  return (
    <div>
      <div className="mb-2 flex items-center justify-between">
        <button type="button" onClick={() => step(-1)} aria-label="Previous month" className="grid h-8 w-8 place-items-center rounded-lg text-soft transition hover:bg-muted hover:text-ink"><ArrowLeft size={15} /></button>
        <div className="text-sm font-semibold">{MONTHS[view.getMonth()]} {view.getFullYear()}</div>
        <button type="button" onClick={() => step(1)} aria-label="Next month" className="grid h-8 w-8 place-items-center rounded-lg text-soft transition hover:bg-muted hover:text-ink"><ArrowRight size={15} /></button>
      </div>
      <div className="grid grid-cols-7 gap-y-0.5 text-center">
        {WEEK.map((d) => <div key={d} className="pb-1 text-[11px] font-medium text-soft">{d}</div>)}
        {cells.map((d, i) => {
          if (!d) return <div key={i} />
          const off = !!min && d < min
          const chosen = !!value && isoDay(d) === isoDay(value)
          const now = isoDay(d) === isoDay(today)
          return <button key={i} type="button" disabled={off} onClick={() => onPick(d)} aria-label={showDay(d)} aria-pressed={chosen}
            className={cn('mx-auto grid h-9 w-9 place-items-center rounded-full text-[13px] transition', chosen ? 'bg-accent font-semibold text-white shadow-sm' : off ? 'text-soft/40' : 'hover:bg-accent-soft hover:text-accent', now && !chosen && 'font-semibold text-accent ring-1 ring-accent/40')}>{d.getDate()}</button>
        })}
      </div>
    </div>
  )
}

const chip = (on: boolean) => cn('grid h-9 place-items-center rounded-lg text-[13px] transition', on ? 'bg-accent font-semibold text-white shadow-sm' : 'hover:bg-accent-soft hover:text-accent')

/** Hours, minutes and AM / PM side by side. Choosing AM or PM is the last step, so it calls onDone. */
function Clock12Pick({ value, onChange, onDone }: { value: Clock12 | null; onChange: (c: Clock12) => void; onDone: () => void }) {
  const c = value ?? { h: 9, m: 0, pm: false }
  const mins = Array.from({ length: 12 }, (_, i) => i * 5)
  const odd = !mins.includes(c.m)
  return (
    <div className="grid grid-cols-[1fr_1fr_auto] gap-3">
      <div><div className="mb-1 text-[11px] font-medium text-soft">Hour</div>
        <div className="grid grid-cols-3 gap-1">{Array.from({ length: 12 }, (_, i) => i + 1).map((h) => <button key={h} type="button" onClick={() => onChange({ ...c, h })} className={chip(value != null && c.h === h)}>{h}</button>)}</div></div>
      <div><div className="mb-1 text-[11px] font-medium text-soft">Minute</div>
        <div className="grid grid-cols-3 gap-1">{(odd ? [c.m, ...mins] : mins).slice(0, 12).map((m) => <button key={m} type="button" onClick={() => onChange({ ...c, m })} className={chip(value != null && c.m === m)}>{pad(m)}</button>)}</div></div>
      <div><div className="mb-1 text-[11px] font-medium text-soft">&nbsp;</div>
        <div className="grid gap-1">{[false, true].map((pm) => <button key={String(pm)} type="button" onClick={() => { onChange({ ...c, pm }); onDone() }} className={cn(chip(value != null && c.pm === pm), 'w-12')}>{pm ? 'PM' : 'AM'}</button>)}</div></div>
    </div>
  )
}

type Common = { value: string; onChange: (v: string) => void; placeholder?: string; 'aria-label'?: string; className?: string; min?: string; clearable?: boolean }

export function TimePicker({ value, onChange, placeholder = 'Pick a time', className, ...a }: Common) {
  const [open, setOpen] = React.useState(false)
  const c = parseClock(value)
  return (
    <div className={className}>
      <Pop open={open} setOpen={setOpen} width={296} trigger={<><Clock size={16} className="shrink-0 text-soft" /><span className={cn('flex-1 truncate', !c && 'text-soft')} aria-label={a['aria-label']}>{c ? showClock(c) : placeholder}</span></>}>
        <Clock12Pick value={c} onChange={(n) => onChange(to24(n))} onDone={() => setOpen(false)} />
      </Pop>
    </div>
  )
}

export function DatePicker({ value, onChange, placeholder = 'Pick a date', className, min, clearable = true, ...a }: Common) {
  const [open, setOpen] = React.useState(false)
  const d = parseDay(value)
  const lo = parseDay(min ?? '')
  const today = isoDay(new Date())
  return (
    <div className={className}>
      <Pop open={open} setOpen={setOpen} trigger={<><Calendar size={16} className="shrink-0 text-soft" /><span className={cn('flex-1 truncate', !d && 'text-soft')} aria-label={a['aria-label']}>{d ? showDay(d) : placeholder}</span></>}>
        <Month value={d} min={lo} onPick={(x) => { onChange(isoDay(x)); setOpen(false) }} />
        <div className="mt-2 flex items-center justify-between border-t pt-2 text-[13px]">
          <button type="button" className="rounded-lg px-2 py-1 font-medium text-accent hover:bg-accent-soft" onClick={() => { onChange(today); setOpen(false) }}>Today</button>
          {clearable && value && <button type="button" className="rounded-lg px-2 py-1 text-soft hover:bg-muted" onClick={() => { onChange(''); setOpen(false) }}>Clear</button>}
        </div>
      </Pop>
    </div>
  )
}

export function DateTimePicker({ value, onChange, placeholder = 'Pick a date and time', className, min, clearable = true, ...a }: Common) {
  const [open, setOpen] = React.useState(false)
  const [d0, t0] = (value || '').split('T')
  const d = parseDay(d0), t = parseClock(t0 ?? '')
  const lo = parseDay((min ?? '').slice(0, 10))
  const put = (day: Date | null, clock: Clock12 | null) => onChange(`${isoDay(day ?? new Date())}T${to24(clock ?? { h: 9, m: 0, pm: false })}`)
  const quick = (n: number) => { const x = new Date(); x.setDate(x.getDate() + n); put(x, t) }
  return (
    <div className={className}>
      <Pop open={open} setOpen={setOpen} width={312} trigger={<><Calendar size={16} className="shrink-0 text-soft" /><span className={cn('flex-1 truncate', !d && 'text-soft')} aria-label={a['aria-label']}>{d ? `${showDay(d)}${t ? ` · ${showClock(t)}` : ''}` : placeholder}</span></>}>
        <div className="mb-2 flex gap-1.5 text-[13px]">
          <button type="button" onClick={() => quick(0)} className="rounded-full border px-3 py-1 font-medium transition hover:border-accent hover:text-accent">Today</button>
          <button type="button" onClick={() => quick(1)} className="rounded-full border px-3 py-1 font-medium transition hover:border-accent hover:text-accent">Tomorrow</button>
          {clearable && value && <button type="button" onClick={() => { onChange(''); setOpen(false) }} className="ml-auto rounded-full px-3 py-1 text-soft hover:bg-muted">Clear</button>}
        </div>
        <Month value={d} min={lo} onPick={(x) => put(x, t)} />
        <div className="mt-3 border-t pt-3"><div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-soft"><Clock size={13} />Time</div>
          <Clock12Pick value={t} onChange={(c) => put(d, c)} onDone={() => setOpen(false)} /></div>
      </Pop>
    </div>
  )
}
