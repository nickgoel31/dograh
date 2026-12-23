import * as React from 'react'
import { toast } from 'sonner'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Dialog, Field, Input } from '@/components/ui'
import { EmptyState, PageHeader, StatCard, TableSkeleton } from '@/components/shared'
import { useMe } from '@/lib/useMe'
import { ApiError } from '@/lib/api/http'
import { resellerApi, type PayAccount, type PayProvider, type Reseller, type ResellerCustomer, type ResellerForm, type Slab } from '@/lib/api/reseller'
import { cn, money } from '@/lib/utils'
import { ArrowUpRight, BarChart3, Copy, CreditCard, Globe, Mail, Phone, Settings2, Users } from '@/components/icons'
import { CompanyOverviewTab, type CompanyTab } from '@/components/company/Overview'
import { BRAND } from '@/config/brand'
import { CompanyOnboarding, SitePreview } from '@/components/CompanyOnboarding'
import { ReceivePanel } from '@/components/ManualPay'

const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const slugOf = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 30)
const num = (s: string) => (s.trim() === '' ? null : Number(s))
const CNAME = 'app.swarvoai.com'

const EMPTY: ResellerForm = { slug: '', brand_name: '', logo_url: '', primary_color: '#2563eb', accent_color: '#f59e0b', support_email: '', support_phone: '', tagline: '', default_rate: null, custom_domain: '' }

export type Row = { from: string; rate: string; half: string }
export const toRows = (slabs: Slab[] | undefined, firstRate: string): Row[] => (slabs && slabs.length ? slabs.map((x) => ({ from: String(x.from), rate: String(x.rate), half: x.rate_30 == null ? '' : String(x.rate_30) })) : [{ from: '0', rate: firstRate, half: '' }])
export const toSlabs = (rows: Row[]): Slab[] => rows.filter((x) => x.rate.trim() !== '').map((x, i) => ({ from: i === 0 ? 0 : Number(x.from || 0), rate: Number(x.rate), ...(x.half.trim() === '' ? {} : { rate_30: Number(x.half) }) }))

const stepsText = (steps?: Slab[]) => (steps && steps.length > 1 ? ` Your price by wallet balance: ${steps.map((x) => `from ₹${x.from}: ₹${x.rate}/min${x.rate_30 == null ? '' : ` or ₹${x.rate_30}/30s`}`).join(', ')}. The cheapest step you reach is kept.` : '')

/** Price steps: the more money a customer holds in their wallet, the cheaper each minute. */
export function SlabEditor({ title, hint, floor, rows, setRows, pulse, setPulse }: { title: string; hint: string; floor: number; rows: Row[]; setRows: (r: Row[]) => void; pulse: number; setPulse: (p: number) => void }) {
  const upd = (i: number, k: keyof Row, v: string) => setRows(rows.map((x, j) => (j === i ? { ...x, [k]: v } : x)))
  return (
    <div className="space-y-3 rounded-xl border p-4">
      <div><div className="font-medium">{title}</div><p className="mt-0.5 text-xs text-soft">{hint}</p></div>
      <label className="flex items-center gap-2 text-sm">Bill
        <select className="h-9 rounded-lg border bg-transparent px-2 text-sm" value={pulse} onChange={(e) => setPulse(Number(e.target.value))}><option value={60}>every 60 seconds</option><option value={30}>every 30 seconds</option></select>
      </label>
      <div className="grid grid-cols-[1fr_1fr_1fr_auto] items-end gap-2 text-xs font-medium text-soft"><span>From a wallet balance of (₹)</span><span>Per minute, 60s billing (₹)</span><span>Per 30 sec, 30s billing (₹)</span><span className="w-9" /></div>
      {rows.map((x, i) => (
        <div key={i} className="grid grid-cols-[1fr_1fr_1fr_auto] items-center gap-2">
          <Input type="number" min={0} value={i === 0 ? '0' : x.from} disabled={i === 0} onChange={(e) => upd(i, 'from', e.target.value)} placeholder="5000" />
          <Input type="number" min={0} step="0.1" value={x.rate} onChange={(e) => upd(i, 'rate', e.target.value)} placeholder={String(Math.max(floor, 1))} />
          <Input type="number" min={0} step="0.05" value={x.half} onChange={(e) => upd(i, 'half', e.target.value)} placeholder={x.rate ? `${Number(x.rate) / 2}` : 'half'} />
          <Button variant="ghost" size="sm" className="w-9" disabled={rows.length < 2 || i === 0} onClick={() => setRows(rows.filter((_, j) => j !== i))} aria-label="Remove this step">✕</Button>
        </div>
      ))}
      <div className="flex items-center justify-between">
        <Button variant="secondary" size="sm" disabled={rows.length >= 8} onClick={() => setRows([...rows, { from: '', rate: '', half: '' }])}>Add a step</Button>
        {floor > 0 && <span className="text-xs text-soft">Lowest price allowed: ₹{floor} per minute</span>}
      </div>
    </div>
  )
}

