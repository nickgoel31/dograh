import * as React from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Megaphone, Plus } from '@/components/icons'
import { Button, Card, Dialog, Field, Input, Select } from '@/components/ui'
import { EmptyState, PageHeader, StatusBadge, TableSkeleton } from '@/components/shared'
import { http } from '@/lib/api/http'
import { ivrApi, ivrCampaigns, type IvrEstimate } from '@/lib/api/ivr'
import { money } from '@/lib/utils'
import { useUI } from '@/store/ui'
import { DateTimePicker, TimePicker } from '@/components/DateTimePicker'

const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
type Check = { valid: number; duplicates: number; invalid: { row: number; reason: string }[] }

/** Campaigns for phone menus: ring a list of people and play them a menu. */
export function IvrCampaignsPage() {
  const mode = useUI((s) => s.mode)
  const qc = useQueryClient()
  const { data, isPending } = useQuery({ queryKey: ['ivr-campaigns', mode], queryFn: ivrCampaigns.list, refetchInterval: 5000 })
  const [open, setOpen] = React.useState(false)
  const refresh = () => qc.invalidateQueries({ queryKey: ['ivr-campaigns'] })
  const act = async (id: string, a: 'start' | 'pause' | 'resume') => { try { await ivrCampaigns.act(id, a); refresh() } catch (e) { say(e) } }
  const download = async (id: string, name: string) => {
    try { const b = await ivrCampaigns.results(id); const u = URL.createObjectURL(b); const a = document.createElement('a'); a.href = u; a.download = `${name.replace(/[^\w-]+/g, '-')}-results.csv`; a.click(); setTimeout(() => URL.revokeObjectURL(u), 3000) } catch (e) { say(e) }
  }
  const remove = async (id: string) => { if (!window.confirm('Delete this campaign and its results?')) return; try { await ivrCampaigns.remove(id); refresh() } catch (e) { say(e) } }
  return (
    <>
      <PageHeader title="Campaigns" subtitle="Ring a list of people and play them one of your phone menus."
        actions={<Button variant="primary" onClick={() => setOpen(true)} disabled={mode === 'test'} title={mode === 'test' ? 'Campaigns call real people: switch to Live' : undefined}><Plus size={16} />New campaign</Button>} />
      {mode === 'test' && <Card className="mb-4 border-warn/40 bg-warn/10 p-4 text-sm text-warn">Campaigns call real people, so they only run in Live mode.</Card>}
      {isPending ? <TableSkeleton rows={3} /> : !data?.length ? <EmptyState emoji="📣" title="No campaigns yet" text="Upload a list of phone numbers, choose a menu, and we ring everyone for you." /> : (
        <div className="space-y-3">{data.map((c) => { const pct = c.total ? Math.round((100 * (c.total - c.waiting)) / c.total) : 0; return (
          <Card key={c.id} className="p-5">
            <div className="flex flex-wrap items-center gap-3"><Megaphone size={18} className="text-accent" />
              <div className="min-w-0 flex-1"><div className="font-medium">{c.name}</div><div className="text-xs text-soft">Menu: {c.ivr_name}{c.number ? ` · from ${c.number}` : ''}{c.status === 'scheduled' && c.start_at ? ` · starts ${new Date(c.start_at).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })}` : ''}</div></div>
              <StatusBadge status={c.status as never} />
              {c.status === 'scheduled' && <Button size="sm" variant="primary" onClick={() => act(c.id, 'start')}>Start</Button>}
              {c.status === 'running' && <Button size="sm" onClick={() => act(c.id, 'pause')}>Pause</Button>}
              {c.status === 'paused' && <Button size="sm" variant="primary" onClick={() => act(c.id, 'resume')}>Resume</Button>}
              <Button size="sm" variant="ghost" onClick={() => download(c.id, c.name)}>Results (CSV)</Button>
              {c.status !== 'running' && <Button size="sm" variant="ghost" className="text-bad" onClick={() => remove(c.id)}>Delete</Button>}
            </div>
            <div className="mt-3 h-2 overflow-hidden rounded-full bg-muted"><div className="h-full bg-accent" style={{ width: `${pct}%` }} /></div>
            <div className="mt-3 grid grid-cols-3 gap-2 text-center text-sm sm:grid-cols-5">{[['People', c.total], ['Rung', c.dialed], ['Picked up', c.answered], ['Not answered', c.no_answer], ['Waiting', c.waiting]].map(([l, v]) => <div key={String(l)}><div className="num text-lg font-semibold">{v}</div><div className="text-xs text-soft">{l}</div></div>)}</div>
          </Card>) })}</div>)}
      <NewCampaign open={open} onClose={() => setOpen(false)} onCreated={refresh} />
    </>
  )
}

