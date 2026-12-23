import * as React from 'react'
import { toast } from 'sonner'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Input, Switch } from '@/components/ui'
import { TableSkeleton } from '@/components/shared'
import { http } from '@/lib/api/http'
import type { Slab } from '@/lib/api/reseller'
import { SlabEditor, toRows, toSlabs, type Row as Steps } from '@/pages/Reseller'

type Row = { id: string; name: string; slug: string; brand_name: string; status: 'pending' | 'active' | 'suspended'; address: string; custom_domain: string | null; domain_ok: boolean; powered_by: boolean; wholesale_rate: number; customers: number; logo_url: string | null; primary_color: string | null; accent_color: string | null; support_email: string | null; support_phone: string | null; tagline: string | null; default_rate: number | null; wholesale_slabs: Slab[]; wholesale_ivr_slabs: Slab[]; wholesale_pulse: number | null; wholesale_ivr_pulse: number | null }
type Change = { status: string; wholesale_rate?: number; max_customers?: number; clear_max?: boolean; domain_ok?: boolean; powered_by?: boolean }
const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const TONE = { active: 'green', pending: 'orange', suspended: 'red' } as const
const LABEL = { active: 'Live', pending: 'Waiting', suspended: 'Switched off' } as const

const FIELDS: [key: string, label: string, placeholder: string][] = [
  ['brand_name', 'Company name', 'Acme Voice'],
  ['custom_domain', 'Their domain', 'ai.acme.com'],
  ['default_rate', 'Their price ₹/min (customers pay)', '6'],
  ['support_email', 'Support email', 'help@acme.com'],
  ['support_phone', 'Support number', '+91 98765 43210'],
  ['logo_url', 'Logo link (https)', 'https://acme.com/logo.png'],
  ['primary_color', 'Main colour', '#1a73e8'],
  ['accent_color', 'Second colour', '#0b57d0'],
  ['tagline', 'Tagline', 'Voice agents for your business'],
]
const NUMBERS = ['default_rate']

/** Add a reseller for an account that already exists, or edit one. */
function Form({ r, onDone }: { r?: Row; onDone: () => void }) {
  const [v, setV] = React.useState<Record<string, string>>(() => Object.fromEntries([['email', ''], ...FIELDS.map(([k]) => [k, String((r as unknown as Record<string, unknown> | undefined)?.[k] ?? '')])]))
  const [live, setLive] = React.useState(false)
  const firstRows = () => toRows(r?.wholesale_slabs, r?.wholesale_rate ? String(r.wholesale_rate) : '')
  const [voice, setVoice] = React.useState<Steps[]>(firstRows)
  const [ivr, setIvr] = React.useState<Steps[]>(() => toRows(r?.wholesale_ivr_slabs, ''))
  const [voicePulse, setVoicePulse] = React.useState(r?.wholesale_pulse ?? 60)
  const [ivrPulse, setIvrPulse] = React.useState(r?.wholesale_ivr_pulse ?? 60)
  /** The wholesale part of what is sent; when editing, only the price table that was changed. */
  const wholesale = () => {
    const out: Record<string, unknown> = {}
    const v1 = toSlabs(voice)
    if (!r || JSON.stringify(voice) !== JSON.stringify(firstRows())) Object.assign(out, v1.length ? { wholesale_rate: v1[0].rate, wholesale_slabs: v1.length > 1 || v1[0].rate_30 != null ? v1 : [] } : {})
    if (!r || JSON.stringify(ivr) !== JSON.stringify(toRows(r.wholesale_ivr_slabs, ''))) out.wholesale_ivr_slabs = toSlabs(ivr)
    if (!r || voicePulse !== (r.wholesale_pulse ?? 60)) out.wholesale_pulse = voicePulse
    if (!r || ivrPulse !== (r.wholesale_ivr_pulse ?? 60)) out.wholesale_ivr_pulse = ivrPulse
    return out
  }
  const save = useMutation({
    mutationFn: () => {
      // Editing sends only what was changed, so untouched price steps and colours stay as they are.
      const keys = FIELDS.map(([k]) => k).filter((k) => !r || v[k] !== String((r as unknown as Record<string, unknown>)[k] ?? ''))
      const body: Record<string, unknown> = Object.fromEntries(keys.map((k) => [k, NUMBERS.includes(k) ? Number(v[k]) : v[k].trim()]))
      Object.assign(body, wholesale())
      if (r) return http(`/admin/resellers/${r.id}/details`, { method: 'PUT', json: body })
      const slug = v.brand_name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 30)
      return http('/admin/resellers', { method: 'POST', json: { ...body, email: v.email.trim(), slug, domain_ok: live } })
    },
    onSuccess: () => { toast.success(r ? 'Saved' : 'Reseller added. They now see "Your company" in their account.'); onDone() },
    onError: say,
  })
  const ready = r || (['email', 'brand_name', 'custom_domain', 'default_rate'].every((k) => v[k].trim()) && !!voice[0].rate.trim())
  const field = (k: string, label: string, placeholder: string) => (
    <label key={k} className="text-sm">{label}<Input className="mt-1 h-9" type={NUMBERS.includes(k) ? 'number' : 'text'} placeholder={placeholder} value={v[k]} onChange={(e) => setV({ ...v, [k]: e.target.value })} /></label>
  )
  return (
    <div className="mt-3 border-t pt-3">
      <div className="grid gap-3 sm:grid-cols-2">
        {!r && field('email', "Account's sign-in email", 'owner@acme.com')}
        {FIELDS.map((f) => field(...f))}
      </div>
      <div className="mt-4 grid gap-3 xl:grid-cols-2">
        <SlabEditor title="Wholesale: AI voice (they pay you)" hint="The first row is their price per minute. Add steps to make it cheaper when their wallet holds more." floor={0} rows={voice} setRows={setVoice} pulse={voicePulse} setPulse={setVoicePulse} />
        <SlabEditor title="Wholesale: IVR (they pay you)" hint="Leave the price empty to charge your standard IVR price." floor={0} rows={ivr} setRows={setIvr} pulse={ivrPulse} setPulse={setIvrPulse} />
      </div>
      {!r && <label className="mt-3 flex items-center gap-2 text-sm">Their domain already points here<Switch checked={live} onChange={setLive} label="Domain already points here" /></label>}
      <Button className="mt-3" variant="primary" size="sm" disabled={!ready || save.isPending} onClick={() => save.mutate()}>{r ? 'Save details' : 'Add reseller'}</Button>
    </div>
  )
}

