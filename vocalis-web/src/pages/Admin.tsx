import * as React from 'react'
import { toast } from 'sonner'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Dialog, Field, Input, Switch, Textarea } from '@/components/ui'
import { EmptyState, PageHeader, SearchPill, StatCard, TableSkeleton } from '@/components/shared'
import { http } from '@/lib/api/http'
import { useMe } from '@/lib/useMe'
import { pixelsApi, type MadePixel } from '@/lib/api/pixels'
import { AccountControls, TeamRoles, type AccountInfo } from '@/components/AdminAccountControls'
import { ResellerAdmin } from '@/components/ResellerAdmin'
import { SwarvoApiPricingAdmin } from '@/components/SwarvoApiPricingAdmin'

/** The owner's view of every customer. Only the platform owner account sees this; the server checks it again on every request. */
interface Overview { users: number; workspaces: number; new_workspaces_7d: number; agents: number; live_agents: number; calls_24h: number; calls_7d: number; bonus_given: number; bonus_limit: number; phone_verified: number; currency: string }
interface Row { id: string; name: string; owner: string | null; created: string | null; balance: number | null; agents: number; calls: number; phone_verified: boolean; bonus: boolean; adopted: boolean; child: boolean; company_customer?: boolean; origin?: { kind: string; label: string; parent: string | null } | null; numbers?: string[] }
interface Detail { account?: AccountInfo; voice_pulse?: number; ivr_pulse?: number | null; swarvo_tts?: boolean; id: string; name: string; created: string | null; adopted: boolean; currency: string; balance: number; minutes_available: number; month_minutes: number; month_spend: number; calls_30d: number; phone_verified: boolean; verified_phone: string | null; bonus_given: boolean; members: { email: string; role: string }[]; agents: { id: string; name: string; status: string; voice: string | null }[] }
const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const money = (n: number | null | undefined, cur = 'INR') => (n == null ? '—' : new Intl.NumberFormat('en-IN', { style: 'currency', currency: cur, maximumFractionDigits: 2 }).format(n))
const day = (d: string | null) => (d ? new Date(d).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '—')

