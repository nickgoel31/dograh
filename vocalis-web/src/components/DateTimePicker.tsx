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
    const h = Math.min(box.current?.scrollHeight ?? 340, window.innerHeight - 16)
    const below = window.innerHeight - r.bottom - 12
    const top = below >= h ? r.bottom + 6 : r.top - 12 >= h ? r.top - h - 6 : window.innerHeight - h - 8 // under the field, else above it, else pinned to the bottom of the screen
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
        <div ref={box} role="dialog" aria-label="Date and time picker" data-picker
          onPointerDown={(e) => e.stopPropagation()} onFocus={(e) => e.stopPropagation()}  // a dialog around the page must not treat a click here as "outside" and close or steal it
          style={{ position: 'fixed', top: at?.top ?? 0, left: at?.left ?? 0, width, zIndex: 2147483000, pointerEvents: 'auto', maxHeight: 'calc(100vh - 16px)', overflowY: 'auto', visibility: at ? 'visible' : 'hidden' }}
          className="rounded-3xl border border-line/70 bg-surface shadow-[0_24px_60px_-12px_rgba(20,24,60,0.28)] ring-1 ring-black/5">{children}</div>, document.body)}
    </>
  )
}

/** The coloured band on top: what is picked right now, at a glance. */
function Band({ label, big, small }: { label: string; big: string; small?: string }) {
  return (
    <div className="bg-gradient-to-br from-accent to-accent/80 px-5 py-4 text-white">
      <div className="text-[11px] font-medium uppercase tracking-[0.14em] text-white/70">{label}</div>
      <div className="mt-0.5 flex items-baseline justify-between gap-3"><span className="text-[22px] font-semibold leading-tight">{big}</span>{small && <span className="text-[15px] font-medium text-white/90">{small}</span>}</div>
    </div>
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
    <div className="px-4 pb-3 pt-4">
      <div className="mb-3 flex items-center justify-between">
        <button type="button" onClick={() => step(-1)} aria-label="Previous month" className="grid h-9 w-9 place-items-center rounded-full border text-soft transition hover:border-accent hover:text-accent"><ArrowLeft size={15} /></button>
        <div className="text-[15px] font-semibold">{MONTHS[view.getMonth()]} <span className="font-normal text-soft">{view.getFullYear()}</span></div>
        <button type="button" onClick={() => step(1)} aria-label="Next month" className="grid h-9 w-9 place-items-center rounded-full border text-soft transition hover:border-accent hover:text-accent"><ArrowRight size={15} /></button>
      </div>
      <div className="grid grid-cols-7 gap-y-1 text-center">
        {WEEK.map((d) => <div key={d} className="pb-1.5 text-[11px] font-semibold uppercase tracking-wide text-soft/80">{d}</div>)}
        {cells.map((d, i) => {
          if (!d) return <div key={i} />
          const off = !!min && d < min
          const chosen = !!value && isoDay(d) === isoDay(value)
          const now = isoDay(d) === isoDay(today)
          return <button key={i} type="button" disabled={off} onClick={() => onPick(d)} aria-label={showDay(d)} aria-pressed={chosen}
            className={cn('relative mx-auto grid h-10 w-10 place-items-center rounded-full text-[14px] transition', chosen ? 'bg-accent font-semibold text-white shadow-md shadow-accent/30' : off ? 'cursor-not-allowed text-soft/30' : 'hover:bg-accent-soft hover:text-accent')}>
            {d.getDate()}{now && !chosen && <span className="absolute bottom-1 h-1 w-1 rounded-full bg-accent" />}
          </button>
        })}
      </div>
    </div>
  )
}

const pill = (on: boolean) => cn('grid h-9 w-full place-items-center rounded-full text-[13px] font-medium tabular-nums transition', on ? 'bg-accent text-white shadow-md shadow-accent/30' : 'bg-muted/60 text-ink hover:bg-accent-soft hover:text-accent')

