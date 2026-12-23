/** Real Developers, Team & Settings and Help. Demo versions stay in Developers.tsx and SettingsHelp.tsx for mock mode. */
import { useBrandIdentity } from '@/components/SiteBrand'
import { AccountSettings } from '@/pages/Account'
import { McpAccess } from '@/components/McpAccess'
import { WebsiteEmbed } from '@/components/WebsiteEmbed'
import { NetworkSecurity } from '@/components/NetworkSecurity'
import * as React from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import type { LucideIcon } from '@/components/icons'
import { AlertTriangle, BarChart3, BookOpen, ChevronRight, CheckCircle2, Code2, CreditCard, LifeBuoy, Megaphone, Mic2, Phone, Plus, Rocket, Search, Send, ShieldCheck, Trash2, Users } from '@/components/icons'
import { toast } from 'sonner'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Chip, Dialog, Field, Input, Select, Switch, Tab, TabPanel, Tabs, TabsList, Textarea } from '@/components/ui'
import { CodeBlock, ConfirmDialog, CopyButton, PageHeader, Row, TableSkeleton } from '@/components/shared'
import { platformApi as P, type Article, type Hook } from '@/lib/api/platform'
import { API_URL, BASE } from '@/lib/api/env'
import { useMe } from '@/lib/useMe'
import { useAllowedProducts, useEnabledProducts, useSaveProducts } from '@/lib/useProducts'
import { PLATFORMS, companyLabel } from '@/layout/Shell'
import { CHAT_LIVE } from '@/config/features'
import { useData } from '@/store/data'
import { useUI } from '@/store/ui'
import { BRAND } from '@/config/brand'
import { cn } from '@/lib/utils'

const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const apiBase = () => (API_URL.startsWith('http') ? API_URL : `${window.location.origin}${API_URL}`).replace(/\/product\/?$/, '')
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : '—')
const can = (perms: string[] | undefined, p: string) => !!perms?.includes(p)

/* ---------------- Developers ---------------- */
function Hooks() {
  const qc = useQueryClient()
  const hooks = useQuery({ queryKey: ['hooks'], queryFn: P.hooks })
  const events = useQuery({ queryKey: ['hook-events'], queryFn: P.events })
  const [open, setOpen] = React.useState(false)
  const [url, setUrl] = React.useState('')
  const [evs, setEvs] = React.useState<string[]>(['call.started', 'call.ended'])
  const [secret, setSecret] = React.useState<Hook | null>(null)
  const [sel, setSel] = React.useState<Hook | null>(null)
  const [del, setDel] = React.useState<Hook | null>(null)
  const refresh = () => { qc.invalidateQueries({ queryKey: ['hooks'] }); qc.invalidateQueries({ queryKey: ['deliveries'] }) }
  const add = useMutation({ mutationFn: () => P.createHook(url, evs), onSuccess: (h) => { setOpen(false); setUrl(''); setSecret(h); refresh() }, onError: say })
  const deliveries = useQuery({ queryKey: ['deliveries', sel?.id], queryFn: () => P.deliveries(sel!.id), enabled: !!sel })
  const test = useMutation({ mutationFn: (id: string) => P.testHook(id), onSuccess: (d) => { d.status === 'ok' ? toast.success('Test message delivered') : toast.error(d.error ?? 'Your server did not accept the test message'); refresh() }, onError: say })
  const resend = useMutation({ mutationFn: (id: string) => P.resend(id), onSuccess: (d) => { d.status === 'ok' ? toast.success('Sent again') : toast.error(d.error ?? 'Still failing'); refresh() }, onError: say })
  const check = useMutation({ mutationFn: P.sendNow, onSuccess: (r) => { toast.success(r.queued || r.sent ? `${r.queued} new, ${r.sent} sent` : 'Nothing new to send'); refresh() }, onError: say })
  const header = events.data?.signature_header
  return (
    <>
      <Card className="p-6">
        <Row><div><h3 className="font-semibold">Webhooks</h3><p className="text-[13px] text-soft">We send a signed message to your web address when something happens.</p></div>
          <div className="flex gap-2"><Button size="sm" onClick={() => check.mutate()} disabled={check.isPending}>Check for new events</Button><Button variant="primary" size="sm" onClick={() => setOpen(true)}><Plus size={14} />Add webhook</Button></div></Row>
        <div className="mt-4 space-y-2">
          {hooks.isPending ? <TableSkeleton rows={2} /> : hooks.data?.length === 0 ? <p className="text-sm text-soft">No webhooks yet.</p> : hooks.data?.map((h) => (
            <div key={h.id} className="flex flex-wrap items-center gap-3 rounded-lg border p-3">
              <code className="min-w-0 flex-1 truncate text-sm">{h.url}</code>
              {h.failing && <Badge tone="red"><AlertTriangle size={12} />Failing</Badge>}
              <span className="text-xs text-soft">{h.events.join(', ')}</span>
              <Button size="sm" variant="ghost" onClick={() => test.mutate(h.id)}><Send size={13} />Send test</Button>
              <Button size="sm" variant="ghost" onClick={() => setSel(h)}>Deliveries</Button>
              <Button size="sm" variant="ghost" aria-label="Delete webhook" onClick={() => setDel(h)}><Trash2 size={14} /></Button>
            </div>))}
        </div>
        {header && <p className="mt-4 text-xs text-soft">Each message carries a <code>{header}</code> header: <code>t=&lt;time&gt;,v1=&lt;HMAC-SHA256 of "time.body" using your signing secret&gt;</code>. Failed messages are retried for about 15 hours.</p>}
      </Card>
      <Dialog open={open} onOpenChange={setOpen} title="Add a webhook">
        <Field label="Web address" hint="Must start with https://"><Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://example.com/hooks/voice" /></Field>
        <div className="mb-2 mt-4 text-[13px] font-medium">Tell me when…</div>
        <div className="flex flex-wrap gap-2">{events.data?.events.map((e) => (
          <span key={e.name} title={e.note ?? undefined} className={e.available ? '' : 'opacity-50'}>
            <Chip active={evs.includes(e.name)} onClick={() => e.available && setEvs(evs.includes(e.name) ? evs.filter((x) => x !== e.name) : [...evs, e.name])}>{e.name}{e.available ? '' : ' (soon)'}</Chip></span>))}</div>
        <Button variant="primary" className="mt-5 w-full" disabled={!url || !evs.length || add.isPending} onClick={() => add.mutate()}>Add webhook</Button>
      </Dialog>
      <Dialog open={!!secret} onOpenChange={(o) => !o && setSecret(null)} title="Your signing secret" description="Copy it now. For safety we only show it once.">
        <CodeBlock code={secret?.secret ?? ''} /><div className="mt-3 flex justify-end"><CopyButton text={secret?.secret ?? ''} /></div>
      </Dialog>
      <Dialog open={!!sel} onOpenChange={(o) => !o && setSel(null)} side title="Deliveries" description={sel?.url}>
        {deliveries.isPending ? <TableSkeleton rows={4} /> : deliveries.data?.length === 0 ? <p className="text-sm text-soft">Nothing sent yet.</p> : (
          <table className="w-full text-sm"><tbody>{deliveries.data?.map((d) => (
            <tr key={d.id} className="border-b last:border-0"><td className="py-2 font-mono text-xs">{d.event}</td><td><Badge tone={d.status === 'ok' ? 'green' : d.status === 'failed' ? 'red' : 'orange'}>{d.status}</Badge></td>
              <td className="text-xs text-soft">{d.error ?? (d.response_code ? `HTTP ${d.response_code}` : '')}{d.status === 'pending' && d.next_attempt ? ` · retry ${when(d.next_attempt)}` : ''}</td>
              <td className="text-right"><Button size="sm" variant="ghost" onClick={() => resend.mutate(d.id)}>Resend</Button></td></tr>))}</tbody></table>)}
      </Dialog>
      <ConfirmDialog open={!!del} onOpenChange={(o) => !o && setDel(null)} title="Delete this webhook?" text="We stop sending messages to this address." confirm="Delete" danger
        onConfirm={() => del && P.deleteHook(del.id).then(() => { toast.success('Deleted'); refresh() }).catch(say)} />
    </>
  )
}