/** Swarvo Pixel devices: make a batch with printed ids and activation codes, switch one off, or give it a new code. Codes are shown once. */
function PixelAdmin() {
  const qc = useQueryClient()
  const list = useQuery({ queryKey: ['admin', 'pixels'], queryFn: pixelsApi.adminList })
  const [count, setCount] = React.useState('10')
  const [batch, setBatch] = React.useState('')
  const [made, setMade] = React.useState<MadePixel[] | null>(null)
  const refresh = () => qc.invalidateQueries({ queryKey: ['admin', 'pixels'] })
  const make = useMutation({ mutationFn: () => pixelsApi.adminMake({ count: Number(count), prefix: 'SWARVO', batch }), onSuccess: (r) => { setMade(r); refresh() }, onError: say })
  const flip = useMutation({ mutationFn: (v: { id: string; on: boolean }) => pixelsApi.adminSwitch(v.id, v.on), onSuccess: () => { toast.success('Saved'); refresh() }, onError: say })
  const rekey = useMutation({ mutationFn: (id: string) => pixelsApi.adminNewCode(id), onSuccess: (r) => { setMade([r]); refresh() }, onError: say })
  const csv = () => {
    const blob = new Blob([`device_id,activation_code\n${(made ?? []).map((m) => `${m.device_id},${m.code}`).join('\n')}\n`], { type: 'text/csv' })
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `swarvo-pixel-codes-${new Date().toISOString().slice(0, 10)}.csv`; a.click(); URL.revokeObjectURL(a.href)
  }
  const rows = list.data ?? []
  return (
    <Card className="mt-6 rounded-2xl p-5 shadow-none">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 flex-1"><div className="text-[15px] font-semibold">Swarvo Pixel devices</div><p className="mt-1 text-[13px] text-soft">Make devices with their ids and activation codes. A customer types the id and code on the sign-in page and gets the device's own account. The codes are shown once, so download them.</p></div>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="How many"><Input className="w-24" type="number" min={1} max={500} value={count} onChange={(e) => setCount(e.target.value)} /></Field>
          <Field label="Batch name (optional)"><Input className="w-44" placeholder="e.g. Expo Nov 2026" value={batch} onChange={(e) => setBatch(e.target.value)} /></Field>
          <Button variant="primary" disabled={make.isPending || !(Number(count) >= 1)} onClick={() => make.mutate()}>{make.isPending ? 'Making…' : 'Make devices'}</Button>
        </div>
      </div>
      {rows.length > 0 && (
        <div className="mt-4 max-h-80 overflow-auto rounded-xl border">
          <table className="w-full min-w-[640px] text-left text-sm">
            <thead className="sticky top-0 bg-surface text-xs text-soft"><tr><th className="px-3 py-2 font-medium">Device</th><th className="px-3 py-2 font-medium">Status</th><th className="px-3 py-2 font-medium">Batch</th><th className="px-3 py-2 font-medium">Last seen</th><th className="px-3 py-2" /></tr></thead>
            <tbody>{rows.map((r) => (
              <tr key={r.device_id} className="border-t">
                <td className="px-3 py-2 font-medium">{r.device_id}{r.fw && <span className="ml-2 text-xs font-normal text-soft">fw {r.fw}</span>}</td>
                <td className="px-3 py-2"><Badge tone={r.status === 'revoked' ? 'red' : r.online ? 'green' : 'gray'}>{r.status === 'revoked' ? 'Switched off' : r.online ? 'Online' : r.claimed ? 'Signed in' : 'Not signed in'}</Badge></td>
                <td className="px-3 py-2 text-soft">{r.batch || '—'}</td>
                <td className="px-3 py-2 text-soft">{r.last_seen ? new Date(r.last_seen).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : '—'}</td>
                <td className="px-3 py-2 text-right"><div className="flex justify-end gap-1">
                  <Button size="sm" variant="ghost" onClick={() => flip.mutate({ id: r.device_id, on: r.status === 'revoked' })}>{r.status === 'revoked' ? 'Switch on' : 'Switch off'}</Button>
                  <Button size="sm" variant="ghost" onClick={() => { if (window.confirm(`Give ${r.device_id} a new activation code? The old one stops working at once, on the website and on the device.`)) rekey.mutate(r.device_id) }}>New code</Button>
                </div></td>
              </tr>))}</tbody>
          </table>
        </div>)}
      <Dialog open={!!made} onOpenChange={(v) => !v && setMade(null)} title="Activation codes" description="This is the only time these codes are shown. Download them and print them on the cards.">
        <div className="max-h-72 overflow-auto rounded-xl border"><table className="w-full text-sm"><tbody>{(made ?? []).map((m) => <tr key={m.device_id} className="border-b last:border-0"><td className="px-3 py-2 font-medium">{m.device_id}</td><td className="px-3 py-2 font-mono tracking-wide">{m.code}</td></tr>)}</tbody></table></div>
        <div className="mt-4 flex gap-2"><Button variant="primary" onClick={csv}>Download CSV</Button><Button onClick={() => { navigator.clipboard?.writeText((made ?? []).map((m) => `${m.device_id}  ${m.code}`).join('\n')); toast.success('Copied') }}>Copy all</Button></div>
      </Dialog>
    </Card>
  )
}

