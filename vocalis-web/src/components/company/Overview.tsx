import * as React from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { Area, AreaChart, Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { AlertTriangle, ArrowRight, CheckCircle2, Circle, Clock, Coins, Mic, Phone, ReceiptText, Users, Wallet, Zap, type LucideIcon } from '@/components/icons'
import { Badge, Button, Card } from '@/components/ui'
import { TableSkeleton } from '@/components/shared'
import { resellerApi, type CompanyOverview, type PriceList, type Reseller } from '@/lib/api/reseller'
import { manualPayApi } from '@/lib/api/manualpay'
import { BRAND } from '@/config/brand'
import { cn, money } from '@/lib/utils'

const rupees = (n: number) => money(n, 2)
const count = (n: number) => Math.round(n).toLocaleString('en-IN')
const PRODUCT = { voice: { label: 'AI voice agents', icon: Mic }, ivr: { label: 'IVR menus', icon: Phone } } as const
export type CompanyTab = 'overview' | 'customers' | 'setup' | 'payments'

function Change({ now, before }: { now: number; before: number }) {
  if (!before) return <span className="text-soft">{now ? 'New in this period' : 'Nothing yet'}</span>
  const p = Math.round(((now - before) / Math.abs(before)) * 100)
  return <span className={p < 0 ? 'text-bad' : 'text-ok'}>{p >= 0 ? '+' : ''}{p}% <span className="text-soft">vs the period before</span></span>
}

function Kpi({ icon: Icon, label, value, foot, strong }: { icon: LucideIcon; label: string; value: string; foot: React.ReactNode; strong?: boolean }) {
  return (
    <Card className={cn('relative overflow-hidden p-5', strong && 'border-accent/50')}>
      <div className="pointer-events-none absolute -right-10 -top-10 h-28 w-28 rounded-full bg-accent/10 blur-2xl" aria-hidden />
      <div className="flex items-center gap-2 text-[12px] font-semibold uppercase tracking-wider text-soft"><span className="grid h-8 w-8 place-items-center rounded-lg bg-accent-soft text-accent"><Icon size={15} /></span>{label}</div>
      <div className="num mt-3 text-[30px] font-bold leading-none tracking-tight">{value}</div>
      <div className="mt-2 text-xs">{foot}</div>
    </Card>
  )
}

function Title({ title, text, action }: { title: string; text: string; action?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div><h3 className="text-[17px] font-semibold">{title}</h3><p className="mt-0.5 text-[13px] text-soft">{text}</p></div>
      {action}
    </div>
  )
}

function Steps({ title, list }: { title: string; list: PriceList }) {
  return (
    <div className="overflow-hidden rounded-xl border">
      <div className="border-b bg-muted/40 px-3.5 py-2 text-[11px] font-semibold uppercase tracking-wider text-soft">{title}</div>
      {list.steps.length ? list.steps.map((s) => (
        <div key={s.from} className={cn('flex items-center justify-between gap-3 border-b px-3.5 py-2 text-sm last:border-0', s.current && 'bg-accent-soft font-semibold text-accent')}>
          <span>Wallet from <span className="num">{money(s.from)}</span>{s.current && <span className="ml-2 text-[11px] font-medium">{title.startsWith('You') ? 'your step now' : 'new customers start here'}</span>}</span>
          <span className="num">{rupees(s.price)}/min</span>
        </div>
      )) : <div className="px-3.5 py-2 text-sm text-soft">One price for every wallet: <b className="num text-ink">{list.rate == null ? 'not set' : `${rupees(list.rate)}/min`}</b></div>}
    </div>
  )
}

function Pricing({ kind, pay, charge }: { kind: 'voice' | 'ivr'; pay: PriceList; charge: PriceList }) {
  const { label, icon: Icon } = PRODUCT[kind]
  const sell = charge.rate, cost = pay.rate
  const keep = sell != null && cost != null ? sell - cost : null
  const next = pay.steps.find((s) => !s.current && cost != null && s.price < cost)
  const Figure = ({ name, value, tone }: { name: string; value: number | null; tone?: string }) => (
    <div className="rounded-xl bg-muted/50 p-3">
      <div className="text-[11px] font-semibold uppercase tracking-wider text-soft">{name}</div>
      <div className={cn('num mt-1 text-2xl font-bold', tone)}>{value == null ? '—' : rupees(value)}</div>
      <div className="text-[11px] text-soft">per minute</div>
    </div>
  )
  return (
    <Card className="space-y-4 p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 font-semibold"><span className="grid h-9 w-9 place-items-center rounded-xl bg-accent-soft text-accent"><Icon size={17} /></span>{label}</div>
        <div className="flex gap-1.5"><Badge tone="gray">You: billed every {pay.pulse}s</Badge><Badge tone="gray">Customers: every {charge.pulse}s</Badge></div>
      </div>
      <div className="grid grid-cols-3 gap-2.5">
        <Figure name={`You pay ${BRAND}`} value={cost} />
        <Figure name="Customers pay" value={sell} tone="text-accent" />
        <Figure name="You keep" value={keep} tone={keep == null ? '' : keep < 0 ? 'text-bad' : 'text-ok'} />
      </div>
      {keep != null && keep <= 0 && <p className="text-[13px] text-warn">You earn nothing on {label.toLowerCase()} at these prices. Raise your customer price in Brand and prices.</p>}
      <div className="grid gap-3 md:grid-cols-2">
        <Steps title={`You pay ${BRAND}`} list={pay} />
        <Steps title="Your customers pay" list={charge} />
      </div>
      {next && <p className="text-[13px] text-soft">Keep <b className="num text-ink">{money(next.from)}</b> in your own wallet and your price drops to <b className="num text-ink">{rupees(next.price)}</b> a minute.</p>}
    </Card>
  )
}

function Cover({ w }: { w: CompanyOverview['wallet'] }) {
  const have = Math.max(w.balance, 0)
  const covered = w.need > 0 ? Math.min(100, Math.round((have / w.need) * 100)) : 100
  const stopped = !w.overdraft && w.balance <= 0
  const row = (name: string, value: string, hint: string) => (
    <div><div className="text-xs text-soft">{name}</div><div className="num mt-0.5 text-xl font-semibold">{value}</div><div className="text-[11px] text-soft">{hint}</div></div>
  )
  return (
    <Card className={cn('p-5', (stopped || w.short > 0) && 'border-warn/60')}>
      <Title title={`Your wallet with ${BRAND}`} text="Your customers' calls are paid from here. When it is empty, their calls stop." action={<Link to="/billing"><Button variant="primary">Add money <ArrowRight size={14} /></Button></Link>} />
      <div className="mt-4 grid gap-4 sm:grid-cols-3">
        {row('In your wallet', rupees(w.balance), w.overdraft ? 'Overdraft is allowed' : 'Ready to use')}
        {row('Credit your customers hold', rupees(w.held), 'At your prices')}
        {row('What those minutes cost you', rupees(w.need), `At your ${BRAND} price`)}
      </div>
      <div className="mt-4 h-2.5 overflow-hidden rounded-full bg-muted"><div className={cn('h-full rounded-full', covered < 100 || stopped ? 'bg-warn' : 'bg-ok')} style={{ width: `${Math.max(covered, 3)}%` }} /></div>
      <p className={cn('mt-2 text-[13px]', stopped || w.short > 0 ? 'font-medium text-warn' : 'text-soft')}>
        {stopped ? "Your wallet is empty, so your customers' calls are stopped now." : w.short > 0 ? `Add at least ${rupees(w.short)} to cover all the credit your customers hold.` : 'Your wallet covers all the credit your customers hold.'}
      </p>
    </Card>
  )
}

/** What still needs doing before customers can sign up, pay and call without trouble. */
function Checklist({ r, go }: { r: Reseller; go: (t: CompanyTab) => void }) {
  const gateway = useQuery({ queryKey: ['reseller', 'payments'], queryFn: resellerApi.payments, retry: false })
  const upi = useQuery({ queryKey: ['mp-mine'], queryFn: manualPayApi.mine, retry: false })
  const inv = useQuery({ queryKey: ['reseller-invoice-details'], queryFn: resellerApi.invoiceDetails, retry: false })
  if (gateway.isLoading || upi.isLoading || inv.isLoading) return null
  const items: [boolean, string, CompanyTab][] = [
    [r.status === 'active', `Company switched on by ${BRAND}`, 'setup'],
    [r.domain_ok, r.custom_domain ? `Your domain ${r.custom_domain} is live` : 'Add your own domain', 'setup'],
    [!!r.logo_url, 'Logo added', 'setup'],
    [!!(r.support_email && r.support_phone), 'Support email and phone added', 'setup'],
    [!!gateway.data?.saved.some((s) => s.active) || !!(upi.data?.enabled && upi.data.upi_id), 'A way for customers to pay you (gateway or UPI)', 'payments'],
    [!!(inv.data?.name && inv.data.address), 'Invoice details filled in', 'payments'],
  ]
  const done = items.filter((x) => x[0]).length
  if (done === items.length) return null
  return (
    <Card className="p-5">
      <Title title="Finish setting up" text={`${done} of ${items.length} done.`} />
      <div className="mt-3 grid gap-2 sm:grid-cols-2">
        {items.map(([ok, label, tab]) => (
          <button key={label} type="button" onClick={() => go(tab)} className={cn('flex items-center gap-2.5 rounded-xl border px-3.5 py-2.5 text-left text-sm transition-colors hover:border-accent/50', ok && 'text-soft')}>
            {ok ? <CheckCircle2 size={16} className="shrink-0 text-ok" /> : <Circle size={16} className="shrink-0 text-warn" />}<span className="flex-1">{label}</span>{!ok && <ArrowRight size={14} className="shrink-0 text-soft" />}
          </button>
        ))}
      </div>
    </Card>
  )
}

export function CompanyOverviewTab({ r, go }: { r: Reseller; go: (t: CompanyTab) => void }) {
  const [days, setDays] = React.useState(30)
  const q = useQuery({ queryKey: ['reseller', 'overview', days], queryFn: () => resellerApi.overview(days), retry: false, placeholderData: (old) => old })
  const d = q.data
  if (q.isLoading) return <TableSkeleton rows={8} />
  if (!d) return <Card className="p-5 text-sm">{q.error instanceof Error ? q.error.message : 'We could not load your company figures.'} <button className="text-accent underline" onClick={() => q.refetch()}>Try again</button></Card>
  const t = d.totals
  const share = t.revenue ? Math.round((t.margin / t.revenue) * 100) : 0
  const used = d.by_day.some((x) => x.voice || x.ivr || x.revenue || x.cost)
  const tip = { contentStyle: { borderRadius: 12, border: '1px solid hsl(var(--line))', background: 'hsl(var(--surface))', fontSize: 12 }, labelStyle: { color: 'hsl(var(--soft))' } }
  const axis = { fontSize: 11, tickLine: false, axisLine: false } as const
  const TH = 'px-4 py-2.5 text-left text-xs font-medium text-soft'
  return (
    <div className="space-y-6">
      <Checklist r={r} go={go} />
      {d.money_in.waiting > 0 && (
        <button type="button" onClick={() => go('payments')} className="flex w-full items-center gap-3 rounded-2xl border border-warn/50 bg-warn/10 p-4 text-left text-sm font-medium text-warn">
          <AlertTriangle size={17} /><span className="flex-1">{d.money_in.waiting} payment{d.money_in.waiting > 1 ? 's' : ''} from your customers waiting for you to confirm.</span><ArrowRight size={15} />
        </button>
      )}

      <Title title="Your business at a glance" text="Calls your customers made, what you billed them and what you paid for it."
        action={<div className="flex gap-1 rounded-xl bg-muted p-1 text-sm">{[7, 30, 90].map((n) => <button key={n} type="button" onClick={() => setDays(n)} className={cn('rounded-lg px-3 py-1 font-medium', days === n ? 'bg-surface shadow-sm' : 'text-soft')}>{n} days</button>)}</div>} />
      <div className="-mt-2 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        <Kpi icon={ReceiptText} label="Billed to customers" value={rupees(t.revenue)} foot={<Change now={t.revenue} before={d.previous.revenue} />} />
        <Kpi icon={Coins} label="Your cost" value={rupees(t.cost)} foot={<span className="text-soft">Paid from your wallet to {BRAND}</span>} />
        <Kpi icon={Zap} label="You keep" value={rupees(t.margin)} strong foot={<><span className="num font-semibold text-ok">{share}% margin</span> · <Change now={t.margin} before={d.previous.margin} /></>} />
        <Kpi icon={Clock} label="Minutes used" value={count(t.minutes)} foot={<><span className="text-soft">{count(t.calls)} calls · </span><Change now={t.minutes} before={d.previous.minutes} /></>} />
        <Kpi icon={Users} label="Customers" value={count(d.customers.total)} foot={<span className="text-soft">{d.customers.active} made calls · {d.customers.new} new · {d.customers.paused} paused · {d.customers.empty} with no balance</span>} />
        <Kpi icon={Wallet} label="Money received" value={rupees(d.money_in.amount)} foot={<span className="text-soft">{d.money_in.count} top-up{d.money_in.count === 1 ? '' : 's'} paid to you by customers</span>} />
      </div>

      <Cover w={d.wallet} />

      <div className="grid gap-4 xl:grid-cols-[1.5fr_1fr]">
        <Card className="p-5">
          <Title title="Money day by day" text="Billed to customers, your cost, and what you keep." />
          <div className="mt-3 flex flex-wrap gap-4 text-xs text-soft">{[['Billed', 'bg-accent'], ['Your cost', 'bg-warn'], ['You keep', 'bg-ok']].map(([n, c]) => <span key={n} className="flex items-center gap-1.5"><span className={cn('h-2 w-2 rounded-full', c)} />{n}</span>)}</div>
          {used ? (
            <div className="mt-3 h-64"><ResponsiveContainer><AreaChart data={d.by_day} margin={{ top: 6, right: 4, left: -8, bottom: 0 }}>
              <CartesianGrid vertical={false} strokeDasharray="3 5" strokeOpacity={0.16} /><XAxis dataKey="day" tickFormatter={(x: string) => x.slice(5)} {...axis} /><YAxis width={48} {...axis} />
              <Tooltip {...tip} formatter={(v) => rupees(Number(v))} />
              <Area dataKey="revenue" name="Billed" type="monotone" stroke="hsl(var(--accent))" strokeWidth={2} fill="hsl(var(--accent))" fillOpacity={0.12} />
              <Area dataKey="cost" name="Your cost" type="monotone" stroke="hsl(var(--warn))" strokeWidth={2} fill="transparent" />
              <Area dataKey="margin" name="You keep" type="monotone" stroke="hsl(var(--ok))" strokeWidth={2} fill="hsl(var(--ok))" fillOpacity={0.1} />
            </AreaChart></ResponsiveContainer></div>
          ) : <p className="py-16 text-center text-sm text-soft">No calls in this period yet. They will show up here.</p>}
        </Card>
        <Card className="p-5">
          <Title title="Minutes by product" text="AI voice agents and IVR menus." />
          {used ? (
            <div className="mt-6 h-64"><ResponsiveContainer><BarChart data={d.by_day} margin={{ top: 6, right: 4, left: -16, bottom: 0 }}>
              <CartesianGrid vertical={false} strokeDasharray="3 5" strokeOpacity={0.16} /><XAxis dataKey="day" tickFormatter={(x: string) => x.slice(5)} {...axis} /><YAxis width={44} {...axis} />
              <Tooltip {...tip} cursor={{ fill: 'hsl(var(--muted))', opacity: 0.4 }} />
              <Bar dataKey="voice" name="AI voice" stackId="m" fill="hsl(var(--accent))" />
              <Bar dataKey="ivr" name="IVR" stackId="m" fill="hsl(var(--accent-2))" fillOpacity={0.55} radius={[3, 3, 0, 0]} />
            </BarChart></ResponsiveContainer></div>
          ) : <p className="py-16 text-center text-sm text-soft">Nothing used yet.</p>}
        </Card>
      </div>

      <Title title="Your active prices" text="What you pay, what your customers pay, and what you keep on every minute." action={<Button variant="secondary" onClick={() => go('setup')}>Change customer prices</Button>} />
      <div className="-mt-2 grid gap-4 2xl:grid-cols-2">
        {(['voice', 'ivr'] as const).map((k) => <Pricing key={k} kind={k} pay={d.pay[k]} charge={d.charge[k]} />)}
      </div>

      <div className="grid gap-4 xl:grid-cols-2">
        <Card className="overflow-x-auto p-0">
          <div className="p-5 pb-3"><Title title="Product by product" text={`Last ${days} days.`} /></div>
          <table className="w-full text-sm"><thead className="border-y bg-muted/30"><tr>{['Product', 'Calls', 'Minutes', 'Billed', 'Cost', 'You keep'].map((h) => <th key={h} className={TH}>{h}</th>)}</tr></thead>
            <tbody>{d.by_product.map((p) => (
              <tr key={p.product} className="border-b last:border-0"><td className="px-4 py-3 font-medium">{PRODUCT[p.product].label}</td><td className="num px-4 py-3">{count(p.calls)}</td><td className="num px-4 py-3">{p.minutes}</td><td className="num px-4 py-3">{rupees(p.revenue)}</td><td className="num px-4 py-3 text-soft">{rupees(p.cost)}</td><td className="num px-4 py-3 font-semibold">{rupees(p.margin)}</td></tr>
            ))}</tbody></table>
          <p className="border-t px-5 py-3 text-xs text-soft">Your own team's calls in the same period: <b className="num text-ink">{d.own.minutes} min</b>, {rupees(d.own.value)}. See <Link to="/billing" className="text-accent underline">Billing & Usage</Link>.</p>
        </Card>
        <Card className="overflow-x-auto p-0">
          <div className="p-5 pb-3"><Title title="Top customers" text={`By what they were billed in the last ${days} days.`} action={<Button size="sm" variant="secondary" onClick={() => go('customers')}>See all</Button>} /></div>
          {d.top.length ? (
            <table className="w-full text-sm"><thead className="border-y bg-muted/30"><tr>{['Customer', 'Minutes', 'Billed', 'You keep', 'Wallet'].map((h) => <th key={h} className={TH}>{h}</th>)}</tr></thead>
              <tbody>{d.top.map((c) => (
                <tr key={c.id} className="border-b last:border-0"><td className="px-4 py-3 font-medium">{c.name}{c.paused && <span className="ml-2 text-xs font-normal text-bad">paused</span>}</td><td className="num px-4 py-3">{c.minutes}</td><td className="num px-4 py-3">{rupees(c.revenue)}</td><td className="num px-4 py-3 font-semibold">{rupees(c.margin)}</td><td className={cn('num px-4 py-3', c.balance <= 0 && 'text-warn')}>{rupees(c.balance)}</td></tr>
              ))}</tbody></table>
          ) : <p className="border-t px-5 py-12 text-center text-sm text-soft">No customers yet. Share your web address and they will show up here.</p>}
        </Card>
      </div>
    </div>
  )
}