function Setup({ r, onDone }: { r: Reseller | null; onDone: () => void }) {
  const [f, setF] = React.useState<ResellerForm>(r ? { slug: r.slug, brand_name: r.brand_name, logo_url: r.logo_url ?? '', primary_color: r.primary_color ?? '', accent_color: r.accent_color ?? '', support_email: r.support_email ?? '', support_phone: r.support_phone ?? '', tagline: r.tagline ?? '', default_rate: r.default_rate, custom_domain: r.custom_domain ?? '' } : EMPTY)
  const [rate, setRate] = React.useState(r?.default_rate != null ? String(r.default_rate) : '')
  const [voiceRows, setVoiceRows] = React.useState<Row[]>(() => toRows(r?.voice_slabs, r?.default_rate != null ? String(r.default_rate) : ''))
  const [ivrRows, setIvrRows] = React.useState<Row[]>(() => toRows(r?.ivr_slabs, ''))
  const [voicePulse, setVoicePulse] = React.useState(r?.voice_pulse ?? 60)
  const [ivrPulse, setIvrPulse] = React.useState(r?.ivr_pulse ?? 60)
  const [busy, setBusy] = React.useState(false)
  const set = <K extends keyof ResellerForm>(k: K, v: ResellerForm[K]) => setF((x) => ({ ...x, [k]: v }))
  const address = f.custom_domain?.trim() || 'ai.yourcompany.com' 
  const floor = r?.wholesale_rate ?? 0
  const save = async () => {
    if (!f.brand_name.trim()) return toast.error('Give your company a name.')
    if (!f.custom_domain?.trim()) return toast.error('Enter the domain your customers will use, like ai.yourcompany.com.')
    if (!r && f.slug.length < 3) return toast.error('Give your company a name of at least 3 letters or numbers.')
    const body = { ...f, default_rate: r ? (toSlabs(voiceRows)[0]?.rate ?? num(rate)) : num(rate), ...(r ? { voice_slabs: toSlabs(voiceRows), ivr_slabs: toSlabs(ivrRows), voice_pulse: voicePulse, ...(ivrPulse !== (r.ivr_pulse ?? 60) || toSlabs(ivrRows).length ? { ivr_pulse: ivrPulse } : {}) } : {}), logo_url: f.logo_url?.trim() || null, support_email: f.support_email?.trim() || null, support_phone: f.support_phone?.trim() || null, tagline: f.tagline?.trim() || null, custom_domain: f.custom_domain?.trim() || null }
    setBusy(true)
    try {
      if (r) { const { slug: _s, ...rest } = body; await resellerApi.change(rest); toast.success('Saved') } else { await resellerApi.apply(body); toast.success('Your company is created. We will switch it on after a quick check.') }
      onDone()
    } catch (e) { say(e) } finally { setBusy(false) }
  }
  return (
    <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_380px]">
      <div className="space-y-5">
        <Card className="space-y-4 p-5">
          <h3 className="font-semibold">1 · Your company</h3>
          <Field label="Company name"><Input value={f.brand_name} onChange={(e) => { set('brand_name', e.target.value); if (!r) set('slug', slugOf(e.target.value)) }} placeholder="Acme Voice" maxLength={60} /></Field>
          <Field label="Tagline" hint="One line on your sign-up page."><Input value={f.tagline ?? ''} onChange={(e) => set('tagline', e.target.value)} placeholder="Calls that sound like you" maxLength={140} /></Field>
          <Field label="Logo link" hint="A link that starts with https:// to your logo image (PNG, SVG or WebP)."><Input value={f.logo_url ?? ''} onChange={(e) => set('logo_url', e.target.value)} placeholder="https://yourcompany.com/logo.png" /></Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Main colour"><div className="flex items-center gap-2"><input type="color" value={f.primary_color || '#2563eb'} onChange={(e) => set('primary_color', e.target.value)} className="h-10 w-12 cursor-pointer rounded-lg border bg-transparent" /><Input value={f.primary_color ?? ''} onChange={(e) => set('primary_color', e.target.value)} placeholder="#2563eb" maxLength={7} /></div></Field>
            <Field label="Accent colour"><div className="flex items-center gap-2"><input type="color" value={f.accent_color || '#f59e0b'} onChange={(e) => set('accent_color', e.target.value)} className="h-10 w-12 cursor-pointer rounded-lg border bg-transparent" /><Input value={f.accent_color ?? ''} onChange={(e) => set('accent_color', e.target.value)} placeholder="#f59e0b" maxLength={7} /></div></Field>
          </div>
        </Card>
        <Card className="space-y-4 p-5">
          <h3 className="font-semibold">2 · Web address</h3>
          <Field label="Your domain" hint={r?.custom_domain ? (r.domain_ok ? 'Switched on.' : 'Waiting for us to check it points here.') : undefined}>
            <Input value={f.custom_domain ?? ''} onChange={(e) => set('custom_domain', e.target.value)} placeholder="ai.yourcompany.com" />
          </Field>
          {!!f.custom_domain && <p className="rounded-xl bg-muted p-3 text-xs text-soft">At your domain provider, add a <b>CNAME</b> record: name <b>{f.custom_domain.split('.')[0]}</b>, pointing to <b>{r?.cname_target ?? CNAME}</b>. We switch your site on once it points here.</p>}
        </Card>
        <Card className="space-y-4 p-5">
          <h3 className="font-semibold">3 · Support details</h3>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Support email"><Input type="email" value={f.support_email ?? ''} onChange={(e) => set('support_email', e.target.value)} placeholder="help@yourcompany.com" /></Field>
            <Field label="Support phone"><Input value={f.support_phone ?? ''} onChange={(e) => set('support_phone', e.target.value)} placeholder="+91 98765 43210" /></Field>
          </div>
        </Card>
        <Card className="space-y-4 p-5">
          <h3 className="font-semibold">4 · Your prices</h3>
          {r ? (
            <>
              <p className="text-sm text-soft">Set what your customers pay per minute. Add steps to make minutes cheaper for customers who keep more in their wallet. You keep the difference between your price and what you pay {BRAND}.</p>
              <SlabEditor title="AI voice agents" hint={floor ? `You pay ${BRAND} ₹${floor} per minute.${stepsText(r.wholesale_slabs)}` : `${BRAND} sets your wholesale price when it switches you on.`} floor={floor} rows={voiceRows} setRows={setVoiceRows} pulse={voicePulse} setPulse={setVoicePulse} />
              <SlabEditor title="IVR menus" hint={`You pay ${BRAND} ₹${r.ivr_wholesale_rate} per IVR minute.${stepsText(r.wholesale_ivr_slabs)} Leave the price empty to charge customers that standard price (you earn nothing on IVR).`} floor={r.ivr_wholesale_rate} rows={ivrRows} setRows={setIvrRows} pulse={ivrPulse} setPulse={setIvrPulse} />
            </>
          ) : (
            <>
              <Field label="Price per minute for your customers (₹)" hint={`${BRAND} sets your wholesale price per minute when it switches you on. You keep the difference. After that you can add price steps for AI voice and IVR.`}>
                <Input type="number" min={0} step="0.1" value={rate} onChange={(e) => setRate(e.target.value)} placeholder="6" />
              </Field>
            </>
          )}
        </Card>
        <div className="flex justify-end"><Button variant="primary" size="lg" onClick={save} disabled={busy}>{busy ? 'Saving…' : r ? 'Save changes' : 'Create my company'}</Button></div>
      </div>
      <div className="space-y-3 lg:sticky lg:top-4 lg:self-start"><div className="text-xs font-semibold uppercase tracking-wider text-soft">Live preview</div><SitePreview f={f} domain={address} /></div>
    </div>
  )
}