/** Support requests from the help form and the chat assistant. Each one carries the customer's account summary and the chat; a reply is emailed to them and shown to the assistant. */
interface Ticket { id: number; ref: string; workspace: string; email: string | null; topic: string | null; source: string; status: string; subject: string; body: string; reply: string | null; created: string | null }
function SupportAdmin() {
  const qc = useQueryClient()
  const [which, setWhich] = React.useState<'open' | 'all'>('open')
  const [open, setOpen] = React.useState<number | null>(null)
  const [reply, setReply] = React.useState('')
  const list = useQuery({ queryKey: ['admin', 'support', which], queryFn: () => http<Ticket[]>(`/admin/support?status=${which}`) })
  const answer = useMutation({
    mutationFn: (b: { id: number; status?: 'open' | 'closed'; reply?: string }) => http(`/admin/support/${b.id}`, { method: 'PATCH', json: { status: b.status, reply: b.reply } }),
    onSuccess: () => { toast.success('Saved'); setReply(''); setOpen(null); qc.invalidateQueries({ queryKey: ['admin', 'support'] }) }, onError: say,
  })
  const rows = list.data ?? []
  return (
    <div className="mt-8">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-[15px] font-semibold">Support requests{which === 'open' && rows.length > 0 && <Badge tone="accent">{rows.length} open</Badge>}</h2>
        <div className="flex gap-1 rounded-xl bg-muted/60 p-1 text-[13px]" role="tablist">
          {(['open', 'all'] as const).map((w) => <button key={w} type="button" role="tab" aria-selected={which === w} onClick={() => setWhich(w)} className={`rounded-lg px-3 py-1 font-medium transition ${which === w ? 'bg-surface shadow-sm' : 'text-soft hover:text-ink'}`}>{w === 'open' ? 'Open' : 'All'}</button>)}
        </div>
      </div>
      <Card className="mt-3 divide-y overflow-hidden p-0">
        {list.isLoading ? <TableSkeleton rows={3} /> : rows.length === 0 ? <div className="p-6 text-center text-sm text-soft">{which === 'open' ? 'No open requests. 🎉' : 'No requests yet.'}</div> : rows.map((t) => (
          <div key={t.id}>
            <button type="button" onClick={() => { setOpen(open === t.id ? null : t.id); setReply(t.reply ?? '') }} className="flex w-full items-start justify-between gap-3 px-4 py-3 text-left transition hover:bg-muted/50">
              <div className="min-w-0"><div className="truncate text-sm font-medium">{t.subject}</div><div className="mt-0.5 truncate text-xs text-soft">{t.ref} · {t.workspace} · {t.email ?? 'unknown'} · {day(t.created)}</div></div>
              <div className="flex shrink-0 gap-1.5">{t.source === 'bot' && <Badge>Chat</Badge>}<Badge tone={t.status === 'open' ? 'accent' : undefined}>{t.status}</Badge></div>
            </button>
            {open === t.id && (
              <div className="space-y-3 border-t bg-muted/30 px-4 py-3">
                <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-xl border bg-surface p-3 font-sans text-[12.5px] leading-relaxed">{t.body}</pre>
                <Field label="Reply to the customer (emailed to them)"><Textarea rows={3} value={reply} onChange={(e) => setReply(e.target.value)} placeholder="What we did, or what we need from them…" maxLength={2000} /></Field>
                <div className="flex flex-wrap gap-2">
                  <Button variant="primary" disabled={answer.isPending || !reply.trim()} onClick={() => answer.mutate({ id: t.id, reply, status: 'closed' })}>Send reply and close</Button>
                  <Button variant="secondary" disabled={answer.isPending || !reply.trim()} onClick={() => answer.mutate({ id: t.id, reply })}>Send reply, keep open</Button>
                  {t.status === 'open' ? <Button variant="ghost" disabled={answer.isPending} onClick={() => answer.mutate({ id: t.id, status: 'closed' })}>Close without reply</Button> : <Button variant="ghost" disabled={answer.isPending} onClick={() => answer.mutate({ id: t.id, status: 'open' })}>Reopen</Button>}
                </div>
              </div>)}
          </div>))}
      </Card>
    </div>
  )
}

