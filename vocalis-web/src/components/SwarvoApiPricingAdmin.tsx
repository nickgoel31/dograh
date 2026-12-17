/** Admin: the Swarvo API price list and promotions. Saved changes apply to the next request, no deploy needed. */
import * as React from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Button, Card, Field, Input, Switch } from '@/components/ui'
import { DatePicker } from '@/components/DateTimePicker'
import { http } from '@/lib/api/http'

type Step = { from_minutes: string; rate: string }
type Promo = { name: string; rate: string; active: boolean; start: string; end: string; after_minutes: string; up_to_minutes: string }
type Saved = { steps: { from_minutes: number; rate: number }[]; promos: { name: string; rate: number; active: boolean; start: string | null; end: string | null; after_minutes: number; up_to_minutes: number | null }[] }

const load = (s: Saved) => ({
  steps: s.steps.map((x) => ({ from_minutes: String(x.from_minutes), rate: String(x.rate) })) as Step[],
  promos: s.promos.map((p) => ({ name: p.name, rate: String(p.rate), active: p.active, start: p.start ?? '', end: p.end ?? '', after_minutes: p.after_minutes ? String(p.after_minutes) : '', up_to_minutes: p.up_to_minutes != null ? String(p.up_to_minutes) : '' })) as Promo[],
})

export function SwarvoApiPricingAdmin() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin', 'swarvo-api-pricing'], queryFn: () => http<Saved>('/admin/swarvo-api-pricing'), refetchOnWindowFocus: false })
  const [f, setF] = React.useState<{ steps: Step[]; promos: Promo[] } | null>(null)
  const [busy, setBusy] = React.useState(false)
  React.useEffect(() => { if (q.data && !f) setF(load(q.data)) }, [q.data, f])
  if (!f) return null
  const step = (i: number, patch: Partial<Step>) => setF({ ...f, steps: f.steps.map((s, j) => (j === i ? { ...s, ...patch } : s)) })
  const promo = (i: number, patch: Partial<Promo>) => setF({ ...f, promos: f.promos.map((p, j) => (j === i ? { ...p, ...patch } : p)) })
  const save = async () => {
    if (f.steps.some((s) => s.from_minutes === '' || s.rate === '')) return toast.error('Fill in the minutes and the price on every price step.')
    if (f.promos.some((p) => !p.name.trim() || p.rate === '')) return toast.error('Give every promotion a name and a price.')
    setBusy(true)
    try {
      const out = await http<Saved>('/admin/swarvo-api-pricing', { method: 'PUT', json: {
        steps: f.steps.map((s) => ({ from_minutes: Number(s.from_minutes), rate: Number(s.rate) })),
        promos: f.promos.map((p) => ({ name: p.name.trim(), rate: Number(p.rate), active: p.active, start: p.start || null, end: p.end || null, after_minutes: Number(p.after_minutes || 0), up_to_minutes: p.up_to_minutes ? Number(p.up_to_minutes) : null })),
      } })
      setF(load(out))
      qc.invalidateQueries({ queryKey: ['tts-pricing'] }); qc.invalidateQueries({ queryKey: ['tts-info'] })
      toast.success('Prices saved')
    } catch (e) { toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.') } finally { setBusy(false) }
  }
  return (
    <Card className="mt-6 p-5">
      <h3 className="text-[15px] font-semibold">Swarvo API prices</h3>
      <p className="mt-0.5 text-[13px] text-soft">Swarvo TTS 3, in rupees per minute of audio. Changes apply as soon as you save.</p>
      <div className="mt-5 text-xs font-semibold uppercase tracking-wider text-soft">Price steps</div>
      <div className="mt-2 space-y-2">{f.steps.map((s, i) => (
        <div key={i} className="flex flex-wrap items-center gap-2 text-sm">
          <span className="text-soft">From</span><Input className="w-28" type="number" min={0} value={s.from_minutes} onChange={(e) => step(i, { from_minutes: e.target.value })} aria-label="From minutes" />
          <span className="text-soft">minutes a month: ₹</span><Input className="w-24" type="number" min={0} step="0.1" value={s.rate} onChange={(e) => step(i, { rate: e.target.value })} aria-label="Price per minute" />
          <span className="text-soft">per minute</span>
          {f.steps.length > 1 && <Button size="sm" variant="ghost" onClick={() => setF({ ...f, steps: f.steps.filter((_, j) => j !== i) })}>Remove</Button>}
        </div>))}</div>
      <Button size="sm" className="mt-2" onClick={() => setF({ ...f, steps: [...f.steps, { from_minutes: '', rate: '' }] })}>Add a step</Button>
      <div className="mt-7 text-xs font-semibold uppercase tracking-wider text-soft">Promotions</div>
      <p className="mt-1 text-xs text-soft">A promotion replaces the price while it applies, if it is cheaper. Leave a field empty for no limit. Dates are inclusive, in Indian time.</p>
      <div className="mt-3 space-y-3">{f.promos.map((p, i) => (
        <div key={i} className="rounded-xl border p-4">
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Field label="Name (customers see it)"><Input value={p.name} onChange={(e) => promo(i, { name: e.target.value })} placeholder="January offer" maxLength={80} /></Field>
            <Field label="Price per minute (₹)"><Input type="number" min={0} step="0.1" value={p.rate} onChange={(e) => promo(i, { rate: e.target.value })} placeholder="1" /></Field>
            <div />
            <Field label="Starts"><DatePicker value={p.start} onChange={(v: string) => promo(i, { start: v })} placeholder="Right away" /></Field>
            <Field label="Ends (last day)"><DatePicker value={p.end} onChange={(v: string) => promo(i, { end: v })} placeholder="No end date" /></Field>
            <div />
            <Field label="Only after a customer has used (min)"><Input type="number" min={0} value={p.after_minutes} onChange={(e) => promo(i, { after_minutes: e.target.value })} placeholder="0" /></Field>
            <Field label="Only until a customer has used (min)" hint={p.start ? 'Counted from the start date.' : 'Counted each month.'}><Input type="number" min={1} value={p.up_to_minutes} onChange={(e) => promo(i, { up_to_minutes: e.target.value })} placeholder="No limit" /></Field>
          </div>
          <div className="mt-3 flex items-center justify-between">
            <label className="flex items-center gap-2.5 text-sm">On<Switch checked={p.active} onChange={(v) => promo(i, { active: v })} label="Promotion on" /></label>
            <Button size="sm" variant="ghost" onClick={() => setF({ ...f, promos: f.promos.filter((_, j) => j !== i) })}>Remove</Button>
          </div>
        </div>))}</div>
      <Button size="sm" className="mt-3" onClick={() => setF({ ...f, promos: [...f.promos, { name: '', rate: '1', active: true, start: '', end: '', after_minutes: '', up_to_minutes: '' }] })}>Add a promotion</Button>
      <div className="mt-6 flex justify-end"><Button variant="primary" onClick={save} disabled={busy}>{busy ? 'Saving…' : 'Save prices'}</Button></div>
    </Card>
  )
}