/** A customer forgot their password: give them a temporary one. It is shown here once and kept nowhere. */
function PasswordReset({ id }: { id: string }) {
  const [given, setGiven] = React.useState<{ email: string; password: string; expires_at: string } | null>(null)
  const [busy, setBusy] = React.useState(false)
  const reset = async () => {
    if (!window.confirm('Reset this customer\'s password? Their current password stops working straight away.')) return
    setBusy(true)
    try { setGiven(await resellerApi.resetPassword(id)) } catch (e) { say(e) } finally { setBusy(false) }
  }
  return (
    <div className="rounded-xl border p-3">
      <div className="text-sm font-medium">Forgot password</div>
      {given ? (
        <>
          <p className="mt-1 text-[13px] text-soft">Send this to {given.email} now. You will not see it again.</p>
          <div className="mt-2 flex items-center gap-2"><code className="num flex-1 select-all rounded-lg bg-muted px-3 py-2 text-base font-semibold">{given.password}</code>
            <Button size="sm" variant="secondary" onClick={() => void navigator.clipboard.writeText(given.password).then(() => toast.success('Copied'))}><Copy size={14} />Copy</Button></div>
          <p className="mt-2 text-xs text-soft">Works until {new Date(given.expires_at).toLocaleString()}. They must choose their own password when they sign in.</p>
        </>
      ) : (
        <div className="mt-1 flex flex-wrap items-center justify-between gap-2"><p className="text-[13px] text-soft">Gives them a temporary password that lasts one day.</p>
          <Button size="sm" variant="secondary" onClick={reset} disabled={busy}>{busy ? 'Resetting…' : 'Reset password'}</Button></div>
      )}
    </div>
  )
}