/** Write to your customers: news, maintenance notices, a personal note. Send yourself a test first. */
function EmailCustomers() {
  const [audience, setAudience] = React.useState<'all' | 'list'>('all')
  const [emails, setEmails] = React.useState('')
  const [subject, setSubject] = React.useState('')
  const [message, setMessage] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const ok = subject.trim().length >= 3 && message.trim().length >= 3 && (audience === 'all' || emails.includes('@'))
  const send = async (test: boolean) => {
    if (!test && !window.confirm(audience === 'all' ? 'Send this to every customer?' : 'Send this to the listed addresses?')) return
    setBusy(true)
    try {
      const r = await http<{ queued: number }>('/admin/email', { method: 'POST', json: { audience, emails: emails.split(/[\s,;]+/).filter(Boolean), subject, message, test } })
      toast.success(test ? 'A test copy is on its way to you' : `Sending to ${r.queued} ${r.queued === 1 ? 'person' : 'people'}`)
    } catch (e) { say(e) } finally { setBusy(false) }
  }
  return (
    <Card className="mt-6 space-y-3 p-5">
      <div className="text-[14px] font-semibold">Email customers</div>
      <div className="flex gap-2">{([['all', 'Every customer'], ['list', 'Specific addresses']] as const).map(([k, l]) => <button key={k} type="button" aria-pressed={audience === k} onClick={() => setAudience(k)} className={`rounded-md border px-3 py-1 text-sm ${audience === k ? 'border-accent bg-accent-soft text-accent' : 'text-soft'}`}>{l}</button>)}</div>
      {audience === 'list' && <Field label="Addresses (separated by commas or new lines)"><Textarea value={emails} onChange={(e) => setEmails(e.target.value)} rows={2} /></Field>}
      <Field label="Subject"><Input value={subject} onChange={(e) => setSubject(e.target.value)} maxLength={150} /></Field>
      <Field label="Message"><Textarea value={message} onChange={(e) => setMessage(e.target.value)} rows={5} maxLength={5000} placeholder="Write it like a normal email. New lines become paragraphs." /></Field>
      <div className="flex flex-wrap items-center gap-2"><Button disabled={!ok || busy} onClick={() => send(true)}>Send me a test</Button><Button variant="primary" disabled={!ok || busy} onClick={() => send(false)}>Send</Button>
        <span className="text-xs text-soft">One email a second or so, so a long list takes a while. Use it for service news, not for advertising.</span></div>
    </Card>
  )
}

type AdminNumber = { id: number; number: string; country: string | null; kind: string; active: boolean; granted: boolean; carrier: string | null; sandbox: boolean; monthly: number; agent_id: string | null; agent_name: string | null; ivr_id: string | null; ivr_name: string | null; fallback: string | null; hours: boolean; issues: string[]; agent: boolean }
type AdminNumbers = { numbers: AdminNumber[]; agents: { id: string; name: string; live: boolean }[]; menus: { id: string; name: string; status: string }[] }