export function DevelopersReal() {
  const qc = useQueryClient()
  const mode = useUI((s) => s.mode)
  const perms = useMe().data?.permissions
  const agents = useData((s) => s.agents)
  const keys = useQuery({ queryKey: ['keys', mode], queryFn: P.keys, enabled: can(perms, 'api_keys.manage') })
  const logs = useQuery({ queryKey: ['api-logs', mode], queryFn: P.logs, enabled: can(perms, 'api_keys.manage') })
  const [name, setName] = React.useState('')
  const [made, setMade] = React.useState<string | null>(null)
  const [ask, setAsk] = React.useState<string | null>(null)
  const [lang, setLang] = React.useState('curl')
  const [agent, setAgent] = React.useState('')
  const [wmode, setWmode] = React.useState('voice')
  const create = useMutation({ mutationFn: () => P.createKey(name || 'My key'), onSuccess: (k) => { setMade(k.key); setName(''); qc.invalidateQueries({ queryKey: ['keys'] }) }, onError: say })
  const live = agents.filter((a) => a.status === 'live')
  const base = apiBase()
  const sample = '<YOUR_KEY>'
  const snippets: Record<string, string> = {
    curl: `curl ${base}/public/calls \\\n  -H "Authorization: Bearer ${sample}"`,
    node: `const res = await fetch('${base}/public/calls', {\n  headers: { Authorization: 'Bearer ${sample}' },\n})\nconsole.log(await res.json())`,
    python: `import requests\n\nr = requests.get('${base}/public/calls', headers={'Authorization': 'Bearer ${sample}'})\nprint(r.json())`,
  }
  const embed = `<script src="${base}/public/widget.js"\n  data-app="${window.location.origin}${BASE}"\n  data-agent="${agent || live[0]?.id || 'AGENT_ID'}"\n  data-mode="${wmode}" async></script>`
  if (!can(perms, 'api_keys.manage')) return (<><PageHeader title="Developers" subtitle="Connect your own apps." /><Card className="p-8 text-center text-soft">Ask a workspace owner to give you the Developer role to use this page.</Card></>)
  return (
    <>
      <PageHeader title="Developers" subtitle={`Connect your own apps. You're looking at ${mode === 'test' ? 'Test' : 'Live'} data.`} />
      <McpAccess />
      <Card className="mb-6 flex flex-wrap items-center gap-3 p-5"><div className="min-w-0 flex-1"><h3 className="font-semibold">API reference and client libraries</h3><p className="text-[13px] text-soft">Every endpoint with copy-ready examples, webhook signing, and one-file Python and TypeScript clients. Use an <code>sk_test_</code> key to try things safely.</p></div>
        <a href={`${BASE}/api-reference`} target="_blank" rel="noreferrer"><Button variant="primary">Open the API reference</Button></a>
        <a href={`${API_URL}/public/sdk/python`} download="swarvo.py"><Button>Python client</Button></a><a href={`${API_URL}/public/sdk/typescript`} download="swarvo.ts"><Button>TypeScript client</Button></a></Card>
      <Card className="mb-6 p-6"><h3 className="font-semibold">Read your calls from your own software</h3>
        <p className="mt-1 text-[13px] text-soft">Available: <code>GET /public/me</code>, <code>/public/agents</code>, <code>/public/calls</code> and <code>/public/calls/&#123;id&#125;</code>. Starting calls from the API is not available yet.</p>
        <Tabs value={lang} onValueChange={setLang} className="mt-4"><TabsList>{[['curl', 'cURL'], ['node', 'Node'], ['python', 'Python']].map(([v, l]) => <Tab key={v} value={v}>{l}</Tab>)}</TabsList>
          {Object.entries(snippets).map(([v, code]) => <TabPanel key={v} value={v}><CodeBlock code={code} /></TabPanel>)}</Tabs></Card>
      <Card className="mb-6 p-6">
        <Row><h3 className="font-semibold">API keys</h3><div className="flex gap-2"><Input className="w-48" value={name} onChange={(e) => setName(e.target.value)} placeholder="Name, e.g. My server" aria-label="Key name" /><Button variant="primary" onClick={() => create.mutate()} disabled={create.isPending}><Plus size={14} />Create key</Button></div></Row>
        <p className="mt-1 text-[13px] text-soft">{mode === 'test' ? 'Test keys (sk_test_…) see your practice calls.' : 'Live keys (sk_live_…) see your real calls.'} A key is shown once when you create it.</p>
        <div className="mt-4 space-y-2">{keys.isPending ? <TableSkeleton rows={2} /> : keys.data?.length === 0 ? <p className="text-sm text-soft">No keys yet.</p> : keys.data?.map((k) => (
          <div key={k.id} className="flex flex-wrap items-center gap-3 rounded-lg border p-3"><Badge tone={k.environment === 'live' ? 'green' : 'orange'}>{k.environment}</Badge><span className="font-medium">{k.name}</span><code className="flex-1 text-sm text-soft">{k.hint}</code>
            <span className="text-xs text-soft">Last used {when(k.last_used)}</span><Button size="sm" variant="ghost" onClick={() => setAsk(k.id)}>Revoke</Button></div>))}</div>
      </Card>
      <Tabs defaultValue="hooks"><TabsList><Tab value="hooks">Webhooks</Tab><Tab value="logs">Request log</Tab><Tab value="widget">Website button</Tab></TabsList>
        <TabPanel value="hooks"><Hooks /></TabPanel>
        <TabPanel value="logs"><Card className="overflow-hidden">{logs.isPending ? <TableSkeleton rows={5} /> : logs.data?.length === 0 ? <p className="p-6 text-sm text-soft">No requests yet.</p> : <table className="w-full text-sm"><tbody>{logs.data?.map((l, i) => (
          <tr key={i} className="border-b last:border-0"><td className="px-5 py-3"><Badge>{l.method}</Badge></td><td className="font-mono text-xs">{l.path}</td><td><Badge tone={l.status < 300 ? 'green' : 'red'}>{l.status}</Badge></td><td className="num text-soft">{l.ms} ms</td><td className="text-xs text-soft">{l.key}</td><td className="px-5 text-right text-soft">{when(l.time)}</td></tr>))}</tbody></table>}</Card></TabPanel>
        <TabPanel value="widget"><Card className="p-6"><h3 className="font-semibold">Add a talk button to your website</h3>
          <p className="mb-3 mt-1 text-[13px] text-soft">Visitors talk to a Live agent from their browser and calls use your Live balance. Add your website under Settings → Privacy first. Only agents that are live work here.</p>
          <Field label="Agent" className="mb-3 max-w-xs"><Select value={agent} onChange={(e) => setAgent(e.target.value)}>{live.length === 0 && <option value="">No live agents yet</option>}{live.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</Select></Field>
          <Field label="Style" className="mb-3 max-w-xs"><Select value={wmode} onChange={(e) => setWmode(e.target.value)}><option value="voice">Talk button (voice)</option><option value="chat">Chat bubble (text)</option></Select></Field>
          <CodeBlock code={embed} /></Card><WebsiteEmbed agentId={agent || live[0]?.id || ''} /></TabPanel></Tabs>
      <Dialog open={!!made} onOpenChange={(o) => !o && setMade(null)} title="Your new key" description="Copy it now. For safety we only show it once."><CodeBlock code={made ?? ''} /><div className="mt-3 flex justify-end"><CopyButton text={made ?? ''} /></div></Dialog>
      <ConfirmDialog open={!!ask} onOpenChange={(o) => !o && setAsk(null)} title="Revoke this key?" text="Apps using it stop working right away." confirm="Revoke" danger
        onConfirm={() => ask && P.revokeKey(ask).then(() => { toast.success('Key revoked'); qc.invalidateQueries({ queryKey: ['keys'] }) }).catch(say)} />
    </>
  )
}

/* ---------------- Team & Settings ---------------- */
const ROLES = ['admin', 'developer', 'viewer']
const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

function Privacy({ canEdit, isOwner }: { canEdit: boolean; isOwner: boolean }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['privacy'], queryFn: P.settings })
  const [f, setF] = React.useState<{ record_calls: boolean; redact_pii: boolean; retention_days: string; consent: string; origins: string; emails: string; sms: string; wa: string; pay: string; brandName: string; brandColor: string; logo: string } | null>(null)
  React.useEffect(() => { if (q.data) setF({ sms: q.data.sms_after_call ?? '', wa: q.data.whatsapp_after_call ?? '', pay: q.data.payment_link ?? '', brandName: q.data.brand_name ?? '', brandColor: q.data.brand_color ?? '', logo: q.data.logo_url ?? '', emails: q.data.summary_emails.join(String.fromCharCode(10)), record_calls: q.data.record_calls, redact_pii: q.data.redact_pii, retention_days: q.data.retention_days ? String(q.data.retention_days) : '', consent: q.data.consent_announcement ?? '', origins: q.data.widget_origins.join('\n') }) }, [q.data])
  const save = useMutation({
    mutationFn: () => P.saveSettings({ sms_after_call: f!.sms || null, whatsapp_after_call: f!.wa || null, payment_link: f!.pay || null, brand_name: f!.brandName || null, brand_color: f!.brandColor || null, logo_url: f!.logo || null, summary_emails: f!.emails.split(new RegExp("[,; " + String.fromCharCode(10) + "]+")).map((x) => x.trim()).filter(Boolean), record_calls: f!.record_calls, redact_pii: f!.redact_pii, retention_days: f!.retention_days ? Number(f!.retention_days) : null, consent_announcement: f!.consent || null, widget_origins: f!.origins.split('\n').map((x) => x.trim()).filter(Boolean) }),
    onSuccess: () => { toast.success('Saved'); qc.invalidateQueries({ queryKey: ['privacy'] }) }, onError: say,
  })
  const [purge, setPurge] = React.useState(false)
  if (!f) return <TableSkeleton rows={4} />
  const set = (p: Partial<typeof f>) => setF({ ...f, ...p })
  return (
    <Card className="space-y-5 p-6">
      <Row><div><div className="font-medium">Show recordings</div><div className="text-[13px] text-soft">Turn off to stop offering audio playback.</div></div><Switch checked={f.record_calls} onChange={(v) => set({ record_calls: v })} label="Show recordings" /></Row>
      <Row><div><div className="font-medium">Hide personal details</div><div className="text-[13px] text-soft">Masks phone numbers, emails and card numbers in transcripts and call lists.</div></div><Switch checked={f.redact_pii} onChange={(v) => set({ redact_pii: v })} label="Hide personal details" /></Row>
      <Field label="Keep recordings and transcripts for (days)" hint="Leave empty to keep them."><Input className="w-40" type="number" min={1} value={f.retention_days} onChange={(e) => set({ retention_days: e.target.value })} /></Field>
      <Field label="What callers hear first on Live calls" hint="Added to the greeting the next time each agent goes live."><Textarea value={f.consent} onChange={(e) => set({ consent: e.target.value })} placeholder="This call may be recorded to help us serve you better." /></Field>
      <Field label="Text callers after every call" hint="Sent from your number. In India the wording must be registered with your carrier (DLT). Leave empty to turn off."><Textarea value={f.sms} onChange={(e) => set({ sms: e.target.value })} placeholder="Thanks for calling! Reply here if you need anything." /></Field>
      <div className="rounded-xl border p-4"><div className="text-sm font-semibold">WhatsApp after every call</div><p className="mb-3 text-xs text-soft">Sent from our WhatsApp number to each caller. Use {'{name}'}, {'{business}'} and {'{payment_link}'} in the words. Only turn this on if callers are told on the call that they will get a message. Leave empty to turn off.</p>
        <Field label="Message"><Textarea value={f.wa} onChange={(e) => set({ wa: e.target.value })} placeholder="Thanks for calling {business}! You can pay here: {payment_link}" /></Field>
        <div className="mt-3"><Field label="Your payment link" hint="A page you already have, like a Razorpay payment page. Must start with https://"><Input value={f.pay} onChange={(e) => set({ pay: e.target.value })} placeholder="https://rzp.io/l/your-shop" /></Field></div></div>
      <div className="rounded-xl border p-4"><div className="text-sm font-semibold">Your own brand</div><p className="mb-3 text-xs text-soft">Shown in the app for you, your team and any sub-accounts.</p>
        <div className="grid gap-3 sm:grid-cols-3"><Field label="Name"><Input value={f.brandName} onChange={(e) => set({ brandName: e.target.value })} placeholder="Acme Voice" /></Field>
          <Field label="Colour"><div className="flex items-center gap-2"><input type="color" aria-label="Brand colour" className="h-10 w-12 cursor-pointer rounded-lg border bg-surface p-1" value={f.brandColor || '#0b5c4c'} onChange={(e) => set({ brandColor: e.target.value })} /><Input value={f.brandColor} onChange={(e) => set({ brandColor: e.target.value })} placeholder="#0b5c4c" /></div></Field>
          <Field label="Logo address"><Input value={f.logo} onChange={(e) => set({ logo: e.target.value })} placeholder="https://…/logo.png" /></Field></div></div>
      <Field label="Email me a summary after every call" hint="Up to 5 addresses, one per line. Needs email to be set up."><Textarea value={f.emails} onChange={(e) => set({ emails: e.target.value })} placeholder="you@yourbusiness.com" /></Field>
      <Field label="Websites allowed to show your call button" hint="One per line, like https://example.com"><Textarea value={f.origins} onChange={(e) => set({ origins: e.target.value })} /></Field>
      {q.data?.notes?.map((n) => <p key={n} className="text-xs text-soft">{n}</p>)}
      <div className="flex gap-2"><Button variant="primary" disabled={!canEdit || save.isPending} onClick={() => save.mutate()}>Save</Button>
        {isOwner && <Button onClick={() => setPurge(true)}>Clear old data now</Button>}</div>
      <ConfirmDialog open={purge} onOpenChange={setPurge} title="Clear old recordings and transcripts?" text="Anything older than your retention period is removed for good." confirm="Clear now" danger
        onConfirm={() => P.purge().then((r) => toast.success(`${r.cleared} calls cleared`)).catch(say)} />
    </Card>
  )
}

