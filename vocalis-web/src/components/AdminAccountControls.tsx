import * as React from 'react'
import { toast } from 'sonner'
import { useMutation } from '@tanstack/react-query'
import { Badge, Button, Field, Input, Switch } from '@/components/ui'
import { http } from '@/lib/api/http'
import { ProductPicker, SignIns, type Login } from '@/components/SubAccountAccess'

export interface SubRow { id: string; name: string; billing: string; suspended: boolean; show_pricing: boolean; show_wallet: boolean; use_parent_numbers: boolean; concurrency: number | null; cap_value: number | null; cap_minutes: number | null }
export interface AccountInfo {
  is_sub: boolean; parent: { id: string; name: string } | null; billing: string; suspended: boolean
  show_pricing: boolean; show_wallet: boolean; use_parent_numbers: boolean
  concurrency: number | null; concurrency_default: number
  voice_rate: number | null; ivr_rate: number | null; ivr_rate_30: number | null; standard_voice_rate: number; standard_ivr_rate: number; standard_ivr_rate_30: number
  subaccounts: SubRow[]
  products?: string[]; logins?: Login[]
}

const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const inr = (n: number) => '₹' + n.toLocaleString('en-IN', { maximumFractionDigits: 2 })
const num = (s: string) => (s.trim() === '' ? null : Number(s))
const sel = 'h-10 w-full rounded-xl border bg-surface px-3 text-sm'