/** Every number of a customer, what answers it and what looks wrong, with the fixes support needs. Also gives the customer a number from your own carrier account (a free testing number, for example). */
function AccountNumbers({ id }: { id: string }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['admin', 'numbers', id], queryFn: () => http<AdminNumbers>(`/admin/workspaces/${id}/numbers`) })
  const [num, setNum] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const done = () => qc.invalidateQueries({ queryKey: ['admin', 'numbers', id] })
  const give = async () => {
    setBusy(true)
    try { await http(`/admin/workspaces/${id}/numbers`, { method: 'POST', json: { number: num.replace(/[\s()-]/g, '') } }); toast.success('Number given'); setNum(''); done() } catch (e) { say(e) } finally { setBusy(false) }
  }
  const fix = async (nid: number, body: Record<string, unknown>) => { try { await http(`/admin/workspaces/${id}/numbers/${nid}`, { method: 'PATCH', json: body }); toast.success('Saved'); done() } catch (e) { say(e) } }
  const takeBack = async (nid: number) => {
    if (!window.confirm('Take this number back? The customer can no longer use it. It stays on your carrier account.')) return
    try { await http(`/admin/workspaces/${id}/numbers/${nid}`, { method: 'DELETE' }); done() } catch (e) { say(e) }
  }
  const d = q.data
  return (
    <div>
      <div className="mb-2 text-[13px] font-medium">Phone numbers ({d?.numbers.length ?? 0})</div>
      {!d?.numbers.length ? <p className="mb-2 text-sm text-soft">This account has no numbers.</p> : <div className="mb-2 space-y-2">{d.numbers.map((n) => (
        <div key={n.id} className="rounded-xl border p-3 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div><span className="num font-medium">{n.number}</span><span className="ml-2 text-xs text-soft">{[n.country, n.kind, n.carrier, n.sandbox ? 'practice' : null, n.granted ? 'given by you' : null, n.monthly ? `${money(n.monthly)}/month` : null].filter(Boolean).join(' · ')}</span></div>
            <label className="flex items-center gap-2 text-xs"><input type="checkbox" checked={n.active} onChange={(e) => fix(n.id, { active: e.target.checked })} />On</label>
          </div>
          <div className="mt-2 grid gap-2 sm:grid-cols-[1fr_auto]">
            <select className="h-9 rounded-lg border bg-surface px-2 text-sm" value={n.ivr_id ? `ivr:${n.ivr_id}` : (n.agent_id ?? '')} onChange={(e) => fix(n.id, { answer: e.target.value })} aria-label="Answered by">
              <option value="">Nobody answers</option>
              <optgroup label="AI voice agents">{d.agents.map((a) => <option key={a.id} value={a.id}>{a.name}{a.live ? '' : ' (not live)'}</option>)}</optgroup>
              {!!d.menus.length && <optgroup label="Phone menus">{d.menus.map((m) => <option key={m.id} value={`ivr:${m.id}`}>{m.name}{m.status !== 'live' ? ' (not live)' : ''}</option>)}</optgroup>}
            </select>
            <div className="flex gap-1">
              {n.fallback && <Button size="sm" variant="ghost" onClick={() => fix(n.id, { clear_fallback: true })} title={`Fallback ${n.fallback}`}>Clear fallback</Button>}
              {n.hours && <Button size="sm" variant="ghost" onClick={() => fix(n.id, { clear_hours: true })}>Clear business hours</Button>}
              {n.granted && <Button size="sm" variant="ghost" className="text-bad" onClick={() => takeBack(n.id)}>Take back</Button>}
            </div>
          </div>
          {n.issues.map((t) => <p key={t} className="mt-1.5 text-xs text-warn">{t}</p>)}
        </div>))}</div>}
      <div className="grid gap-2 sm:grid-cols-[1fr_auto]">
        <Input placeholder="Give a number: +14155550123 (on your Plivo account)" value={num} onChange={(e) => setNum(e.target.value)} />
        <Button variant="primary" disabled={!/^\+[1-9]\d{7,14}$/.test(num.replace(/[\s()-]/g, '')) || busy} onClick={give}>{busy ? 'Giving…' : 'Give number'}</Button>
      </div>
      <p className="mt-1 text-xs text-soft">A given number is pointed at the platform for you, costs the customer no rent, and is never released at your carrier when taken back. Every change here is saved in the account’s log.</p>
    </div>
  )
}