function Security() {
  const qc = useQueryClient()
  const st = useQuery({ queryKey: ['2fa'], queryFn: P.twoFa })
  const [setup, setSetup] = React.useState<{ secret: string; uri: string } | null>(null)
  const [code, setCode] = React.useState('')
  const done = () => { setSetup(null); setCode(''); qc.invalidateQueries({ queryKey: ['2fa'] }) }
  const on = useMutation({ mutationFn: () => P.twoFaEnable(code), onSuccess: () => { toast.success('Two-step sign-in is on'); done() }, onError: say })
  const off = useMutation({ mutationFn: () => P.twoFaDisable(code), onSuccess: () => { toast.success('Two-step sign-in is off'); done() }, onError: say })
  return (
    <Card className="space-y-5 p-6">
      <Row><div><div className="font-medium">Two-step sign-in</div><div className="text-[13px] text-soft">Ask for a 6-digit code from an authenticator app when you sign in.</div></div>
        {st.data?.enabled ? <Badge tone="green">On</Badge> : !setup && <Button size="sm" onClick={() => P.twoFaSetup().then(setSetup).catch(say)}>Turn on</Button>}</Row>
      {setup && !st.data?.enabled && (<div className="space-y-3 rounded-lg border p-4">
        <p className="text-sm">In your authenticator app choose "enter a setup key" and type this key:</p><CodeBlock code={setup.secret} />
        <Field label="Then enter the 6-digit code it shows"><Input className="w-40" inputMode="numeric" maxLength={8} value={code} onChange={(e) => setCode(e.target.value)} /></Field>
        <Button variant="primary" disabled={code.length < 6 || on.isPending} onClick={() => on.mutate()}>Confirm and turn on</Button></div>)}
      {st.data?.enabled && (<div className="flex items-end gap-2"><Field label="To turn it off, enter a current code"><Input className="w-40" inputMode="numeric" maxLength={8} value={code} onChange={(e) => setCode(e.target.value)} /></Field><Button disabled={code.length < 6 || off.isPending} onClick={() => off.mutate()}>Turn off</Button></div>)}
      <NetworkSecurity canEdit />
    </Card>
  )
}