/** Add or remove money or free minutes in one customer's wallet. */
function WalletAdjust({ id, name, onClose }: { id: string; name: string; onClose: () => void }) {
  const qc = useQueryClient()
  const [what, setWhat] = React.useState<'money' | 'minutes'>('money')
  const [sign, setSign] = React.useState<1 | -1>(1)
  const [amount, setAmount] = React.useState('')
  const [note, setNote] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const go = async () => {
    const n = Number(amount)
    if (!(n > 0)) return toast.error('Enter an amount above zero.')
    if (note.trim().length < 3) return toast.error('Add a short note, like "welcome gift".')
    setBusy(true)
    try {
      const r = await resellerApi.adjustWallet(id, { [what]: sign * n, note: note.trim() })
      toast.success(`Done. Wallet now ${money(r.balance)} and ${Math.round(r.minutes)} free minutes.`)
      qc.invalidateQueries({ queryKey: ['reseller-customers'] }); onClose()
    } catch (e) { say(e) } finally { setBusy(false) }
  }
  const pick = (on: boolean) => `rounded-lg border px-3 py-1.5 text-sm ${on ? 'border-accent bg-accent/10 font-medium' : 'text-soft'}`
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={`${name}'s wallet`} description="Give or take back money or free minutes. The customer's balance changes straight away.">
      <div className="space-y-4">
        <div className="flex gap-2"><button className={pick(what === 'money')} onClick={() => setWhat('money')}>Money (₹)</button><button className={pick(what === 'minutes')} onClick={() => setWhat('minutes')}>Free minutes</button></div>
        <div className="flex gap-2"><button className={pick(sign === 1)} onClick={() => setSign(1)}>Add</button><button className={pick(sign === -1)} onClick={() => setSign(-1)}>Remove</button></div>
        <Field label={what === 'money' ? 'Amount (₹)' : 'Minutes'}><Input type="number" min={0} step="any" value={amount} onChange={(e) => setAmount(e.target.value)} autoFocus /></Field>
        <Field label="Note (the customer sees it in their wallet history)"><Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Welcome gift" /></Field>
        <div className="flex justify-end gap-2"><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" onClick={go} disabled={busy}>{busy ? 'Saving…' : sign === 1 ? 'Add' : 'Remove'}</Button></div>
      </div>
    </Dialog>
  )
}

