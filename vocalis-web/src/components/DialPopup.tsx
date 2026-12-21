import * as React from 'react'
import { createPortal } from 'react-dom'
import { Phone, X } from '@/components/icons'
import { ivrApi, type IvrDial } from '@/lib/api/ivr'
import { cn } from '@/lib/utils'

/** The server sends times without a zone: they are UTC, so say so, or the browser reads them as local time and the timer sits at zero. */
const ms = (t?: string | null) => (t ? new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(t) ? t : t + 'Z').getTime() : NaN)
const clock = (s: number) => `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
const STEPS = [['calling', 'Dialing'], ['ringing', 'Ringing'], ['answered', 'Connected'], ['ended', 'Ended']] as const
const LEVEL: Record<IvrDial['status'], number> = { calling: 0, ringing: 1, answered: 2, ended: 3, no_answer: 3, busy: 3, failed: 3, cancelled: 3 }
const HEAD: Record<IvrDial['status'], string> = { calling: 'Dialing…', ringing: 'Ringing…', answered: 'Call in progress', ended: 'Call ended', no_answer: 'No answer', busy: 'Line busy', failed: "Couldn't connect", cancelled: 'Cancelled' }

/** A small card at the bottom of the screen that follows one hand-dialled call: dialing, ringing, connected (with a timer), ended, or why it did not connect. */
export function DialPopup({ dialId, onClose, onAgain, onUpdate }: { dialId: string; onClose: () => void; onAgain: (number: string) => void; onUpdate?: (d: IvrDial) => void }) {
  const [d, setD] = React.useState<IvrDial | null>(null)
  const [err, setErr] = React.useState('')
  const [now, setNow] = React.useState(() => Date.now())
  React.useEffect(() => {
    let stop = false
    let timer: ReturnType<typeof setTimeout>
    const tick = async () => {
      try {
        const x = await ivrApi.dialStatus(dialId)
        if (stop) return
        setD(x); setErr(''); onUpdate?.(x)
        if (!x.done) timer = setTimeout(tick, 1500)
      } catch (e) { if (!stop) { setErr(e instanceof Error ? e.message : 'Lost touch with the call status.'); timer = setTimeout(tick, 4000) } }
    }
    void tick()
    return () => { stop = true; clearTimeout(timer) }
  }, [dialId]) // eslint-disable-line react-hooks/exhaustive-deps
  React.useEffect(() => { const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t) }, [])

  const status = d?.status ?? 'calling'
  const bad = ['no_answer', 'busy', 'failed', 'cancelled'].includes(status)
  const level = LEVEL[status]
  const from = ms(d?.answered_at) || (status === 'answered' ? ms(d?.started_at) : NaN)
  const talk = Number.isFinite(from) ? Math.max(0, Math.floor(((d?.done && d.ended_at ? ms(d.ended_at) : now) - from) / 1000)) : 0
  const wait = Number.isFinite(ms(d?.started_at)) ? Math.max(0, Math.floor((now - ms(d?.started_at)) / 1000)) : 0
  return createPortal(
    <div role="status" aria-live="polite" className="fixed bottom-5 right-5 z-[60] w-[320px] rounded-2xl border bg-surface p-4 shadow-2xl">
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <span className={cn('grid h-9 w-9 place-items-center rounded-full', bad ? 'bg-bad/10 text-bad' : status === 'ended' ? 'bg-muted text-soft' : status === 'answered' ? 'bg-ok/10 text-ok' : 'bg-accent-soft text-accent')}>
            <Phone size={16} className={status === 'calling' || status === 'ringing' ? 'animate-pulse' : ''} />
          </span>
          <div><div className="text-[14px] font-semibold">{HEAD[status]}</div><div className="text-xs text-soft">{d?.name ? `${d.name} · ` : ''}{d?.number ?? ''}</div></div>
        </div>
        <button type="button" onClick={onClose} aria-label="Close" className="rounded-md p-1 text-soft hover:bg-muted"><X size={14} /></button>
      </div>
      {!bad && (
        <div className="mt-3 flex items-center gap-1.5">
          {STEPS.map(([k, label], i) => (
            <div key={k} className="flex-1">
              <div className={cn('h-1.5 rounded-full', i <= level ? (status === 'ended' ? 'bg-soft' : 'bg-accent') : 'bg-muted')} />
              <div className={cn('mt-1 text-[10.5px]', i <= level ? 'font-medium text-ink' : 'text-soft')}>{label}</div>
            </div>
          ))}
        </div>
      )}
      <div className="mt-3 text-[13px]">
        {status === 'answered' && <div className="flex items-center justify-between"><span className="text-ok">● Connected. They picked up.</span><span className="font-mono text-base">{clock(talk)}</span></div>}
        {(status === 'calling' || status === 'ringing') && <div className="flex items-center justify-between text-soft"><span>{status === 'ringing' ? 'Their phone is ringing…' : 'Placing the call…'}</span><span className="font-mono">{clock(wait)}</span></div>}
        {status === 'ended' && <div className="text-soft">Call lasted <b className="text-ink">{clock(d?.seconds || talk)}</b>. {d?.reason ?? ''}</div>}
        {bad && <div className="rounded-lg bg-bad/10 p-2.5 text-bad">{d?.reason ?? 'The call did not connect.'}</div>}
        {err && <div className="mt-1 text-xs text-warn">{err}</div>}
      </div>
      {d?.done && <button type="button" className="mt-3 w-full rounded-lg border py-1.5 text-[13px] font-medium hover:bg-muted" onClick={() => onAgain(d.number)}>{bad ? 'Try again' : 'Call again'}</button>}
    </div>,
    document.body,
  )
}