function One({ r, onSaved }: { r: Row; onSaved: () => void }) {
  const [rate, setRate] = React.useState(r.wholesale_rate ? String(r.wholesale_rate) : '')
  const stepped = r.wholesale_slabs.length > 0
  const save = useMutation({ mutationFn: (b: Change) => http(`/admin/resellers/${r.id}`, { method: 'PUT', json: b }), onSuccess: () => { toast.success('Saved'); onSaved() }, onError: say })
  const wholesale = stepped || rate.trim() === '' ? undefined : Number(rate)
  const [editing, setEditing] = React.useState(false)
  return (
    <Card className="rounded-2xl p-4 shadow-none">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 font-semibold">{r.brand_name}<Badge tone={TONE[r.status]}>{LABEL[r.status]}</Badge></div>
          <div className="mt-0.5 text-xs text-soft">{r.name} · {r.address} · {r.customers} customer{r.customers === 1 ? '' : 's'}</div>
        </div>
        {stepped ? <span className="text-sm">Wholesale ₹{r.wholesale_rate}/min now (price steps)</span> : <label className="flex items-center gap-2 text-sm">Wholesale ₹/min<Input className="h-9 w-24" type="number" min={0} step="0.1" value={rate} onChange={(e) => setRate(e.target.value)} /></label>}
        {r.status !== 'active' && <Button variant="primary" size="sm" disabled={save.isPending} onClick={() => save.mutate({ status: 'active', wholesale_rate: wholesale })}>Switch on</Button>}
        {r.status === 'active' && !stepped && <Button size="sm" disabled={save.isPending} onClick={() => save.mutate({ status: 'active', wholesale_rate: wholesale })}>Save price</Button>}
        <Button size="sm" onClick={() => setEditing(!editing)}>{editing ? 'Close' : 'Edit details'}</Button>
        {r.status !== 'suspended' && <Button size="sm" disabled={save.isPending} onClick={() => save.mutate({ status: 'suspended' })}>Switch off</Button>}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-2 border-t pt-3 text-sm">
        {r.custom_domain && <label className="flex items-center gap-2">{r.custom_domain} points here<Switch checked={r.domain_ok} onChange={(v) => save.mutate({ status: r.status, domain_ok: v })} label="Own domain is on" /></label>}
        <label className="flex items-center gap-2">Show "Powered by" in the footer<Switch checked={r.powered_by} onChange={(v) => save.mutate({ status: r.status, powered_by: v })} label="Powered by footer" /></label>
      </div>
      {editing && <Form r={r} onDone={() => { setEditing(false); onSaved() }} />}
    </Card>
  )
}

/** The owner's list of resellers: switch one on once their business is checked, set what they pay per minute, turn on their own domain. */
export function ResellerAdmin() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin', 'resellers'], queryFn: () => http<Row[]>('/admin/resellers') })
  const rows = q.data ?? []
  const waiting = rows.filter((r) => r.status === 'pending').length
  const [adding, setAdding] = React.useState(false)
  const refresh = () => qc.invalidateQueries({ queryKey: ['admin', 'resellers'] })
  return (
    <div className="mt-8">
      <h2 className="flex items-center gap-2 text-[15px] font-semibold">Resellers{waiting > 0 && <Badge tone="orange">{waiting} waiting</Badge>}</h2>
      <p className="mt-1 text-[13px] text-soft">A reseller can't take customers until you switch it on. Set the wholesale price it pays per minute first; its own price for customers must be at or above that.</p>
      <Button className="mt-3" size="sm" onClick={() => setAdding(!adding)}>{adding ? 'Close' : 'Add reseller'}</Button>
      {adding && <Card className="mt-3 rounded-2xl p-4 shadow-none"><Form onDone={() => { setAdding(false); refresh() }} /></Card>}
      <div className="mt-3 space-y-3">
        {q.isLoading ? <TableSkeleton rows={2} /> : rows.length === 0 ? <div className="rounded-2xl border border-dashed p-6 text-center text-sm text-soft">No resellers yet.</div> : rows.map((r) => <One key={r.id} r={r} onSaved={() => qc.invalidateQueries({ queryKey: ['admin', 'resellers'] })} />)}
      </div>
    </div>
  )
}