function NewCampaign({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: () => void }) {
  const menus = useQuery({ queryKey: ['ivrs'], queryFn: ivrApi.list, enabled: open })
  const nums = useQuery({ queryKey: ['numbers', 'live'], queryFn: () => http<{ id: string; number: string; shared?: boolean; sandbox?: boolean }[]>('/numbers'), enabled: open })
  const live = (menus.data ?? []).filter((m) => m.status === 'live')
  const own = (nums.data ?? []).filter((n) => !n.sandbox) // includes a main account's numbers lent to a sub-account
  const [name, setName] = React.useState(''); const [menu, setMenu] = React.useState(''); const [num, setNum] = React.useState('')
  const [csv, setCsv] = React.useState(''); const [check, setCheck] = React.useState<Check | null>(null)
  const [days, setDays] = React.useState([true, true, true, true, true, false, false]); const [start, setStart] = React.useState('10:00'); const [end, setEnd] = React.useState('18:00'); const [tz, setTz] = React.useState('Asia/Kolkata')
  const [startAt, setStartAt] = React.useState(''); const [est, setEst] = React.useState<IvrEstimate | null>(null)
  const [tries, setTries] = React.useState(2); const [wait, setWait] = React.useState(30)
  const [consent, setConsent] = React.useState(false); const [dnc, setDnc] = React.useState(false); const [busy, setBusy] = React.useState(false)
  const pick = async (f: File | null) => {
    if (!f) return
    const text = await f.text(); setCsv(text); setCheck(null)
    try { setCheck(await http<Check>('/campaigns/contacts/check', { method: 'POST', json: { csv_text: text } })) } catch (e) { say(e) }
  }
  const chosen = menu || live[0]?.id || ''
  React.useEffect(() => { setEst(null); if (!chosen || !check || check.valid < 1) return; ivrCampaigns.estimate(chosen, check.valid).then(setEst).catch(() => undefined) }, [chosen, check])
  const ready = !!(name.trim() && chosen && check && check.valid > 0 && consent && dnc && days.some(Boolean))
  const create = async () => {
    setBusy(true)
    try {
      await ivrCampaigns.create({ name, ivr_id: chosen, number_id: num || null, csv_text: csv, start_at: startAt || null, timezone: tz, slots: days.flatMap((on, i) => (on ? [{ day_of_week: i, start_time: start, end_time: end }] : [])),
        max_retries: tries, retry_delay_minutes: wait, consent_confirmed: consent, dnc_checked: dnc })
      toast.success('Campaign created. Press Start when you’re ready.'); onCreated(); onClose()
    } catch (e) { say(e) } finally { setBusy(false) }
  }
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()} wide title="New campaign" description="Choose a menu and a number to call from, upload your list, and pick when to call.">
      <div className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Campaign name"><Input value={name} onChange={(e) => setName(e.target.value)} /></Field>
          <Field label="Menu to play"><Select value={chosen} onChange={(e) => setMenu(e.target.value)}>{live.length === 0 && <option value="">No live menus yet</option>}{live.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</Select></Field>
        </div>
        <Field label="Call from"><Select value={num} onChange={(e) => setNum(e.target.value)}><option value="">Automatic: the menu’s outgoing number</option>{own.map((n) => <option key={n.id} value={n.id}>{n.number}</option>)}</Select>
          <p className="mt-1 text-xs text-soft">Any of your numbers works, even one that answers a different menu or agent. Calls out never change what a number answers.</p></Field>
        <Field label="Contacts (CSV with a phone column; other columns like name can be used in the menu as {{name}})"><input type="file" accept=".csv,text/csv" onChange={(e) => pick(e.target.files?.[0] ?? null)} className="w-full rounded-xl border border-dashed p-4 text-sm" /></Field>
        {check && <div className="rounded-lg bg-muted p-3 text-sm"><b>{check.valid}</b> numbers ready · {check.duplicates} duplicates removed · <span className={check.invalid.length ? 'text-warn' : ''}>{check.invalid.length} can’t be used</span>
          {check.invalid.slice(0, 3).map((r) => <div key={r.row} className="text-xs text-soft">Row {r.row}: {r.reason}</div>)}</div>}
        <div><div className="mb-2 text-[13px] font-medium">When to call (contacts’ local time, between 09:00 and 21:00)</div>
          <div className="flex flex-wrap gap-2">{DAYS.map((d, i) => <button key={d} type="button" aria-pressed={days[i]} onClick={() => setDays(days.map((x, j) => (j === i ? !x : x)))} className={`rounded-md border px-2.5 py-1 text-sm ${days[i] ? 'border-accent bg-accent-soft text-accent' : 'text-soft'}`}>{d}</button>)}</div>
          <div className="mt-2 grid grid-cols-3 gap-2"><TimePicker value={start} onChange={(v) => setStart(v)} aria-label="From" /><TimePicker value={end} onChange={(v) => setEnd(v)} aria-label="Until" />
            <Select value={tz} onChange={(e) => setTz(e.target.value)}>{['Asia/Kolkata', 'UTC', 'Europe/London', 'America/New_York', 'Asia/Dubai', 'Asia/Singapore'].map((z) => <option key={z}>{z}</option>)}</Select></div></div>
        <Field label="Start"><DateTimePicker value={startAt} onChange={(v) => setStartAt(v)} /><p className="mt-1 text-xs text-soft">{startAt ? `Starts by itself at this time (${tz}), inside your calling hours.` : 'Leave empty to press Start yourself.'}</p></Field>
        <div className="grid grid-cols-2 gap-2 rounded-lg border p-3">
          <Field label="If nobody answers, try again"><Select value={tries} onChange={(e) => setTries(Number(e.target.value))}>{[0, 1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n === 0 ? 'Do not retry' : n === 1 ? '1 more time' : `${n} more times`}</option>)}</Select></Field>
          <Field label="Wait between tries"><Select value={wait} disabled={tries === 0} onChange={(e) => setWait(Number(e.target.value))}>{[[5, '5 minutes'], [15, '15 minutes'], [30, '30 minutes'], [60, '1 hour'], [120, '2 hours'], [240, '4 hours']].map(([m, l]) => <option key={m} value={m}>{l}</option>)}</Select></Field>
        </div>
        <div className="space-y-2 rounded-lg border p-3 text-sm">
          <label className="flex items-start gap-2"><input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} className="mt-1" />I confirm the people on this list agreed to be called.</label>
          <label className="flex items-start gap-2"><input type="checkbox" checked={dnc} onChange={(e) => setDnc(e.target.checked)} className="mt-1" />I’ve checked this list against the Do-Not-Call register. <span className="text-xs text-soft">(We keep a record of this.)</span></label></div>
        {est && <div className="rounded-lg bg-muted p-3 text-sm">{est.expected != null ? <>About <b className="num">{money(est.expected)}</b> for {est.people.toLocaleString()} people, at most <b className="num">{money(est.most ?? 0)}</b> if everyone picks up.</> : <>About {Math.round(est.people * est.pickup_rate).toLocaleString()} of {est.people.toLocaleString()} people are expected to pick up.</>}
          <div className="mt-1 text-xs text-soft">Based on {Math.round(est.pickup_rate * 100)}% picking up and {est.avg_seconds} seconds per call ({est.basis}). Calls nobody answers cost nothing.</div></div>}
        <p className="text-xs text-soft">Calls are billed like any menu call, for the time the person stays on the line.</p>
        <Button variant="primary" className="w-full" disabled={!ready || busy} onClick={create}>{busy ? 'Creating…' : 'Create campaign'}</Button>
      </div>
    </Dialog>
  )
}