/** Which products show in the sidebar. Turning one on later is one switch here. */
function ProductChoices() {
  const allowed = useAllowedProducts()
  const enabled = useEnabledProducts()
  const save = useSaveProducts()
  const onCompany = !!useMe().data?.branding?.reseller
  const shown = PLATFORMS.filter((x) => allowed.includes(x.id) && (x.id !== 'chat' || CHAT_LIVE)).map((x) => (onCompany ? { ...x, label: companyLabel(x.label) } : x))
  if (shown.length < 2) return null
  const toggle = (id: string, on: boolean) => {
    const next = on ? [...enabled, id] : enabled.filter((x) => x !== id)
    if (!next.length) return toast.error('Keep at least one product on.')
    save(next); toast.success(on ? 'Added to your sidebar' : 'Hidden from your sidebar')
  }
  return (
    <div className="p-5">
      <h3 className="font-semibold">Your products</h3>
      <p className="mt-1 max-w-lg text-sm text-soft">Choose which products show in your sidebar. You can turn the others on any time, nothing is lost when you hide one.</p>
      <div className="mt-4 divide-y rounded-2xl border">
        {shown.map((x) => (
          <div key={x.id} className="flex items-center justify-between gap-4 px-4 py-3">
            <div className="flex items-center gap-3"><span className="flex h-9 w-9 items-center justify-center rounded-xl bg-accent-soft text-accent"><x.icon size={16} /></span><div><div className="text-sm font-medium">{x.label}</div><div className="text-xs text-soft">{x.blurb}</div></div></div>
            <Switch checked={enabled.includes(x.id)} onChange={(v) => toggle(x.id, v)} label={x.label} />
          </div>
        ))}
      </div>
    </div>
  )
}