function ManageCustomer({ c, onClose, onWallet }: { c: ResellerCustomer; onClose: () => void; onWallet: () => void }) {
  const qc = useQueryClient()
  const [products, setProducts] = React.useState<string[]>(c.products ?? ['voice', 'ivr'])
  const [paused, setPaused] = React.useState(!!c.paused)
  const [name, setName] = React.useState(c.name)
  const [email, setEmail] = React.useState(c.contact_email ?? '')
  const [phone, setPhone] = React.useState(c.contact_phone ?? '')
  const [busy, setBusy] = React.useState(false)
  const toggle = (id: string) => setProducts((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]))
  const go = async () => {
    if (!products.length) return toast.error('Give the customer at least one product.')
    setBusy(true)
    try { await resellerApi.manage(c.id, { products, paused, name: name.trim(), contact_email: email.trim(), contact_phone: phone.trim() }); toast.success('Saved'); qc.invalidateQueries({ queryKey: ['reseller-customers'] }); onClose() } catch (e) { say(e) } finally { setBusy(false) }
  }
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={`Manage ${c.name}`} description="What this customer can use, how to reach them, and whether their calls are on.">
      <div className="space-y-4">
        {c.email && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border p-3">
            <div className="min-w-0"><div className="text-xs text-soft">They sign in with</div><div className="truncate text-sm font-medium">{c.email}</div></div>
            <Button size="sm" variant="secondary" onClick={() => void navigator.clipboard.writeText(c.email!).then(() => toast.success('Copied'))}><Copy size={14} />Copy</Button>
          </div>
        )}
        <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
        <div>
          <div className="mb-1.5 text-sm font-medium">Products they can use</div>
          <div className="grid gap-2 sm:grid-cols-2">{[['voice', 'Voice Agents'], ['ivr', 'IVR']].map(([id, label]) => (
            <label key={id} className="flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-sm"><input type="checkbox" checked={products.includes(id)} onChange={() => toggle(id)} />{label}</label>))}</div>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Their support email"><Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} /></Field>
          <Field label="Their support number"><Input value={phone} onChange={(e) => setPhone(e.target.value)} /></Field>
        </div>
        <label className="flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-sm"><input type="checkbox" checked={paused} onChange={(e) => setPaused(e.target.checked)} />Pause this customer (no calls go out or come in)</label>
        {!c.sub && <PasswordReset id={c.id} />}
        <div className="flex items-center justify-between gap-2">
          <Button variant="secondary" onClick={() => { onClose(); onWallet() }}>Adjust wallet and minutes</Button>
          <div className="flex gap-2"><Button variant="ghost" onClick={onClose}>Cancel</Button><Button variant="primary" onClick={go} disabled={busy}>{busy ? 'Saving…' : 'Save'}</Button></div>
        </div>
      </div>
    </Dialog>
  )
}

function Customers() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['reseller-customers'], queryFn: resellerApi.customers })
  const [rates, setRates] = React.useState<Record<string, string>>({})
  const [adjust, setAdjust] = React.useState<{ id: string; name: string } | null>(null)
  const [manage, setManage] = React.useState<ResellerCustomer | null>(null)
  const save = async (id: string) => {
    const v = Number(rates[id])
    if (!(v >= 0)) return toast.error('Enter a price per minute.')
    try { await resellerApi.setRate(id, v); toast.success('Price saved'); setRates((x) => { const { [id]: _g, ...rest } = x; return rest }); qc.invalidateQueries({ queryKey: ['reseller-customers'] }) } catch (e) { say(e) }
  }
  const [find, setFind] = React.useState('')
  const d = q.data
  const shown = (d?.customers ?? []).filter((c) => `${c.name} ${c.email ?? ''} ${c.contact_email ?? ''} ${c.contact_phone ?? ''}`.toLowerCase().includes(find.trim().toLowerCase()))
  return (
    <div className="space-y-5">
      <div className="grid gap-4 sm:grid-cols-4">
        <StatCard label="Customers" value={d?.customers.length ?? 0} loading={q.isLoading} />
        <StatCard label="Minutes this month" value={Math.round(d?.totals.minutes ?? 0)} loading={q.isLoading} />
        <StatCard label="Billed to customers" value={money(d?.totals.revenue ?? 0)} loading={q.isLoading} />
        <StatCard label="You keep" value={money(d?.totals.margin ?? 0, 2)} hint={`Billed to customers minus what you pay ${BRAND} (₹${d?.wholesale_rate ?? 0} per minute).`} loading={q.isLoading} />
      </div>
      <p className="text-[13px] text-soft">The figures here are for this calendar month.</p>
      {!!d?.customers.length && <Input value={find} onChange={(e) => setFind(e.target.value)} placeholder="Search by name, email or phone" aria-label="Search customers" className="max-w-sm" />}
      <Card className="overflow-x-auto p-0">
        {q.isLoading ? <TableSkeleton rows={4} /> : !d?.customers.length ? <EmptyState emoji="🤝" title="No customers yet" text="When someone signs up on your web address, they show up here with their usage and your earnings." /> : (
          <table className="w-full text-sm">
            <thead><tr className="border-b text-left text-xs uppercase tracking-wider text-soft"><th className="p-3">Customer</th><th className="p-3">Can use</th><th className="p-3 text-right">Calls</th><th className="p-3 text-right">Minutes</th><th className="p-3 text-right">Billed</th><th className="p-3 text-right">Your cost</th><th className="p-3 text-right">You keep</th><th className="p-3 text-right">Wallet</th><th className="p-3">Price / min</th><th className="p-3" /></tr></thead>
            <tbody>{shown.map((c) => (
              <tr key={c.id} className="border-b last:border-0">
                <td className="p-3 font-medium">{c.name}{c.paused && <span className="ml-2 text-xs font-normal text-bad">paused</span>}{c.sub && <div className="text-xs font-normal text-soft">Sub-account</div>}{c.email && <div className="text-xs font-normal text-soft">{c.email}</div>}{(c.contact_email || c.contact_phone) && <div className="text-xs font-normal text-soft">Support: {[c.contact_email, c.contact_phone].filter(Boolean).join(" · ")}</div>}{c.joined && <div className="text-xs font-normal text-soft">Joined {new Date(c.joined).toLocaleDateString()}</div>}</td><td className="p-3 text-xs text-soft">{(c.products ?? ['voice', 'ivr']).map((x) => (x === 'ivr' ? 'IVR' : 'Voice')).join(' + ')}</td><td className="p-3 text-right">{c.calls}</td><td className="p-3 text-right">{c.minutes}</td><td className="p-3 text-right">{money(c.revenue, 2)}</td><td className="p-3 text-right text-soft">{money(c.cost, 2)}</td><td className="p-3 text-right">{money(c.margin, 2)}</td><td className="p-3 text-right">{money(c.balance)}</td>
                <td className="p-3"><div className="flex items-center gap-2"><Input className="h-8 w-20" type="number" min={0} step="0.1" value={rates[c.id] ?? String(c.rate ?? '')} onChange={(e) => setRates((x) => ({ ...x, [c.id]: e.target.value }))} />{rates[c.id] != null && <Button size="sm" onClick={() => save(c.id)}>Save</Button>}</div></td>
                <td className="p-3 text-right"><div className="flex justify-end gap-2"><Button size="sm" variant="secondary" onClick={() => setManage(c)}>Manage</Button><Button size="sm" variant="ghost" onClick={() => setAdjust({ id: c.id, name: c.name })}>Adjust wallet</Button></div></td>
              </tr>))}</tbody>
          </table>)}
      </Card>
      {manage && <ManageCustomer c={manage} onClose={() => setManage(null)} onWallet={() => setAdjust({ id: manage.id, name: manage.name })} />}
      {adjust && <WalletAdjust id={adjust.id} name={adjust.name} onClose={() => setAdjust(null)} />}
    </div>
  )
}

