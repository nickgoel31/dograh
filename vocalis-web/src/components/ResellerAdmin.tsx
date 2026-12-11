import * as React from 'react'
import { toast } from 'sonner'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Input, Switch } from '@/components/ui'
import { TableSkeleton } from '@/components/shared'
import { http } from '@/lib/api/http'

type Row = { id: string; name: string; slug: string; brand_name: string; status: 'pending' | 'active' | 'suspended'; address: string; custom_domain: string | null; domain_ok: boolean; powered_by: boolean; wholesale_rate: number; customers: number }
type Change = { status: string; wholesale_rate?: number; max_customers?: number; clear_max?: boolean; domain_ok?: boolean; powered_by?: boolean }
const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const TONE = { active: 'green', pending: 'orange', suspended: 'red' } as const
const LABEL = { active: 'Live', pending: 'Waiting', suspended: 'Switched off' } as const

function One({ r, onSaved }: { r: Row; onSaved: () => void }) {
  const [rate, setRate] = React.useState(r.wholesale_rate ? String(r.wholesale_rate) : '')
  const save = useMutation({ mutationFn: (b: Change) => http(`/admin/resellers/${r.id}`, { method: 'PUT', json: b }), onSuccess: () => { toast.success('Saved'); onSaved() }, onError: say })
  const wholesale = rate.trim() === '' ? undefined : Number(rate)
  return (
    <Card className="rounded-2xl p-4 shadow-none">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 font-semibold">{r.brand_name}<Badge tone={TONE[r.status]}>{LABEL[r.status]}</Badge></div>
          <div className="mt-0.5 text-xs text-soft">{r.name} · {r.address} · {r.customers} customer{r.customers === 1 ? '' : 's'}</div>
        </div>
        <label className="flex items-center gap-2 text-sm">Wholesale ₹/min<Input className="h-9 w-24" type="number" min={0} step="0.1" value={rate} onChange={(e) => setRate(e.target.value)} /></label>
        {r.status !== 'active' && <Button variant="primary" size="sm" disabled={save.isPending} onClick={() => save.mutate({ status: 'active', wholesale_rate: wholesale })}>Switch on</Button>}
        {r.status === 'active' && <Button size="sm" disabled={save.isPending} onClick={() => save.mutate({ status: 'active', wholesale_rate: wholesale })}>Save price</Button>}
        {r.status !== 'suspended' && <Button size="sm" disabled={save.isPending} onClick={() => save.mutate({ status: 'suspended' })}>Switch off</Button>}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-2 border-t pt-3 text-sm">
        {r.custom_domain && <label className="flex items-center gap-2">{r.custom_domain} points here<Switch checked={r.domain_ok} onChange={(v) => save.mutate({ status: r.status, domain_ok: v })} label="Own domain is on" /></label>}
        <label className="flex items-center gap-2">Show "Powered by" in the footer<Switch checked={r.powered_by} onChange={(v) => save.mutate({ status: r.status, powered_by: v })} label="Powered by footer" /></label>
      </div>
    </Card>
  )
}

/** The owner's list of resellers: switch one on once their business is checked, set what they pay per minute, turn on their own domain. */
export function ResellerAdmin() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin', 'resellers'], queryFn: () => http<Row[]>('/admin/resellers') })
  const rows = q.data ?? []
  const waiting = rows.filter((r) => r.status === 'pending').length
  return (
    <div className="mt-8">
      <h2 className="flex items-center gap-2 text-[15px] font-semibold">Resellers{waiting > 0 && <Badge tone="orange">{waiting} waiting</Badge>}</h2>
      <p className="mt-1 text-[13px] text-soft">A reseller can't take customers until you switch it on. Set the wholesale price it pays per minute first; its own price for customers must be at or above that.</p>
      <div className="mt-3 space-y-3">
        {q.isLoading ? <TableSkeleton rows={2} /> : rows.length === 0 ? <div className="rounded-2xl border border-dashed p-6 text-center text-sm text-soft">No resellers yet.</div> : rows.map((r) => <One key={r.id} r={r} onSaved={() => qc.invalidateQueries({ queryKey: ['admin', 'resellers'] })} />)}
      </div>
    </div>
  )
}