/** What the platform owner can change about one account: its place in the tree, what a sub-account may see, calls at once and prices per minute. */
export function AccountControls({ id, a, onChanged, onOpen }: { id: string; a: AccountInfo; onChanged: () => void; onOpen: (id: string) => void }) {
  const done = (msg: string) => () => { toast.success(msg); onChanged() }
  const access = useMutation({ mutationFn: (b: Partial<Pick<AccountInfo, 'show_pricing' | 'show_wallet' | 'use_parent_numbers' | 'products'>>) => http(`/admin/workspaces/${id}/access`, { method: 'PUT', json: b }), onSuccess: done('Saved'), onError: say })
  const sub = useMutation({ mutationFn: (b: { billing?: string; paused?: boolean }) => http(`/admin/workspaces/${id}/sub-account`, { method: 'PATCH', json: b }), onSuccess: done('Saved'), onError: say })
  const conc = useMutation({ mutationFn: (limit: number | null) => http<{ sub_accounts_lowered: number }>(`/admin/workspaces/${id}/concurrency`, { method: 'PUT', json: { limit } }),
    onSuccess: (r) => { toast.success(r.sub_accounts_lowered ? `Saved. ${r.sub_accounts_lowered} sub-account${r.sub_accounts_lowered === 1 ? ' was' : 's were'} lowered to match.` : 'Saved'); onChanged() }, onError: say })
  const rate = useMutation({ mutationFn: (b: { voice_rate?: number | null; set_voice?: boolean; ivr_rate?: number | null; set_ivr?: boolean; ivr_rate_30?: number | null; set_ivr_30?: boolean }) => http(`/admin/workspaces/${id}/rates`, { method: 'PUT', json: b }), onSuccess: done('Price saved'), onError: say })
  const add = useMutation({ mutationFn: (b: { name: string; max_concurrent: number | null }) => http(`/admin/workspaces/${id}/sub-accounts`, { method: 'POST', json: b }), onSuccess: done('Sub-account added'), onError: say })

  const [limit, setLimit] = React.useState(a.concurrency?.toString() ?? '')
  const [voice, setVoice] = React.useState(a.voice_rate?.toString() ?? '')
  const [ivr, setIvr] = React.useState(a.ivr_rate?.toString() ?? '')
  const [ivr30, setIvr30] = React.useState(a.ivr_rate_30?.toString() ?? '')
  const [name, setName] = React.useState('')
  const [subLimit, setSubLimit] = React.useState('')
  React.useEffect(() => { setLimit(a.concurrency?.toString() ?? ''); setVoice(a.voice_rate?.toString() ?? ''); setIvr(a.ivr_rate?.toString() ?? ''); setIvr30(a.ivr_rate_30?.toString() ?? '') }, [id, a.concurrency, a.voice_rate, a.ivr_rate, a.ivr_rate_30])
  const sharedWallet = a.is_sub && a.billing === 'shared'

  return (
    <div className="space-y-4">
      {a.is_sub && a.parent && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border bg-muted/40 p-3 text-sm">
          <Badge>Sub-account</Badge>of <button className="font-medium underline" onClick={() => onOpen(a.parent!.id)}>{a.parent.name}</button>
          {a.suspended && <Badge tone="accent">Paused</Badge>}
        </div>
      )}

      {a.is_sub && (
        <div className="rounded-xl border p-3">
          <div className="text-[13px] font-medium">What this sub-account can see and use</div>
          <p className="mb-3 text-xs text-soft">Calls and agents are always visible. These switches decide the rest. Numbers lent by the main account can place outbound calls only: the main account alone decides who answers inbound calls.</p>
          <div className="divide-y">
            {([['show_pricing', 'Prices per call and per minute', 'Cost columns, cost reports and the pricing pages.'], ['show_wallet', 'Wallet and billing', 'Balance, top-ups, payments, invoices and spending limits.'], ['use_parent_numbers', 'Use the main account’s numbers', 'Outbound calls only. Inbound stays with the main account.']] as const).map(([k, t, hint]) => (
              <div key={k} className="flex items-center justify-between gap-3 py-2.5"><div><div className="text-sm font-medium">{t}</div><div className="text-xs text-soft">{hint}</div></div>
                <Switch checked={a[k]} onChange={(v) => access.mutate({ [k]: v })} label={t} /></div>))}
          </div>
          <div className="mt-3"><div className="mb-1.5 text-sm font-medium">Products it can use</div><ProductPicker value={a.products ?? ['voice', 'chat', 'ivr', 'api']} disabled={access.isPending} onChange={(v) => access.mutate({ products: v })} /></div>
          <div className="mt-3"><div className="mb-1.5 text-sm font-medium">Its own sign-ins (email and password)</div><SignIns base={`/admin/workspaces/${id}/logins`} list={a.logins ?? []} onChanged={onChanged} /></div>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <Field label="Who pays for its calls"><select className={sel} value={a.billing} disabled={sub.isPending} onChange={(e) => sub.mutate({ billing: e.target.value })}><option value="shared">The main account’s wallet</option><option value="own">Its own wallet</option></select></Field>
            <div className="flex items-end justify-between gap-3 rounded-xl border px-3 py-2"><div className="text-sm font-medium">Paused<div className="text-xs font-normal text-soft">Takes no new calls.</div></div><Switch checked={a.suspended} onChange={(v) => sub.mutate({ paused: v })} label="Pause this sub-account" /></div>
          </div>
        </div>
      )}

      <div className="rounded-xl border p-3">
        <div className="text-[13px] font-medium">Calls at the same time</div>
        <p className="mb-3 text-xs text-soft">{a.is_sub ? 'Cannot be more than the main account has.' : 'The most calls this account can have running at once. Its sub-accounts are held to the same ceiling.'} Empty means the platform default ({a.concurrency_default}).</p>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Limit" className="w-36"><Input type="number" min={1} max={1000} inputMode="numeric" placeholder={`${a.concurrency_default} (default)`} value={limit} onChange={(e) => setLimit(e.target.value)} /></Field>
          <Button variant="primary" disabled={conc.isPending || (limit !== '' && !(Number(limit) >= 1))} onClick={() => conc.mutate(num(limit))}>Save</Button>
        </div>
      </div>

      <div className="rounded-xl border p-3">
        <div className="text-[13px] font-medium">Price per minute</div>
        {sharedWallet ? <p className="mt-1 text-xs text-soft">This sub-account pays from its main account’s wallet, so it is charged the main account’s price. Set the price on the main account.</p> : (<>
          <p className="mb-3 text-xs text-soft">A price set here replaces the usual wallet-size slabs for this account{!a.is_sub ? ' and for its sub-accounts on the shared wallet' : ''}. Leave empty to use the standard price.</p>
          <div className="grid gap-3 sm:grid-cols-3">
            <div><Field label={`AI voice calls (standard ${inr(a.standard_voice_rate)} / min)`}><Input type="number" min={0} step="0.01" inputMode="decimal" placeholder="Standard slabs" value={voice} onChange={(e) => setVoice(e.target.value)} /></Field>
              <Button className="mt-2" disabled={rate.isPending || (voice !== '' && !(Number(voice) >= 0))} onClick={() => rate.mutate({ voice_rate: num(voice), set_voice: true })}>{voice === '' ? 'Use standard price' : 'Save voice price'}</Button></div>
            <div><Field label={`IVR, billed every 30 sec (standard ${inr(a.standard_ivr_rate_30)} / min)`}><Input type="number" min={0} step="0.01" inputMode="decimal" placeholder="Standard price" value={ivr30} onChange={(e) => setIvr30(e.target.value)} /></Field>
              <Button className="mt-2" disabled={rate.isPending || (ivr30 !== '' && !(Number(ivr30) >= 0))} onClick={() => rate.mutate({ ivr_rate_30: num(ivr30), set_ivr_30: true })}>{ivr30 === '' ? 'Use standard price' : 'Save 30-sec price'}</Button></div>
            <div><Field label={`IVR, billed every 60 sec (standard ${inr(a.standard_ivr_rate)} / min)`}><Input type="number" min={0} step="0.01" inputMode="decimal" placeholder="Standard price" value={ivr} onChange={(e) => setIvr(e.target.value)} /></Field>
              <Button className="mt-2" disabled={rate.isPending || (ivr !== '' && !(Number(ivr) >= 0))} onClick={() => rate.mutate({ ivr_rate: num(ivr), set_ivr: true })}>{ivr === '' ? 'Use standard price' : 'Save 60-sec price'}</Button></div>
          </div>
          <p className="mt-2 text-xs text-soft">New prices apply to calls from now on. Calls already billed keep the price they were charged at.</p>
        </>)}
      </div>

      {!a.is_sub && (
        <div className="rounded-xl border p-3">
          <div className="text-[13px] font-medium">Sub-accounts ({a.subaccounts.length})</div>
          {a.subaccounts.length > 0 && (
            <div className="mt-2 divide-y rounded-xl border">
              {a.subaccounts.map((s) => (
                <button key={s.id} onClick={() => onOpen(s.id)} className="flex w-full flex-wrap items-center justify-between gap-2 px-3 py-2 text-left text-sm hover:bg-muted">
                  <span className="font-medium">{s.name}</span>
                  <span className="flex flex-wrap gap-1.5">
                    <Badge>{s.billing === 'shared' ? 'Main wallet' : 'Own wallet'}</Badge>
                    {s.concurrency != null && <Badge>{s.concurrency} at once</Badge>}
                    {s.show_pricing && <Badge>Sees prices</Badge>}{s.show_wallet && <Badge>Sees wallet</Badge>}{!s.use_parent_numbers && <Badge>Own numbers only</Badge>}
                    {s.suspended && <Badge tone="accent">Paused</Badge>}
                  </span>
                </button>))}
            </div>)}
          <div className="mt-3 grid gap-2 sm:grid-cols-[1fr_140px_auto]">
            <Field label="Add a sub-account"><Input placeholder="e.g. Delhi branch" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} /></Field>
            <Field label="Calls at once"><Input type="number" min={1} inputMode="numeric" placeholder="Same as main" value={subLimit} onChange={(e) => setSubLimit(e.target.value)} /></Field>
            <div className="flex items-end"><Button variant="primary" className="w-full sm:w-auto" disabled={!name.trim() || add.isPending} onClick={() => add.mutate({ name: name.trim(), max_concurrent: num(subLimit) }, { onSuccess: () => { setName(''); setSubLimit('') } })}>Add</Button></div>
          </div>
        </div>
      )}
    </div>
  )
}

const ROLES = ['owner', 'admin', 'developer', 'viewer']

/** The people in an account, with a role each the owner can change. */
export function TeamRoles({ id, members, onChanged }: { id: string; members: { email: string; role: string }[]; onChanged: () => void }) {
  const set = useMutation({ mutationFn: (b: { email: string; role: string }) => http(`/admin/workspaces/${id}/members`, { method: 'PUT', json: b }), onSuccess: () => { toast.success('Role saved'); onChanged() }, onError: say })
  return (
    <div className="divide-y rounded-xl border">
      {members.map((m) => (
        <div key={m.email} className="flex items-center justify-between gap-3 px-3 py-2 text-sm">
          <span className="min-w-0 truncate">{m.email}</span>
          <select className="h-9 rounded-lg border bg-surface px-2 text-sm" value={m.role} disabled={set.isPending} aria-label={`Role for ${m.email}`} onChange={(e) => set.mutate({ email: m.email, role: e.target.value })}>
            {ROLES.map((r) => <option key={r} value={r}>{r[0].toUpperCase() + r.slice(1)}</option>)}
          </select>
        </div>))}
    </div>
  )
}