/** Hours and minutes as tidy rows of buttons, then AM / PM. Choosing AM or PM is the last step, so it calls onDone. */
function Clock12Pick({ value, onChange, onDone }: { value: Clock12 | null; onChange: (c: Clock12) => void; onDone: () => void }) {
  const c = value ?? { h: 9, m: 0, pm: false }
  const mins = Array.from({ length: 12 }, (_, i) => i * 5)
  const row = (label: string, items: React.ReactNode) => (<div><div className="mb-1.5 text-[11px] font-semibold uppercase tracking-wide text-soft/80">{label}</div><div className="grid grid-cols-6 gap-1.5">{items}</div></div>)
  return (
    <div className="space-y-3 px-4 pb-4 pt-3">
      {row('Hour', Array.from({ length: 12 }, (_, i) => i + 1).map((h) => <button key={h} type="button" onClick={() => onChange({ ...c, h })} className={pill(value != null && c.h === h)}>{h}</button>))}
      {row('Minute', (mins.includes(c.m) ? mins : [...mins.slice(0, 11), c.m]).map((m) => <button key={m} type="button" onClick={() => onChange({ ...c, m })} className={pill(value != null && c.m === m)}>{pad(m)}</button>))}
      <div className="grid grid-cols-2 gap-1 rounded-full bg-muted/70 p-1">
        {[false, true].map((pm) => <button key={String(pm)} type="button" onClick={() => { onChange({ ...c, pm }); onDone() }}
          className={cn('h-9 rounded-full text-[13px] font-semibold transition', value != null && c.pm === pm ? 'bg-surface text-accent shadow-sm' : 'text-soft hover:text-ink')}>{pm ? 'PM' : 'AM'}</button>)}
      </div>
    </div>
  )
}

type Common = { value: string; onChange: (v: string) => void; placeholder?: string; 'aria-label'?: string; className?: string; min?: string; clearable?: boolean }

export function TimePicker({ value, onChange, placeholder = 'Pick a time', className, ...a }: Common) {
  const [open, setOpen] = React.useState(false)
  const c = parseClock(value)
  return (
    <div className={className}>
      <Pop open={open} setOpen={setOpen} width={320} trigger={<><Clock size={16} className="shrink-0 text-soft" /><span className={cn('flex-1 truncate', !c && 'text-soft')} aria-label={a['aria-label']}>{c ? showClock(c) : placeholder}</span></>}>
        <Band label="Time" big={c ? showClock(c) : '— : —'} />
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
      <Pop open={open} setOpen={setOpen} width={336} trigger={<><Calendar size={16} className="shrink-0 text-soft" /><span className={cn('flex-1 truncate', !d && 'text-soft')} aria-label={a['aria-label']}>{d ? showDay(d) : placeholder}</span></>}>
        <Band label="Date" big={d ? d.toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' }) : 'Choose a day'} small={d ? String(d.getFullYear()) : undefined} />
        <Month value={d} min={lo} onPick={(x) => { onChange(isoDay(x)); setOpen(false) }} />
        <div className="flex items-center justify-between border-t px-4 py-2.5 text-[13px]">
          <button type="button" className="rounded-full px-3 py-1.5 font-semibold text-accent transition hover:bg-accent-soft" onClick={() => { onChange(today); setOpen(false) }}>Today</button>
          {clearable && value && <button type="button" className="rounded-full px-3 py-1.5 text-soft transition hover:bg-muted" onClick={() => { onChange(''); setOpen(false) }}>Clear</button>}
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
      <Pop open={open} setOpen={setOpen} width={336} trigger={<><Calendar size={16} className="shrink-0 text-soft" /><span className={cn('flex-1 truncate', !d && 'text-soft')} aria-label={a['aria-label']}>{d ? `${showDay(d)}${t ? ` · ${showClock(t)}` : ''}` : placeholder}</span></>}>
        <Band label="Date and time" big={d ? d.toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'long' }) : 'Choose a day'} small={t ? showClock(t) : 'Choose a time'} />
        <div className="flex gap-1.5 px-4 pt-3 text-[13px]">
          <button type="button" onClick={() => quick(0)} className="rounded-full border px-3.5 py-1.5 font-medium transition hover:border-accent hover:text-accent">Today</button>
          <button type="button" onClick={() => quick(1)} className="rounded-full border px-3.5 py-1.5 font-medium transition hover:border-accent hover:text-accent">Tomorrow</button>
          {clearable && value && <button type="button" onClick={() => { onChange(''); setOpen(false) }} className="ml-auto rounded-full px-3 py-1.5 text-soft transition hover:bg-muted">Clear</button>}
        </div>
        <Month value={d} min={lo} onPick={(x) => put(x, t)} />
        <div className="border-t"><div className="flex items-center gap-1.5 px-4 pt-3 text-xs font-semibold uppercase tracking-wide text-soft"><Clock size={13} />Time</div>
          <Clock12Pick value={t} onChange={(c) => put(d, c)} onDone={() => setOpen(false)} /></div>
      </Pop>
    </div>
  )
}