function PaymentAccount({ p, saved, onChange }: { p: PayProvider; saved?: PayAccount; onChange: () => void }) {
  const [open, setOpen] = React.useState(false)
  const [vals, setVals] = React.useState<Record<string, string>>({})
  const [sandbox, setSandbox] = React.useState(saved?.sandbox ?? false)
  const [busy, setBusy] = React.useState(false)
  const run = async (fn: () => Promise<unknown>, ok: string) => { setBusy(true); try { await fn(); toast.success(ok); onChange(); setOpen(false); setVals({}) } catch (e) { say(e) } finally { setBusy(false) } }
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2"><b>{p.label}</b>{saved?.active ? <Badge tone="green">Customers pay here</Badge> : saved ? <Badge tone="gray">Connected, not in use</Badge> : null}{saved?.sandbox && <Badge tone="orange">Test mode</Badge>}</div>
        <div className="flex flex-wrap gap-2">
          {saved && !saved.active && <Button size="sm" onClick={() => run(() => resellerApi.usePayment(p.provider), 'Customers will now pay through ' + p.label)} disabled={busy}>Use this</Button>}
          {saved?.active && <Button size="sm" variant="secondary" onClick={() => run(() => resellerApi.pausePayment(p.provider), 'Paused')} disabled={busy}>Pause</Button>}
          <Button size="sm" variant="secondary" onClick={() => setOpen((v) => !v)}>{saved ? 'Edit keys' : 'Connect'}</Button>
          {saved && <Button size="sm" variant="ghost" onClick={() => { if (window.confirm('Remove ' + p.label + '? Customers will no longer be able to pay through it.')) void run(() => resellerApi.removePayment(p.provider), 'Removed') }} disabled={busy}>Remove</Button>}
        </div>
      </div>
      {open && (
        <div className="mt-4 space-y-3">
          <p className="text-xs text-soft">Find these in your {p.label} dashboard (<a className="underline" href={p.link} target="_blank" rel="noreferrer">open it</a>). They are stored encrypted and never shown again.</p>
          {p.fields.map((fl) => (
            <Field key={fl.key} label={fl.label} hint={saved?.keys[fl.key] ? 'Saved: ' + saved.keys[fl.key] + (fl.secret ? '. Leave blank to keep it.' : '') : undefined}>
              <Input type={fl.secret ? 'password' : 'text'} autoComplete="off" value={vals[fl.key] ?? (fl.secret ? '' : saved?.keys[fl.key] ?? '')} onChange={(e) => setVals((v) => ({ ...v, [fl.key]: e.target.value }))} />
            </Field>
          ))}
          {['cashfree', 'payu', 'paytm'].includes(p.provider) && <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={sandbox} onChange={(e) => setSandbox(e.target.checked)} /> These are test keys (no real money)</label>}
          <Button onClick={() => run(() => resellerApi.savePayment(p.provider, vals, sandbox), 'Saved. Click "Use this" so customers pay here.')} disabled={busy}>{busy ? 'Checking…' : 'Save keys'}</Button>
        </div>
      )}
    </Card>
  )
}