function Preferences() {
  const nav = useNavigate()
  const me = useMe().data
  const mainAccount = !!me && !me.current_workspace.sub_account && (!!me.reseller || !me.branding?.reseller) // not a sub-account, and not a customer of a reseller (a company owner always sees it)
  const view = useUI((s) => s.view)
  const set = useUI((s) => s.set)
  return (
    <Card className="divide-y">
      <div className="flex items-center justify-between gap-6 p-5">
        <div>
          <h3 className="font-semibold">Advanced view</h3>
          <p className="mt-1 max-w-md text-sm text-soft">Simple shows the basics. Advanced shows every technical option, like the Developers and Testing Lab pages.</p>
        </div>
        <Switch checked={view === 'advanced'} onChange={(v) => { set({ view: v ? 'advanced' : 'simple' }); toast(v ? 'Advanced view: all options visible' : 'Simple view: just the basics') }} label="Advanced view" />
      </div>
      <ProductChoices />
      {mainAccount && (
        <div className="flex items-center justify-between gap-6 p-5">
          <div>
            <h3 className="font-semibold">{me?.reseller ? 'Your AI company' : 'Build your own AI voice company'}</h3>
            <p className="mt-1 max-w-md text-sm text-soft">Run a business of your own on this platform: your name, logo, colours, web address and prices. Your customers sign up on your site.</p>
          </div>
          <Button size="sm" onClick={() => nav('/company')}>{me?.reseller ? 'Manage' : 'Open'}</Button>
        </div>
      )}
    </Card>
  )
}