export default function AdminPage() {
  const me = useMe()
  const qc = useQueryClient()
  const [q, setQ] = React.useState('')
  const [dq, setDq] = React.useState('')
  const [page, setPage] = React.useState(0)
  const [open, setOpen] = React.useState<string | null>(null)
  const [amount, setAmount] = React.useState('')
  const [note, setNote] = React.useState('')
  React.useEffect(() => { const t = setTimeout(() => { setDq(q); setPage(0) }, 250); return () => clearTimeout(t) }, [q])
  const allowed = !!me.data?.is_admin
  const ov = useQuery({ queryKey: ['admin', 'overview'], queryFn: () => http<Overview>('/admin/overview'), enabled: allowed })
  const list = useQuery({ queryKey: ['admin', 'ws', dq, page], queryFn: () => http<{ total: number; workspaces: Row[]; currency: string }>(`/admin/workspaces?limit=25&offset=${page * 25}${dq ? `&q=${encodeURIComponent(dq)}` : ''}`), enabled: allowed })
  const one = useQuery({ queryKey: ['admin', 'one', open], queryFn: () => http<Detail>(`/admin/workspaces/${open}`), enabled: allowed && !!open })
  const refresh = () => { qc.invalidateQueries({ queryKey: ['admin'] }) }
  const adjust = useMutation({
    mutationFn: () => http<{ balance: number }>(`/admin/workspaces/${open}/balance`, { method: 'POST', json: { amount: Number(amount), note } }),
    onSuccess: (r) => { toast.success(`Balance is now ${money(r.balance, one.data?.currency)}`); setAmount(''); setNote(''); refresh() }, onError: say,
  })
  const swarvo = useQuery({ queryKey: ['admin', 'swarvo'], queryFn: () => http<{ everyone: boolean; workspaces: { id: string; name: string }[]; discount_percent: number }>('/admin/swarvo-tts'), enabled: allowed })
  const setEveryone = useMutation({ mutationFn: (v: boolean) => http('/admin/swarvo-tts', { method: 'PUT', json: { everyone: v } }), onSuccess: () => { toast.success('Saved'); refresh() }, onError: say })
  const setOne = useMutation({ mutationFn: (v: boolean) => http(`/admin/workspaces/${open}/swarvo-tts`, { method: 'PUT', json: { enabled: v } }), onSuccess: () => { toast.success('Saved'); refresh() }, onError: say })
  const cycle = useMutation({ mutationFn: (b: { voice?: number; ivr?: number | null; set_ivr?: boolean }) => http(`/admin/workspaces/${open}/billing-cycle`, { method: 'PUT', json: b }), onSuccess: () => { toast.success('Billing cycle saved'); refresh() }, onError: say })
  const verify = useMutation({ mutationFn: () => http(`/admin/workspaces/${open}/verify-phone`, { method: 'POST' }), onSuccess: () => { toast.success('Marked as verified'); refresh() }, onError: say })

  if (me.isLoading) return <TableSkeleton rows={4} />
  if (!allowed) return <EmptyState emoji="🔒" title="This area is only for the platform owner" text="Sign in with the owner account to see it." />
  const o = ov.data
  const rows = list.data?.workspaces ?? []
  const pages = Math.max(1, Math.ceil((list.data?.total ?? 0) / 25))
  const d = one.data
  return (
    <div>
      <PageHeader title="Admin" subtitle="Every customer, their balance, agents and usage." />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatCard label="Customers" value={o?.workspaces ?? '—'} hint={o ? `${o.new_workspaces_7d} new this week` : undefined} loading={ov.isLoading} />
        <StatCard label="Agents" value={o?.agents ?? '—'} hint={o ? `${o.live_agents} live` : undefined} loading={ov.isLoading} />
        <StatCard label="Calls" value={o?.calls_7d ?? '—'} hint={o ? `${o.calls_24h} in the last day` : undefined} loading={ov.isLoading} />
        <StatCard label="Sign-up bonus" value={o ? `${o.bonus_given} / ${o.bonus_limit}` : '—'} hint={o ? `${o.phone_verified} numbers verified` : undefined} loading={ov.isLoading} />
      </div>

      <Card className="mt-6 flex flex-wrap items-center gap-4 rounded-2xl p-5 shadow-none">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 text-[15px] font-semibold">swarvo-tts 2.5 voices{swarvo.data && <Badge tone={swarvo.data.everyone ? 'green' : 'accent'}>{swarvo.data.everyone ? 'On for everyone' : 'Coming soon for customers'}</Badge>}</div>
          <p className="mt-1 text-[13px] text-soft">While this is off, the voices show as "Coming soon" and cannot be picked. Turn it on for everyone here, or for one customer at a time from their page below.{swarvo.data ? ` Calls spoken with them cost ${swarvo.data.discount_percent}% less.` : ''}</p>
          {swarvo.data && !swarvo.data.everyone && swarvo.data.workspaces.length > 0 && <p className="mt-2 text-[13px]">Open for: {swarvo.data.workspaces.map((w) => w.name).join(', ')}</p>}
        </div>
        <label className="flex items-center gap-2.5 text-sm font-medium">Everyone<Switch checked={!!swarvo.data?.everyone} onChange={(v) => setEveryone.mutate(v)} label="swarvo-tts for everyone" /></label>
      </Card>

      <EmailCustomers />
      <PixelAdmin />
      <SupportAdmin />
      <SwarvoApiPricingAdmin />
      <ResellerAdmin />

      <div className="mt-8 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <h2 className="text-[15px] font-semibold">Customers</h2>
        <SearchPill value={q} onChange={setQ} placeholder="Search name, email, phone number or id" className="sm:max-w-xs" />
      </div>
      <Card className="mt-3 overflow-hidden p-0">
        {list.isLoading ? <TableSkeleton rows={6} /> : rows.length === 0 ? <div className="p-8 text-center text-soft">No customers match.</div> : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead className="border-b text-xs text-soft"><tr><th className="px-4 py-3 font-medium">Workspace</th><th className="px-4 py-3 font-medium">Owner</th><th className="px-4 py-3 text-right font-medium">Balance</th><th className="px-4 py-3 text-right font-medium">Agents</th><th className="px-4 py-3 text-right font-medium">Calls</th><th className="px-4 py-3 font-medium">Joined</th></tr></thead>
              <tbody>{rows.map((r) => (
                <tr key={r.id} onClick={() => setOpen(r.id)} className="cursor-pointer border-b last:border-0 transition hover:bg-muted">
                  <td className="px-4 py-3"><div className="font-medium">{r.name}</div>{r.origin && <div className="text-xs text-soft">{r.origin.label}</div>}<div className="mt-0.5 flex gap-1.5">{r.adopted && <Badge>Classic</Badge>}{r.child && <Badge>Sub-account</Badge>}{r.company_customer && <Badge>Company customer</Badge>}{!r.phone_verified && !r.adopted && <Badge tone="accent">Number not verified</Badge>}</div></td>
                  <td className="px-4 py-3 text-soft">{r.owner ?? '—'}{!!r.numbers?.length && <div className="num mt-0.5 text-xs">{r.numbers.join(' · ')}</div>}</td>
                  <td className="num px-4 py-3 text-right">{money(r.balance, list.data?.currency)}</td>
                  <td className="num px-4 py-3 text-right">{r.agents}</td>
                  <td className="num px-4 py-3 text-right">{r.calls}</td>
                  <td className="px-4 py-3 text-soft">{day(r.created)}</td>
                </tr>))}</tbody>
            </table>
          </div>)}
      </Card>
      {pages > 1 && <div className="mt-3 flex items-center justify-end gap-2 text-sm text-soft"><Button variant="ghost" disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</Button>Page {page + 1} of {pages}<Button variant="ghost" disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</Button></div>}

      <Dialog open={!!open} onOpenChange={(v) => !v && setOpen(null)} title={d?.name ?? 'Customer'} description={d ? `Joined ${day(d.created)}` : undefined} wide>
        {!d ? <TableSkeleton rows={4} /> : (
          <div className="space-y-6">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              {[['Balance', money(d.balance, d.currency)], ['Minutes left', Math.round(d.minutes_available)], ['This month', money(d.month_spend, d.currency)], ['Calls (30 days)', d.calls_30d]].map(([l, v]) => <div key={String(l)} className="rounded-xl border p-3"><div className="text-xs text-soft">{l}</div><div className="num mt-0.5 text-[15px] font-semibold">{v}</div></div>)}
            </div>
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <Badge>{d.phone_verified ? `Number verified ${d.verified_phone ?? ''}` : 'Number not verified'}</Badge>
              <Badge>{d.bonus_given ? 'Sign-up bonus given' : 'No sign-up bonus'}</Badge>
              {!d.phone_verified && !d.adopted && <Button variant="ghost" onClick={() => verify.mutate()} disabled={verify.isPending}>Mark number as verified</Button>}
            </div>
            <div className="flex items-center justify-between gap-3 rounded-xl border p-3">
              <div><div className="text-[13px] font-medium">swarvo-tts 2.5 voices</div><p className="text-xs text-soft">{swarvo.data?.everyone ? 'Already on for everyone.' : 'Let this customer pick them before they open up to everyone.'}</p></div>
              <Switch checked={!!d.swarvo_tts || !!swarvo.data?.everyone} onChange={(v) => setOne.mutate(v)} label="swarvo-tts for this customer" />
            </div>
            <div className="rounded-xl border p-3">
              <div className="text-[13px] font-medium">Billing cycle</div>
              <p className="mb-3 text-xs text-soft">How this customer's usage is rounded up when it is billed.</p>
              <div className="grid gap-3 sm:grid-cols-2">
                <Field label="AI voice agents"><select className="h-10 w-full rounded-xl border bg-surface px-3 text-sm" value={d.voice_pulse ?? 60} disabled={cycle.isPending} onChange={(e) => cycle.mutate({ voice: Number(e.target.value) })}><option value={60}>Every 60 seconds (per minute)</option><option value={30}>Every 30 seconds</option></select></Field>
                <Field label="Swarvo IVR"><select className="h-10 w-full rounded-xl border bg-surface px-3 text-sm" value={d.ivr_pulse ?? ''} disabled={cycle.isPending} onChange={(e) => cycle.mutate({ ivr: e.target.value ? Number(e.target.value) : null, set_ivr: true })}><option value="">Customer chooses per menu</option><option value={60}>Every 60 seconds (per minute)</option><option value={30}>Every 30 seconds</option></select></Field>
              </div>
            </div>
            <div>
              <div className="mb-2 text-[13px] font-medium">Change balance</div>
              <div className="grid gap-2 sm:grid-cols-[140px_1fr_auto]">
                <Field label="Amount (negative removes)"><Input type="number" inputMode="decimal" placeholder="e.g. 100 or -50" value={amount} onChange={(e) => setAmount(e.target.value)} /></Field>
                <Field label="Reason (saved in the log)"><Input placeholder="e.g. Goodwill credit" value={note} onChange={(e) => setNote(e.target.value)} maxLength={120} /></Field>
                <div className="flex items-end"><Button variant="primary" className="w-full sm:w-auto" disabled={!Number(amount) || note.trim().length < 3 || adjust.isPending} onClick={() => adjust.mutate()}>Apply</Button></div>
              </div>
            </div>
            <AccountNumbers id={d.id} />
            {d.account && <AccountControls id={d.id} a={d.account} onChanged={refresh} onOpen={setOpen} />}
            <div><div className="mb-2 text-[13px] font-medium">Team</div><TeamRoles id={d.id} members={d.members} onChanged={refresh} /></div>
            <div><div className="mb-2 text-[13px] font-medium">Agents ({d.agents.length})</div>{d.agents.length === 0 ? <p className="text-sm text-soft">No agents yet.</p> : <div className="divide-y rounded-xl border">{d.agents.map((a) => <div key={a.id} className="flex items-center justify-between gap-3 px-3 py-2 text-sm"><span className="truncate font-medium">{a.name}</span><Badge>{a.status}</Badge></div>)}</div>}</div>
          </div>)}
      </Dialog>
    </div>
  )
}