function InvoiceDetailsCard() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['reseller-invoice-details'], queryFn: resellerApi.invoiceDetails })
  const [f, setF] = React.useState({ name: '', address: '', gstin: '', state: '', sac: '' })
  React.useEffect(() => { if (q.data) setF(q.data) }, [q.data])
  const save = async () => { try { await resellerApi.saveInvoiceDetails(f); toast.success('Invoice details saved'); qc.invalidateQueries({ queryKey: ['reseller-invoice-details'] }) } catch (e) { say(e) } }
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) => setF({ ...f, [k]: e.target.value })
  return (
    <Card className="space-y-3 p-4">
      <div><h3 className="font-semibold">Invoice details</h3><p className="text-sm text-soft">Your customers' monthly invoices are made in this name. Until you fill in the name and address, they get no invoice. Without a GSTIN, no GST is added.</p></div>
      <Field label="Legal business name"><Input value={f.name} onChange={set('name')} /></Field>
      <Field label="Address"><Input value={f.address} onChange={set('address')} /></Field>
      <div className="grid gap-3 sm:grid-cols-3">
        <Field label="GSTIN (if registered)"><Input value={f.gstin} onChange={set('gstin')} /></Field>
        <Field label="State code (e.g. 07)"><Input value={f.state} onChange={set('state')} maxLength={2} /></Field>
        <Field label="SAC code (optional)"><Input value={f.sac} onChange={set('sac')} /></Field>
      </div>
      <div className="flex justify-end"><Button variant="primary" onClick={save}>Save invoice details</Button></div>
    </Card>
  )
}

function Payments() {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['reseller', 'payments'], queryFn: resellerApi.payments, retry: false })
  if (q.isLoading) return <TableSkeleton rows={4} />
  if (q.error || !q.data) return <EmptyState emoji="⚠️" title="Couldn't load payment settings" text={q.error instanceof Error ? q.error.message : 'Please try again.'} />
  const live = q.data.saved.find((s) => s.active)
  return (
    <div className="max-w-2xl space-y-4">
      <InvoiceDetailsCard />
      <ReceivePanel who="customers" />
      <Card className="p-4 text-sm">
        <p><b>Your customers pay you directly.</b> Connect your own payment account. When a customer adds money, it goes straight to your bank account through your gateway. We add the balance to their wallet only after the gateway confirms the payment.</p>
        <p className="mt-2 text-soft">{live ? <>Customers pay through <b>{live.label}</b>.</> : 'Nothing is switched on yet, so your customers cannot add money. Connect one account below and click "Use this".'}</p>
      </Card>
      {q.data.providers.map((p) => <PaymentAccount key={p.provider} p={p} saved={q.data.saved.find((s) => s.provider === p.provider)} onChange={() => qc.invalidateQueries({ queryKey: ['reseller', 'payments'] })} />)}
      <p className="text-xs text-soft">You are responsible for GST on what you sell to your customers. Keep your wholesale balance topped up with us so their calls never stop.</p>
    </div>
  )
}

const TABS = [['overview', 'Overview', BarChart3], ['customers', 'Customers', Users], ['setup', 'Brand and prices', Settings2], ['payments', 'Payments', CreditCard]] as const