export function SettingsReal() {
  const qc = useQueryClient()
  const me = useMe().data
  const perms = me?.permissions
  const manage = can(perms, 'team.manage')
  const isOwner = me?.current_workspace.role === 'owner'
  const team = useQuery({ queryKey: ['team'], queryFn: P.team })
  const audit = useQuery({ queryKey: ['audit'], queryFn: P.audit, enabled: manage })
  const subs = useQuery({ queryKey: ['subs'], queryFn: P.subAccounts })
  const usage = useQuery({ queryKey: ['sub-usage'], queryFn: P.subUsage, enabled: manage })
  const [inv, setInv] = React.useState(false)
  const [email, setEmail] = React.useState('')
  const [role, setRole] = React.useState('viewer')
  const [link, setLink] = React.useState<string | null>(null)
  const [sub, setSub] = React.useState('')
  const [rm, setRm] = React.useState<string | null>(null)
  const refresh = () => qc.invalidateQueries({ queryKey: ['team'] })
  const invite = useMutation({ mutationFn: () => P.invite(email, role), onSuccess: (i) => { setInv(false); setEmail(''); setLink(`${window.location.origin}${BASE}/invite/${i.token}`); refresh() }, onError: say })
  const addSub = useMutation({ mutationFn: () => P.newSubAccount(sub), onSuccess: () => { toast.success('Sub-account created. Switch to it from the workspace menu.'); setSub(''); qc.invalidateQueries({ queryKey: ['subs'] }); qc.invalidateQueries({ queryKey: ['me'] }) }, onError: say })
  return (
    <>
      <PageHeader title="Settings" subtitle="Your account, your team, and how your data is handled." />
      <Tabs defaultValue="account"><TabsList>{[['account', 'Account'], ['members', 'Team'], ['prefs', 'Preferences'], ['audit', 'Audit log'], ['privacy', 'Privacy & compliance'], ['security', 'Security'], ['ws', 'Sub-accounts']].map(([v, l]) => <Tab key={v} value={v}>{l}</Tab>)}</TabsList>
        <TabPanel value="account"><AccountSettings /></TabPanel>
        <TabPanel value="members"><Card className="overflow-hidden"><div className="flex items-center justify-between border-b p-5"><h3 className="font-semibold">Members</h3>{manage && <Button variant="primary" size="sm" onClick={() => setInv(true)}><Plus size={14} />Invite</Button>}</div>
          {team.isPending ? <TableSkeleton rows={4} /> : <table className="w-full text-sm"><tbody>
            {team.data?.members.map((m) => (<tr key={m.id} className="border-b last:border-0"><td className="px-5 py-3"><div className="font-medium">{m.name ?? m.email}{m.you && <span className="ml-2 text-xs text-soft">(you)</span>}</div><div className="text-xs text-soft">{m.email}</div></td>
              <td>{manage && m.role !== 'owner' && !m.you ? <Select className="w-36" value={m.role} aria-label="Role" onChange={(e) => P.setRole(m.id, e.target.value).then(refresh).catch(say)}>{ROLES.map((r) => <option key={r} value={r}>{cap(r)}</option>)}</Select> : <Badge>{cap(m.role)}</Badge>}</td>
              <td className="px-5 text-right">{manage && m.role !== 'owner' && !m.you && <Button size="sm" variant="ghost" onClick={() => setRm(m.id)}>Remove</Button>}</td></tr>))}
            {team.data?.invites.map((i) => (<tr key={i.id} className="border-b bg-muted/30 last:border-0"><td className="px-5 py-3"><div className="font-medium">{i.email}</div><div className="text-xs text-soft">Invited · expires {when(i.expires)}</div></td><td><Badge tone="orange">{cap(i.role)}</Badge></td>
              <td className="px-5 text-right"><Button size="sm" variant="ghost" onClick={() => P.revokeInvite(i.id).then(refresh).catch(say)}>Cancel</Button></td></tr>))}</tbody></table>}</Card>
          <p className="mt-3 text-xs text-soft">Owner: everything. Admin: everything except deleting the workspace. Developer: build agents, keys and webhooks. Viewer: look only.</p></TabPanel>
        <TabPanel value="prefs"><Preferences /></TabPanel>
        <TabPanel value="audit"><Card className="divide-y">{!manage ? <p className="p-6 text-sm text-soft">Only owners and admins can see the audit log.</p> : audit.isPending ? <TableSkeleton rows={5} /> : audit.data?.length === 0 ? <p className="p-6 text-sm text-soft">Nothing yet.</p> : audit.data?.map((a, i) => (
          <div key={i} className="flex justify-between gap-4 p-4 text-sm"><span><b>{a.who ?? 'Someone'}</b> {a.action.replace(/[._]/g, ' ')}{a.target ? ` · ${a.target}` : ''}</span><span className="shrink-0 text-soft">{when(a.time)}</span></div>))}</Card></TabPanel>
        <TabPanel value="privacy"><Privacy canEdit={manage} isOwner={isOwner} /></TabPanel>
        <TabPanel value="security"><Security /></TabPanel>
        <TabPanel value="ws"><Card className="divide-y">{subs.data?.length === 0 && <p className="p-4 text-sm text-soft">No sub-accounts. They are separate workspaces for your own clients.</p>}
          {subs.data?.map((w) => <div key={w.id} className="flex items-center justify-between p-4"><span className="font-medium">{w.name}</span><Badge>Sub-account</Badge></div>)}
          {can(perms, 'workspace.create_child') && <div className="flex gap-2 p-4"><Input className="max-w-xs" value={sub} onChange={(e) => setSub(e.target.value)} placeholder="Client name" aria-label="Sub-account name" /><Button disabled={!sub.trim() || addSub.isPending} onClick={() => addSub.mutate()}><Plus size={14} />New sub-account</Button></div>}</Card>
          {manage && usage.data && usage.data.accounts.length > 0 && (
            <Card className="mt-4 overflow-hidden"><div className="border-b p-4 font-semibold">This month, all sub-accounts</div>
              <table className="w-full text-sm"><tbody>{usage.data.accounts.map((a) => <tr key={a.id} className="border-b last:border-0"><td className="px-4 py-2.5 font-medium">{a.name}</td><td className="num px-4 py-2.5 text-soft">{a.minutes} min</td><td className="num px-4 py-2.5 text-right">{usage.data.currency} {a.value.toLocaleString()}</td></tr>)}
                <tr className="bg-muted/40 font-semibold"><td className="px-4 py-2.5">Total</td><td className="num px-4 py-2.5">{usage.data.total_minutes} min</td><td className="num px-4 py-2.5 text-right">{usage.data.currency} {usage.data.total_value.toLocaleString()}</td></tr></tbody></table></Card>)}
          <p className="mt-3 text-xs text-soft">Each sub-account has its own agents, numbers and balance, and pays for itself. This view only adds up their usage.</p></TabPanel></Tabs>
      <Dialog open={inv} onOpenChange={setInv} title="Invite a teammate"><Field label="Email"><Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="name@company.com" /></Field>
        <Field label="Role" className="mt-3"><Select value={role} onChange={(e) => setRole(e.target.value)}>{ROLES.slice().reverse().map((r) => <option key={r} value={r}>{cap(r)}</option>)}</Select></Field>
        <Button variant="primary" className="mt-4 w-full" disabled={!email || invite.isPending} onClick={() => invite.mutate()}>Create invite link</Button></Dialog>
      <Dialog open={!!link} onOpenChange={(o) => !o && setLink(null)} title="Send them this link" description="We don't send emails yet. Share the link yourself. It works once, for 7 days, and only for the email you invited."><CodeBlock code={link ?? ''} /><div className="mt-3 flex justify-end"><CopyButton text={link ?? ''} /></div></Dialog>
      <ConfirmDialog open={!!rm} onOpenChange={(o) => !o && setRm(null)} title="Remove this person?" text="They lose access to this workspace right away." confirm="Remove" danger onConfirm={() => rm && P.removeMember(rm).then(refresh).catch(say)} />
    </>
  )
}

export function AcceptInvite() {
  const { token = '' } = useParams()
  const nav = useNavigate()
  const qc = useQueryClient()
  const set = useUI((s) => s.set)
  const [err, setErr] = React.useState<string | null>(null)
  React.useEffect(() => {
    P.acceptInvite(token).then((r) => { set({ workspaceId: r.workspace }); qc.invalidateQueries({ queryKey: ['me'] }); toast.success(`You joined ${r.name}`); nav('/') }).catch((e) => setErr(e instanceof Error ? e.message : 'This invite could not be accepted.'))
  }, [token, nav, qc, set])
  return <Card className="mx-auto mt-16 max-w-md p-8 text-center">{err ? <><p className="text-bad">{err}</p><Button className="mt-4" onClick={() => nav('/')}>Go to {BRAND}</Button></> : <p className="text-soft">Joining the team…</p>}</Card>
}

/* ---------------- Help ---------------- */
const SECTION_ICON: Record<string, LucideIcon> = {
  'Getting started': Rocket, 'Phone numbers': Phone, Billing: CreditCard, Campaigns: Megaphone, 'Knowledge and tools': BookOpen,
  Insights: BarChart3, Developers: Code2, Team: Users, Account: ShieldCheck, Voices: Mic2,
}
const SUGGESTIONS = ['Put my agent live', 'Get a phone number', 'Add money', 'Call a list of people', 'Choose a voice']

/** On a company's site, the way to reach the company: its own email and number, nothing of ours. */
function ContactStrip({ name, email, phone }: { name: string; email: string | null; phone: string | null }) {
  if (!email && !phone) return null
  return (
    <div className="-mt-4 mb-6 flex flex-wrap items-center gap-x-6 gap-y-1 rounded-xl border bg-surface px-4 py-3 text-[13px]">
      <span className="font-medium">Contact {name}</span>
      {phone && <a href={`tel:${phone.replace(/\s/g, '')}`} className="text-accent hover:underline">📞 {phone}</a>}
      {email && <a href={`mailto:${email}`} className="text-accent hover:underline">✉️ {email}</a>}
    </div>
  )
}