/** Who the company is and where its site lives, shown above every tab. */
function CompanyHeader({ r }: { r: Reseller }) {
  const url = r.custom_domain ? `https://${r.custom_domain}` : null
  const copy = () => { void navigator.clipboard.writeText(url!).then(() => toast.success('Link copied')) }
  return (
    <Card className="relative mb-6 overflow-hidden p-6">
      <div className="pointer-events-none absolute -right-16 -top-24 h-64 w-64 rounded-full blur-3xl" style={{ background: r.primary_color || 'hsl(var(--accent))', opacity: 0.16 }} aria-hidden />
      <div className="relative flex flex-wrap items-center gap-5">
        {r.logo_url ? <img src={r.logo_url} alt="" className="h-16 w-16 rounded-2xl border bg-surface object-contain p-1.5" />
          : <div className="grid h-16 w-16 place-items-center rounded-2xl text-2xl font-bold text-white" style={{ background: r.primary_color || '#2563eb' }}>{r.brand_name.trim()[0]?.toUpperCase()}</div>}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-[28px] font-bold leading-tight tracking-[-0.03em]">{r.brand_name}</h1>
            <Badge tone={r.status === 'active' ? 'green' : r.status === 'suspended' ? 'red' : 'orange'}>{r.status === 'active' ? 'Live' : r.status === 'suspended' ? 'Switched off' : 'Waiting for approval'}</Badge>
          </div>
          <p className="mt-1 text-sm text-soft">{r.tagline || `Your customers see your name, logo and colours, not ${BRAND}.`}</p>
          <div className="mt-2.5 flex flex-wrap items-center gap-x-5 gap-y-1.5 text-[13px] text-soft">
            {url && <span className="flex items-center gap-1.5"><Globe size={13} />{r.custom_domain}<Badge tone={r.domain_ok ? 'green' : 'orange'}>{r.domain_ok ? 'Domain live' : 'Domain not live yet'}</Badge></span>}
            {r.support_email && <span className="flex items-center gap-1.5"><Mail size={13} />{r.support_email}</span>}
            {r.support_phone && <span className="flex items-center gap-1.5"><Phone size={13} />{r.support_phone}</span>}
          </div>
        </div>
        {url && <div className="flex gap-2"><Button variant="secondary" onClick={copy}><Copy size={14} />Copy link</Button><a href={url} target="_blank" rel="noreferrer"><Button variant="primary">Visit your site<ArrowUpRight size={14} /></Button></a></div>}
      </div>
    </Card>
  )
}

export function ResellerPage() {
  const me = useMe().data
  const qc = useQueryClient()
  const mine = me?.reseller
  const q = useQuery({ queryKey: ['reseller'], queryFn: resellerApi.get, enabled: !!mine, retry: false })
  const [tab, setTab] = React.useState<CompanyTab>('overview')
  const done = () => { qc.invalidateQueries({ queryKey: ['reseller'] }); qc.invalidateQueries({ queryKey: ['me'] }) }
  if (me?.current_workspace?.sub_account || (me?.branding?.reseller && !mine)) return <EmptyState emoji="🔒" title="Not available here" text="This is only for main accounts." />
  if (mine && q.isLoading) return <TableSkeleton rows={6} />
  if (mine && q.error instanceof ApiError) return <EmptyState emoji="⚠️" title="Couldn't load your company" text={q.error.message} />
  const r = q.data ?? null
  const state = r?.status
  if (!mine) return <CompanyOnboarding onDone={done} />
  return (
    <div>
      {r ? <CompanyHeader r={r} /> : <PageHeader title="Your AI company" />}
      {state === 'pending' && <Card className="mb-5 border-amber-300/60 bg-amber-50/60 p-4 text-sm dark:bg-amber-950/20">Your company is created but not live yet. We check your business details first, then switch it on and tell you your wholesale price. Phone numbers also need KYC (company or GST, ID and address proof) before they can be used.</Card>}
      {r && (
        <div className="mb-6 flex gap-1 overflow-x-auto rounded-2xl border bg-surface p-1.5 text-sm" role="tablist">
          {TABS.map(([t, label, Icon]) => (
            <button key={t} type="button" role="tab" aria-selected={tab === t} onClick={() => setTab(t)} className={cn('flex flex-1 items-center justify-center gap-2 whitespace-nowrap rounded-xl px-4 py-2.5 font-medium transition', tab === t ? 'bg-accent-soft text-accent' : 'text-soft hover:text-ink')}>
              <Icon size={15} />{label}{t === 'customers' && r.customers ? ` (${r.customers})` : ''}
            </button>
          ))}
        </div>
      )}
      {r && tab === 'overview' ? <CompanyOverviewTab r={r} go={setTab} /> : r && tab === 'customers' ? <Customers /> : r && tab === 'payments' ? <Payments /> : <Setup key={r?.slug ?? 'new'} r={r} onDone={done} />}
    </div>
  )
}