export function HelpReal() {
  const ident = useBrandIdentity()
  const brandName = ident.name
  const company = ident.reseller
  // on a company's site every article speaks of the company, never of us
  const brandify = React.useCallback((a: Article): Article => (company ? { ...a, title: a.title.replace(/Swarvo( AI)?/g, brandName), body: a.body.replace(/Swarvo( AI)?/g, brandName) } : a), [company, brandName])
  const [q, setQ] = React.useState('')
  const [dq, setDq] = React.useState('')
  const [section, setSection] = React.useState<string | null>(null)
  const [open, setOpen] = React.useState<Article | null>(null)
  React.useEffect(() => { const t = setTimeout(() => setDq(q), 250); return () => clearTimeout(t) }, [q])
  const all = useQuery({ queryKey: ['help', ''], queryFn: () => P.articles(''), select: (d: Article[]) => d.map(brandify) })
  const found = useQuery({ queryKey: ['help', dq], queryFn: () => P.articles(dq), enabled: !!dq.trim(), select: (d: Article[]) => d.map(brandify) })
  const status = useQuery({ queryKey: ['help-status'], queryFn: P.status })
  const [tab, setTab] = React.useState<'ask' | 'write'>('ask')
  const [question, setQuestion] = React.useState('')
  const ask = useMutation({ mutationFn: () => P.ask(question), onError: say })
  const [c, setC] = React.useState({ subject: '', body: '' })
  const send = useMutation({ mutationFn: () => P.contact(c.subject, c.body), onSuccess: (r) => { toast.success(r.message); setC({ subject: '', body: '' }) }, onError: say })
  const sections = [...new Set((all.data ?? []).map((a) => a.section))]
  const searching = !!dq.trim()
  const list = searching ? (found.data ?? []) : section ? (all.data ?? []).filter((a) => a.section === section) : []
  const bad = status.data?.filter((x) => x.state === 'down') ?? []
  return (
    <>
      <div className="mb-8 overflow-hidden rounded-2xl bg-gradient-to-br from-accent to-[#2f9e83] p-8 text-white md:p-10">
        <div className="mb-1 flex items-center gap-2 text-sm text-white/80"><LifeBuoy size={16} />{brandName} Help</div>
        <h1 className="text-3xl font-semibold tracking-tight">How can we help?</h1>
        <div className="relative mt-5 max-w-2xl"><Search size={18} className="absolute left-4 top-3.5 text-soft" />
          <Input className="h-12 bg-surface pl-11 text-base text-ink" placeholder="Search for an answer, like “add a phone number”" value={q} onChange={(e) => { setQ(e.target.value); setSection(null) }} aria-label="Search help" /></div>
        <div className="mt-4 flex flex-wrap gap-2">{SUGGESTIONS.map((x) => <button key={x} onClick={() => { setQ(x); setSection(null) }} className="rounded-full bg-white/15 px-3 py-1 text-[13px] hover:bg-white/25">{x}</button>)}</div>
      </div>

      {company ? <ContactStrip name={brandName} email={ident.email} phone={ident.phone} /> : <div className="-mt-4 mb-6 flex flex-wrap gap-2 text-[13px]">{[['status', 'Platform status'], ['changelog', 'What is new'], ['security', 'Security'], ['api-reference', 'API reference']].map(([k, l]) => <a key={k} href={`${BASE}/${k}`} target="_blank" rel="noreferrer" className="rounded-full border px-3 py-1.5 text-soft transition hover:bg-muted hover:text-ink">{l} ↗</a>)}</div>}
      <div className="grid gap-8 lg:grid-cols-[1fr_340px]">
        <div>
          {!searching && !section && (
            <>
              <h2 className="mb-3 font-semibold">Browse by topic</h2>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{sections.map((sec) => { const Icon = SECTION_ICON[sec] ?? BookOpen; const n = (all.data ?? []).filter((a) => a.section === sec).length
                return <button key={sec} onClick={() => setSection(sec)} className="flex items-center gap-3 rounded-xl border bg-surface p-4 text-left transition hover:border-accent">
                  <span className="flex h-10 w-10 items-center justify-center rounded-lg bg-accent-soft text-accent"><Icon size={19} /></span>
                  <span><span className="block font-medium">{sec}</span><span className="text-xs text-soft">{n} {n === 1 ? 'article' : 'articles'}</span></span></button> })}</div>
              <h2 className="mb-3 mt-8 font-semibold">Popular questions</h2>
              <div className="divide-y rounded-xl border bg-surface">{(all.data ?? []).slice(0, 6).map((a) => <button key={a.id} onClick={() => setOpen(a)} className="flex w-full items-center justify-between gap-3 p-4 text-left hover:bg-muted/50"><span className="font-medium">{a.title}</span><ChevronRight size={16} className="shrink-0 text-soft" /></button>)}</div>
            </>
          )}
          {(searching || section) && (
            <>
              <div className="mb-3 flex items-center justify-between"><h2 className="font-semibold">{searching ? `Results for “${dq}”` : section}</h2>
                <Button variant="ghost" size="sm" onClick={() => { setQ(''); setSection(null) }}>Back to topics</Button></div>
              {list.length === 0 && !found.isPending ? <Card className="p-8 text-center text-soft">We couldn't find that. Try different words, or ask the helper or write to us on the right.</Card> : (
                <div className="divide-y rounded-xl border bg-surface">{list.map((a) => <button key={a.id} onClick={() => setOpen(a)} className="block w-full p-4 text-left hover:bg-muted/50"><div className="text-xs text-soft">{a.section}</div><div className="font-medium">{a.title}</div><p className="mt-1 line-clamp-2 text-sm text-soft">{a.body}</p></button>)}</div>)}
            </>
          )}
          <div className="mt-8 flex flex-wrap items-center gap-2 text-sm text-soft">
            {!company && status.data && (bad.length ? <Badge tone="red"><AlertTriangle size={12} />Something is down</Badge> : <Badge tone="green"><CheckCircle2 size={12} />All systems working</Badge>)}
            {!company && status.data?.filter((x) => x.state !== 'ok').map((x) => <span key={x.name}>{x.name}: {x.detail}</span>)}
          </div>
        </div>

        <aside>
          <Card className="p-5">
            <h3 className="font-semibold">Still stuck?</h3>
            <div className="mt-3 grid grid-cols-2 gap-1 rounded-lg bg-muted p-1 text-[13px] font-medium">
              {([['ask', 'Ask the helper'], ['write', 'Write to us']] as const).map(([k, l]) => <button key={k} onClick={() => setTab(k)} className={cn('rounded-md py-1.5', tab === k ? 'bg-surface ring-1 ring-line' : 'text-soft')}>{l}</button>)}</div>
            {tab === 'ask' ? (
              <div className="mt-4">
                <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (question.trim()) ask.mutate() }}>
                  <Input value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="Ask in your own words" aria-label="Your question" /><Button variant="primary" disabled={ask.isPending}>{ask.isPending ? '…' : 'Ask'}</Button></form>
                {ask.data && <div className="mt-3 rounded-lg bg-muted/60 p-3 text-sm"><p>{ask.data.answer}</p>
                  {ask.data.articles.slice(0, 2).map((a) => <button key={a.id} onClick={() => setOpen(a)} className="mt-2 block text-left text-xs text-accent hover:underline">Read: {a.title}</button>)}</div>}
                <p className="mt-3 text-xs text-soft">The helper answers from our help articles only.</p>
              </div>
            ) : (
              <div className="mt-4 space-y-3">
                <Input placeholder="What is this about?" aria-label="Subject" value={c.subject} onChange={(e) => setC({ ...c, subject: e.target.value })} />
                <Textarea placeholder="Tell us what's happening" aria-label="Message" value={c.body} onChange={(e) => setC({ ...c, body: e.target.value })} />
                <Button variant="primary" className="w-full" disabled={!c.subject.trim() || !c.body.trim() || send.isPending} onClick={() => send.mutate()}>Send message</Button>
                <p className="text-xs text-soft">We reply to your account email.</p>
              </div>)}
          </Card>
        </aside>
      </div>

      <Dialog open={!!open} onOpenChange={(o) => !o && setOpen(null)} title={open?.title ?? ''} description={open?.section}>
        <p className="whitespace-pre-line text-[15px] leading-relaxed">{open?.body}</p>
        <div className="mt-5 flex items-center gap-2 border-t pt-4 text-sm text-soft">Not what you needed? <button className="text-accent hover:underline" onClick={() => { setOpen(null); setTab('write') }}>Write to us</button></div>
      </Dialog>
    </>
  )
}
