import * as React from 'react'
import { useBrandIdentity } from '@/components/SiteBrand'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { toast } from 'sonner'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Dialog, Field, Input, Select, Switch, Textarea } from '@/components/ui'
import { EmptyState, PageHeader, StatCard, TableSkeleton } from '@/components/shared'
import { ArrowLeft, ArrowRight, Check, ChevronDown, Clock, Download, Mic, Phone, Play, Plus, Settings2, SquarePen, Trash2, Volume2, Wallet, Wand2, X } from '@/components/icons'
import { http } from '@/lib/api/http'
import { ivrApi, type Ivr, type IvrFlow, type IvrNode, type IvrSettings, type IvrStep } from '@/lib/api/ivr'
import { DatePicker, TimePicker } from '@/components/DateTimePicker'
import { cn, money } from '@/lib/utils'
import { useUI } from '@/store/ui'
import { useSees } from '@/lib/useMe'
import { beep, keyTone, playBlob, playUrl, ring, stopAll } from '@/lib/phoneSound'
import { DialPopup } from '@/components/DialPopup'
import { IvrFlowEditor, StepEditor, removeStep, TYPE, type Change } from '@/components/IvrFlowEditor'

const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const OUTCOME: Record<string, string> = { time_limit: 'Cut at the time limit', hard_cut: 'Hard cut (line dropped)', menu: 'Hung up in the menu', transferred: 'Transferred', agent: 'AI agent', voicemail: 'Voicemail', hangup: 'Finished' }
const mins = (s: number) => (s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`)
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : '')
const rate = (n: number) => '₹' + n.toFixed(2)
const perUnit = (pulse: number, perMin: number) => (pulse === 30 ? `${rate(perMin / 2)} per 30 seconds` : `${rate(perMin)} per minute`)

/* ---------------- overview ---------------- */
export function IvrOverviewPage() {
  const onCompany = useBrandIdentity().reseller
  const sees = useSees()
  const qc = useQueryClient()
  const nav = useNavigate()
  const list = useQuery({ queryKey: ['ivrs'], queryFn: ivrApi.list })
  const stats = useQuery({ queryKey: ['ivr-overview'], queryFn: ivrApi.overview })
  const [open, setOpen] = React.useState(false)
  const [name, setName] = React.useState('')
  const [starter, setStarter] = React.useState(true)
  const [kind, setKind] = React.useState<'inbound' | 'outbound'>('inbound')
  const [busy, setBusy] = React.useState(false)
  const fileRef = React.useRef<HTMLInputElement>(null)
  const importFile = async (f: File | null) => {
    if (!f) return
    try {
      const data = JSON.parse(await f.text())
      const r = await ivrApi.importJson({ ...data, name: data?.name || f.name.replace(/\.json$/i, '') })
      qc.invalidateQueries({ queryKey: ['ivrs'] }); toast.success('Menu imported as a draft. Check it, then go live.'); nav(`/ivr/${r.id}`)
    } catch (e) { toast.error(e instanceof SyntaxError ? 'That file isn’t valid JSON.' : e instanceof Error ? e.message : 'Could not import that file.') }
    if (fileRef.current) fileRef.current.value = ''
  }
  const create = async () => {
    setBusy(true)
    try { const r = await ivrApi.create(name.trim() || 'Main menu', starter, kind); qc.invalidateQueries({ queryKey: ['ivrs'] }); nav(`/ivr/${r.id}`) } catch (e) { say(e) } finally { setBusy(false) }
  }
  const o = stats.data?.outcomes ?? {}
  return (
    <>
      <PageHeader title={onCompany ? 'IVR' : 'Swarvo IVR'} subtitle="Phone menus that answer every call: press 1 for sales, 2 for support, or let an AI agent take over." actions={<><input ref={fileRef} type="file" accept="application/json,.json" className="hidden" onChange={(e) => importFile(e.target.files?.[0] ?? null)} /><Button onClick={() => fileRef.current?.click()}>Import JSON</Button><Button variant="primary" onClick={() => setOpen(true)}><Plus size={15} />New menu</Button></>} />
      <div className="mb-6 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard label="Menus" value={stats.data?.menus ?? 0} loading={stats.isPending} />
        <StatCard label="Calls answered" value={stats.data?.calls ?? 0} loading={stats.isPending} />
        <StatCard label="Reached an AI agent" value={o.agent ?? 0} loading={stats.isPending} />
        {sees.pricing && <StatCard label="Spent on IVR" value={money(stats.data?.spent ?? 0)} loading={stats.isPending} />}
      </div>
      {list.isPending ? <TableSkeleton rows={3} /> : !list.data?.length ? (
        <EmptyState emoji="☎️" title="Build your first phone menu" text="Greet callers, route them by key press or voice, check your opening hours, take voicemail or pass the call to an AI agent. It takes a few minutes." action={<Button variant="primary" onClick={() => setOpen(true)}><Plus size={15} />New menu</Button>} />
      ) : (
        <div className="grid gap-3 md:grid-cols-2">
          {list.data.map((m) => (
            <Link key={m.id} to={`/ivr/${m.id}`}>
              <Card className="p-5 transition hover:bg-muted/40">
                <div className="flex items-center justify-between gap-2"><div className="truncate text-[15px] font-semibold">{m.name}</div><Badge>{m.status === 'live' ? 'Live' : m.status === 'paused' ? 'Paused' : 'Draft'}</Badge></div>
                <div className="mt-2 text-[13px] text-soft">{Object.keys(m.flow.nodes ?? {}).length} steps · {m.calls} calls</div>
                <div className="mt-1 text-[13px] text-soft">{m.numbers.length ? `Answers ${m.numbers.join(', ')}` : 'Not connected to a number yet'}</div>
                {m.problems.length > 0 && <div className="mt-2 text-[12.5px] text-bad">{m.problems[0]}</div>}
              </Card>
            </Link>))}
        </div>)}
      <Dialog open={open} onOpenChange={setOpen} title="New menu" description="You can change everything afterwards.">
        <div className="space-y-4">
          <Field label="Name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="Front desk" autoFocus /></Field>
          <div className="grid grid-cols-2 gap-2">{([['inbound', 'Inbound', 'People call your number'], ['outbound', 'Outbound', 'We call people: campaigns']] as const).map(([v, t, d]) => (
            <button key={v} type="button" aria-pressed={kind === v} onClick={() => setKind(v)} className={`rounded-xl border p-3 text-left text-sm ${kind === v ? 'border-accent bg-accent-soft' : ''}`}><b>{t}</b><br /><span className="text-xs text-soft">{d}</span></button>))}</div>
          <label className="flex items-start gap-3 text-sm"><Switch checked={starter} onChange={setStarter} label="Start with an example" /><span><b>Start with an example</b><br /><span className="text-soft">{kind === 'inbound' ? 'Open or closed, then press 1 for sales, 2 for support, 3 for voicemail.' : 'Say why you are calling, then press 1 if interested, 2 if not.'}</span></span></label>
          <Button variant="primary" className="w-full" disabled={busy} onClick={create}>{busy ? 'Creating…' : 'Create menu'}</Button>
        </div>
      </Dialog>
    </>
  )
}

/* ---------------- builder ---------------- */
type Agent = { id: string; name: string; status: string }

function Tester({ ivr, flow, dirty }: { ivr: Ivr; flow: IvrFlow; dirty: boolean }) {
  const [log, setLog] = React.useState<{ who: 'menu' | 'you'; text: string; audio?: string }[]>([])
  const [cur, setCur] = React.useState<IvrStep['then'] | null>(null)
  const [tries, setTries] = React.useState(0)
  const [word, setWord] = React.useState('')
  const [typed, setTyped] = React.useState('')
  const [open, setOpen] = React.useState(true)
  const [phone, setPhone] = React.useState(() => { try { return localStorage.getItem('ivr-test-number') ?? '' } catch { return '' } })
  const [mine, setMine] = React.useState(false)
  const [calling, setCalling] = React.useState(false)
  // the one-by-one dialer: a real, billed call on the live menu, followed in a small card at the bottom of the screen
  const [dialNum, setDialNum] = React.useState('')
  const [dialName, setDialName] = React.useState('')
  const [dialOk, setDialOk] = React.useState(false)
  const [dialing, setDialing] = React.useState(false)
  const [dialId, setDialId] = React.useState<string | null>(null)
  const [lastDial, setLastDial] = React.useState<string | null>(null)
  const [sound, setSound] = React.useState(true)
  const [talking, setTalking] = React.useState(false)
  const voiceOk = React.useRef(true)
  // Leaving a message: the browser records from the microphone, like the phone would, and plays it back here
  const rec = React.useRef<{ mr: MediaRecorder; chunks: Blob[]; at: number } | null>(null)
  const [recording, setRecording] = React.useState(false)
  const startRecording = async () => {
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const mr = new MediaRecorder(stream); const chunks: Blob[] = []
      mr.ondataavailable = (e) => e.data.size && chunks.push(e.data)
      stopAll(); beep(); mr.start(); rec.current = { mr, chunks, at: Date.now() }; setRecording(true)
    } catch { toast.error('Allow the microphone to leave a test message, or press “Finish without a message”.') }
  }
  const finishRecording = async (node: string) => {
    const r = rec.current; rec.current = null; setRecording(false)
    let audioUrl: string | undefined; let secs = 0
    if (r) {
      await new Promise<void>((res) => { r.mr.onstop = () => res(); r.mr.stop() })
      r.mr.stream.getTracks().forEach((t) => t.stop())
      secs = Math.round((Date.now() - r.at) / 1000)
      if (r.chunks.length) audioUrl = URL.createObjectURL(new Blob(r.chunks, { type: r.mr.mimeType }))
    }
    setLog((l) => [...l, { who: 'you', text: r ? `🎙️ Left a message (${secs} s)` : 'Hung up without a message', audio: audioUrl }])
    void run({ node, recorded: true })
  }
  React.useEffect(() => () => { rec.current?.mr.stream.getTracks().forEach((t) => t.stop()) }, [])
  const opts = useQuery({ queryKey: ['ivr-options'], queryFn: ivrApi.options, staleTime: 600000 })
  const audio = useQuery({ queryKey: ['ivr-audio'], queryFn: ivrApi.audio, staleTime: 60000 })
  React.useEffect(() => () => stopAll(), [])
  /** Play what the caller hears: recordings through a phone filter, text in a matching voice. */
  const hear = async (items: ({ text: string } | { url: string })[]) => {
    setTalking(true)
    try { for (const it of items) { let go = true
      if ('url' in it) go = await playUrl(it.url)
      else if (it.text.trim() && voiceOk.current) { try { go = await playBlob(await ivrApi.speech(it.text, ivr.settings.voice, ivr.settings.language, ivr.settings.speed ?? 100, ivr.settings.volume ?? 0)) } catch { voiceOk.current = false; toast.message('The voice preview isn’t available right now, so the words show as text. Use “Call me” to hear them.') } }
      if (!go) break } } finally { setTalking(false) }
  }
  const urlOf = (id: string) => audio.data?.find((a) => a.id === id)?.url
  /** On a number-typing step the keys pile up until it has all its digits (or # is pressed), like a real phone. */
  const press = (d: string) => {
    if (!cur?.collect) { void run({ node: cur?.node, digits: d, tries }, `Pressed ${d}`); return }
    const next = d === '#' ? typed : typed + d
    if (d === '#' || next.length >= (cur.num_digits || 1)) { setTyped(''); void run({ node: cur.node, digits: next, tries }, `Typed ${next}`) } else setTyped(next)
  }
  const run = async (b: Parameters<typeof ivrApi.simulate>[1], youSaid?: string) => {
    stopAll()
    if (b.digits) keyTone(b.digits)
    try {
      const r = await ivrApi.simulate(ivr.id, { open, ...b })
      const line = (x: IvrStep['say'][number]) => (typeof x === 'string' ? x : `🔊 ${x.text || 'Your recording plays'}`)
      const heard = [...r.say.map(line), ...(r.then.audio ? [`🔊 ${r.then.prompt || 'Your recording plays'}`] : r.then.prompt ? [r.then.prompt] : [])]
      const extra = r.then.kind === 'dial' ? [`📞 Calling ${r.then.number}…`] : r.then.kind === 'agent' ? ['🤖 An AI agent takes over the call.'] : r.then.kind === 'record' ? ['🎙️ Beep. Press “Start recording” and speak your message.'] : r.then.kind === 'hangup' ? ['Call ended.'] : []
      setLog((l) => [...l, ...(youSaid ? [{ who: 'you' as const, text: youSaid }] : []), ...[...heard, ...extra].map((t) => ({ who: 'menu' as const, text: t }))])
      setCur(r.then); setTries(r.then.tries ?? 0)
      if (sound) {
        const play: ({ text: string } | { url: string })[] = []
        for (const x of r.say) { if (typeof x === 'string') play.push({ text: x }); else { const u = urlOf(x.audio); play.push(u ? { url: u } : { text: x.text }) } }
        if (r.then.audio) { const u = urlOf(r.then.audio); play.push(u ? { url: u } : { text: r.then.prompt ?? '' }) } else if (r.then.prompt) play.push({ text: r.then.prompt })
        void hear(play)
      }
    } catch (e) { say(e) }
  }
  const start = async () => { stopAll(); setLog([]); setCur(null); if (sound) { setLog([{ who: 'menu', text: '📞 Ringing…' }]); await ring(1) } void run({}) }
  const callMe = async () => {
    setCalling(true)
    try { await ivrApi.testCall(ivr.id, phone, mine); try { localStorage.setItem('ivr-test-number', phone) } catch { /* private window */ } toast.success('Calling you now. Pick up to hear your menu.') } catch (e) { say(e) } finally { setCalling(false) }
  }
  const placeDial = async (num = dialNum, consent = dialOk) => {
    setDialing(true)
    try { const d = await ivrApi.dial(ivr.id, num, consent, dialName); setDialId(d.id); setLastDial(d.id) } catch (e) { say(e) } finally { setDialing(false) }
  }
  const waiting = cur?.kind === 'gather'
  const live = ivr.status === 'live'
  return (
    <div className="space-y-4">
      <Card className="p-4">
        <div className="flex items-start justify-between gap-3"><div><div className="text-[14px] font-semibold">Get a test call</div><p className="mt-0.5 text-xs text-soft">We ring your phone and play this menu, so you hear exactly what callers hear.</p></div></div>
        <div className="mt-3 space-y-2.5">
          <Input type="tel" inputMode="tel" autoComplete="tel" value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="+91 98765 43210" aria-label="Your phone number" />
          <label className="flex items-start gap-2 text-xs text-soft"><input type="checkbox" className="mt-0.5" checked={mine} onChange={(e) => setMine(e.target.checked)} />This is my own number</label>
          <Button variant="primary" className="w-full" disabled={calling || !mine || phone.replace(/\D/g, '').length < 8 || dirty} onClick={callMe}><Phone size={14} />{calling ? 'Calling…' : 'Call me'}</Button>
          {dirty && <p className="text-xs text-soft">Save your changes first. The call plays the saved menu.</p>}
          <p className="text-[11.5px] leading-snug text-soft">Billed like any menu call. It rings from one of your own phone numbers; if you have none yet, get one in Phone Numbers.</p>
        </div>
      </Card>
      <Card className="p-4">
        <div className="text-[14px] font-semibold">Call someone now (live)</div>
        <p className="mt-0.5 text-xs text-soft">Dial one person by hand on your live number. It is a real call that plays this live menu, one at a time, like a dialer.</p>
        <div className="mt-3 space-y-2.5">
          <Input type="tel" inputMode="tel" autoComplete="off" value={dialNum} onChange={(e) => setDialNum(e.target.value)} placeholder="+91 98765 43210" aria-label="Number to call" />
          <Input value={dialName} onChange={(e) => setDialName(e.target.value)} placeholder="Their name (optional)" aria-label="Their name" maxLength={80} />
          <label className="flex items-start gap-2 text-xs text-soft"><input type="checkbox" className="mt-0.5" checked={dialOk} onChange={(e) => setDialOk(e.target.checked)} />They have agreed to be called</label>
          <Button variant="primary" className="w-full" disabled={dialing || !dialOk || !live || dirty || dialNum.replace(/\D/g, '').length < 8} onClick={() => void placeDial()}><Phone size={14} />{dialing ? 'Dialing…' : 'Call now'}</Button>
          {!live && <p className="text-xs text-soft">Put this menu live first. Manual calls play the live menu. To hear a draft, use Get a test call above.</p>}
          {dirty && live && <p className="text-xs text-soft">Save your changes first. The call plays the saved menu.</p>}
          <p className="text-[11.5px] leading-snug text-soft">Billed like any menu call. Rings from your own number, and you see here when it rings, connects and ends.</p>
        </div>
      </Card>
      <Card className="p-4">
        <div className="flex items-center justify-between"><div className="text-[14px] font-semibold">Try it here, free</div><label className="flex items-center gap-2 text-xs text-soft"><Switch checked={open} onChange={setOpen} label="Pretend we are open" />We are open</label></div>
        <p className="mt-1 text-xs text-soft">Like a real call: it rings, speaks your menu and plays key tones. No phone call, uses the saved menu.</p>
        <label className="mt-2 flex items-center gap-2 text-xs text-soft"><Switch checked={sound} onChange={(v) => { setSound(v); if (!v) stopAll() }} label="Sound" />Sound on{talking ? ' · 🔊 speaking…' : ''}</label>
        <p className="mt-1 text-[11px] text-soft">You hear the same voice callers hear. Each sentence is made once and saved, so trying again costs nothing.</p>
        <div className="mt-3 max-h-64 space-y-1.5 overflow-y-auto rounded-xl bg-muted/40 p-3 text-[13px]" aria-live="polite">
          {log.length === 0 && <span className="text-soft">Press “Start”.</span>}
          {log.map((m, i) => <div key={i} className={m.who === 'you' ? 'text-right font-medium text-accent' : ''}>{m.text}{m.audio && <audio controls src={m.audio} className="ml-auto mt-1 h-8 w-full max-w-[240px]" />}</div>)}
        </div>
        {cur?.kind === 'record' ? (
          <div className="mt-3 space-y-2">
            {recording
              ? <Button variant="primary" className="w-full" onClick={() => finishRecording(cur.node!)}><span className="mr-1 inline-block h-2 w-2 animate-pulse rounded-full bg-red-500" />Recording… press to finish (#)</Button>
              : <Button variant="primary" className="w-full" onClick={startRecording}>🎙️ Start recording</Button>}
            {!recording && <Button size="sm" variant="ghost" className="w-full" onClick={() => finishRecording(cur.node!)}>Finish without a message</Button>}
            <p className="text-center text-[11px] text-soft">On a real call the message is saved and you can play it in IVR calls.</p>
          </div>
        ) : !cur || cur.kind !== 'gather' ? <Button className="mt-3 w-full" variant="secondary" onClick={start}><Phone size={14} />{log.length ? 'Start again' : 'Start'}</Button> : (
          <div className="mt-3 space-y-2">
            {cur.digits && <div className="mx-auto grid max-w-[220px] grid-cols-3 gap-2">{['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#'].map((d) => <Button key={d} variant="secondary" className="h-12 rounded-full text-lg" onClick={() => press(d)}>{d}</Button>)}</div>}
            {cur.digits && cur.collect && <div className="text-center text-sm"><span className="font-mono tracking-widest">{typed || '…'}</span><span className="ml-2 text-xs text-soft">{typed.length}/{cur.num_digits}</span>{typed && <Button size="sm" variant="ghost" className="ml-2" onClick={() => setTyped('')}>Clear</Button>}{typed && <Button size="sm" variant="secondary" className="ml-1" onClick={() => press('#')}>Done</Button>}</div>}
            {cur.speech && <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (word.trim()) { void run({ node: cur.node, speech: word, tries }, `“${word}”`); setWord('') } }}><Input value={word} onChange={(e) => setWord(e.target.value)} placeholder="Say something…" /><Button type="submit" variant="secondary">Say</Button></form>}
            <Button size="sm" variant="ghost" className="w-full" onClick={() => run({ node: cur.node, tries }, 'Said nothing')}>Say nothing</Button>
          </div>)}
        {waiting && <Button size="sm" variant="ghost" className="mt-1 w-full text-bad" onClick={() => { stopAll(); setLog((l) => [...l, { who: 'you', text: 'Hung up' }]); setCur({ kind: 'hangup' }) }}>Hang up</Button>}
        {!waiting && cur && cur.kind !== 'record' && <div className="mt-2 text-center text-xs text-soft">{cur.kind === 'hangup' ? 'The call has ended.' : 'The call carries on outside this test.'}</div>}
        <span className="sr-only">{Object.keys(flow.nodes).length} steps</span>
      </Card>
      {dialId && <DialPopup key={dialId} dialId={dialId} onClose={() => setDialId(null)} onAgain={(n) => { setDialNum(n); setDialId(null); void placeDial(n, true) }} />}
      {!dialId && lastDial && <button type="button" onClick={() => setDialId(lastDial)} className="fixed bottom-5 right-24 z-40 rounded-full border bg-surface px-3 py-1.5 text-xs font-medium shadow-lg hover:bg-muted">Show last call</button>}
    </div>
  )
}

/** "Cut the call after ...": a number with a seconds or minutes choice. Stored in seconds; empty means off. Used for the polite time limit and the hard cut. */
export function CallLimit({ seconds, onChange, max = 14400, min = 10, alwaysOn, title = 'Cut the call automatically after a set time', help, offHelp, startAt = 300 }: { seconds: number | null; onChange: (s: number | null) => void; max?: number; min?: number; alwaysOn?: boolean; title?: string; help?: string; offHelp?: string; startAt?: number }) {
  const [unit, setUnit] = React.useState<'s' | 'm'>(seconds && seconds % 60 === 0 ? 'm' : 's')
  const on = seconds != null || !!alwaysOn
  const shown = seconds == null ? '' : unit === 'm' ? String(seconds / 60) : String(seconds)
  const [draft, setDraft] = React.useState<string | null>(null) // what is being typed: nothing is corrected until the field is left
  const toSeconds = (raw: string, u = unit) => Math.round(Number(raw) * (u === 'm' ? 60 : 1))
  const set = (raw: string, u = unit) => onChange(Math.min(max, Math.max(min, toSeconds(raw, u))))
  const type = (raw: string) => { setDraft(raw); const n = toSeconds(raw); if (raw !== '' && n >= min && n <= max) onChange(n) }
  const done = () => { if (draft && Number.isFinite(toSeconds(draft))) set(draft); setDraft(null) }
  return (
    <div>
      <div className="mb-2 flex items-center justify-between gap-3"><span className="text-[13px] font-medium">{title}</span>{!alwaysOn && <Switch checked={on} onChange={(v) => onChange(v ? startAt : null)} label={title} />}</div>
      {on && <div className="flex gap-2"><Input type="number" min={1} value={draft ?? shown} onChange={(e) => type(e.target.value)} onBlur={done} onKeyDown={(e) => { if (e.key === 'Enter') done() }} aria-label="Time" /><Select value={unit} onChange={(e) => { const u = e.target.value as 's' | 'm'; setUnit(u); setDraft(null); set(u === 'm' ? String(Math.max(1, Math.round((seconds ?? startAt) / 60))) : String(seconds ?? startAt), u) }} aria-label="Unit"><option value="s">seconds</option><option value="m">minutes</option></Select></div>}
      <p className="mt-1 text-xs text-soft">{on ? (help ?? 'Callers hear a short goodbye, then the call ends. Transfers and voicemail never run past it.') : (offHelp ?? 'No limit: calls last until the caller hangs up.')}</p>
    </div>
  )
}

/** The number this menu rings people from (test calls and campaigns). Any number can also answer one menu, and be used for outgoing calls by every other menu, agent and campaign. */
function OutboundNumber({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const nums = useQuery({ queryKey: ['numbers', 'live'], queryFn: () => http<{ id: string; number: string; shared?: boolean; sandbox?: boolean }[]>('/numbers', { headers: { 'X-Environment': 'live' } }) })
  const own = (nums.data ?? []).filter((n) => !n.sandbox) // includes a main account's numbers lent to a sub-account
  return (
    <Field label="Call people from (outgoing calls)">
      <Select value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Automatic: the number that answers this menu</option>
        {own.map((n) => <option key={n.id} value={n.id}>{n.number}</option>)}
      </Select>
      <p className="mt-1 text-xs text-soft">Used for test calls and campaigns. This does not stop the number from answering a menu or agent: one number can ring out for many menus, agents and campaigns, and answer just one.</p>
    </Field>
  )
}

/** An A/B test: some calls play another menu, and one result is counted for both. */
function AbTest({ ivrId, value, onChange }: { ivrId: string; value: IvrSettings['ab']; onChange: (v: IvrSettings['ab']) => void }) {
  const menus = useQuery({ queryKey: ['ivrs'], queryFn: ivrApi.list })
  const others = (menus.data ?? []).filter((m) => m.id !== ivrId)
  const goals = [['transferred', 'Reached a person'], ['agent', 'Reached the AI agent'], ['voicemail', 'Left a message'], ['hangup', 'Listened to the end']]
  const res = useQuery({ queryKey: ['ivr-ab', ivrId, value?.with, value?.goal], queryFn: () => ivrApi.ab(ivrId), enabled: !!value?.since, refetchInterval: 30000 })
  return (
    <div className="space-y-3 rounded-xl border p-3">
      <div className="flex items-center justify-between"><span className="text-[13px] font-medium">A/B test <span className="font-normal text-soft">(save the menu to start counting)</span></span>
        <Switch checked={!!value} onChange={(on) => onChange(on ? { with: others[0]?.id ?? '', percent: 50, goal: 'transferred' } : null)} label="Run an A/B test" /></div>
      {value && <>
        <div className="grid gap-3 sm:grid-cols-3">
          <Field label="Play this menu instead"><Select value={value.with} onChange={(e) => onChange({ ...value, with: e.target.value })}>{others.length === 0 && <option value="">Make another menu first</option>}{others.map((m) => <option key={m.id} value={m.id}>{m.name}{m.status !== 'live' ? ' (not live)' : ''}</option>)}</Select></Field>
          <Field label="For this share of calls"><Select value={value.percent} onChange={(e) => onChange({ ...value, percent: Number(e.target.value) })}>{[10, 25, 50, 75, 90].map((p) => <option key={p} value={p}>{p}%</option>)}</Select></Field>
          <Field label="Count a call when"><Select value={value.goal} onChange={(e) => onChange({ ...value, goal: e.target.value })}>{goals.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select></Field>
        </div>
        <p className="text-xs text-soft">The other menu must be live. Test calls are not counted. Calls are logged under the menu that was played.</p>
        {res.data && <div className="overflow-hidden rounded-lg border text-sm"><table className="w-full"><thead className="bg-muted/50 text-left text-xs text-soft"><tr><th className="px-3 py-2">Menu</th><th className="px-3 py-2">Calls</th><th className="px-3 py-2">{res.data.goal_label}</th><th className="px-3 py-2">Average call</th></tr></thead>
          <tbody>{res.data.menus.map((m) => <tr key={m.id} className="border-t"><td className="px-3 py-2">{m.name} <span className="text-xs text-soft">({m.share}% of calls)</span>{res.data!.leader === m.id && <Badge className="ml-2">Winning</Badge>}</td><td className="num px-3 py-2">{m.calls}</td><td className="num px-3 py-2">{m.hits} ({m.rate}%)</td><td className="num px-3 py-2">{m.avg_seconds}s</td></tr>)}</tbody></table>
          {res.data.note && <p className="border-t px-3 py-2 text-xs text-soft">{res.data.note}</p>}</div>}
      </>}
    </div>
  )
}

function Section({ icon: Icon, title, hint, children, open = true }: { icon: React.ComponentType<{ size?: number | string; className?: string }>; title: string; hint?: string; children: React.ReactNode; open?: boolean }) {
  const [o, setO] = React.useState(open)
  return (
    <section className="overflow-hidden rounded-2xl border bg-surface shadow-sm">
      <button type="button" onClick={() => setO(!o)} aria-expanded={o} className="flex w-full items-center gap-3 px-4 py-3 text-left transition hover:bg-muted/40">
        <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg bg-accent-soft text-accent"><Icon size={16} /></span>
        <span className="min-w-0 flex-1"><span className="block text-[14px] font-semibold">{title}</span>{hint && <span className="block truncate text-xs text-soft">{hint}</span>}</span>
        <ChevronDown size={16} className={cn('shrink-0 text-soft transition-transform', o && 'rotate-180')} />
      </button>
      {o && <div className="space-y-4 border-t px-4 py-4">{children}</div>}
    </section>
  )
}

function SettingsPanel({ s, onChange, locked, ivrId }: { s: IvrSettings; onChange: (p: Partial<IvrSettings>) => void; locked?: boolean; ivrId?: string }) {
  const opts = useQuery({ queryKey: ['ivr-options'], queryFn: ivrApi.options, staleTime: 600000 })
  const h = s.hours ?? { enabled: false, tz: 'Asia/Kolkata', windows: [{ days: [0, 1, 2, 3, 4], start: '09:00', end: '18:00' }], closed_message: '' }
  const w = h.windows[0] ?? { days: [0, 1, 2, 3, 4], start: '09:00', end: '18:00' }
  const setH = (p: Partial<typeof h>, wp?: Partial<typeof w>) => onChange({ hours: { ...h, ...p, windows: [{ ...w, ...(wp ?? {}) }] } })
  const price = (p: number) => opts.data?.pricing.find((x) => x.pulse === p)?.per_minute
  return (
    <div className="space-y-3">
      <Section icon={Volume2} title="Voice and language" hint={`${s.voice.replace('Polly.', '')} · ${opts.data?.languages[s.language] ?? s.language} · ${s.speed ?? 100}% speed`}>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Voice"><div className="space-y-1.5"><Select className="w-full" value={s.voice} onChange={(e) => onChange({ voice: e.target.value })}>{(opts.data?.voices ?? [{ id: s.voice, label: s.voice, languages: [] }]).filter((v) => !v.languages.length || v.languages.includes(s.language) || v.id === s.voice).map((v) => <option key={v.id} value={v.id}>{v.label}</option>)}</Select>
          <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" aria-label="Hear this voice" onClick={async () => { stopAll(); const ok = await playUrl(`${import.meta.env.BASE_URL}ivr-voices/${s.voice}_${((n) => (n.includes(s.language) ? s.language : n[0] ?? s.language))(opts.data?.voices.find((v) => v.id === s.voice)?.native ?? [s.language])}.mp3`, true); if (!ok) toast.error('No sample for this voice yet.') }}>▶ Hear this voice</Button></div></Field>
        <Field label="Language"><Select value={s.language} onChange={(e) => onChange({ language: e.target.value })}>{Object.entries(opts.data?.languages ?? { [s.language]: s.language }).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</Select></Field>
        <Field label={`Speaking speed: ${s.speed ?? 100}%`}><input type="range" min={70} max={130} step={5} value={s.speed ?? 100} onChange={(e) => onChange({ speed: Number(e.target.value) })} className="w-full" /><div className="mt-1 flex justify-between text-[11px] text-soft"><span>Slower</span><button type="button" className="underline" onClick={() => onChange({ speed: 100 })}>Normal</button><span>Faster</span></div></Field>
        <Field label={`Volume: ${(s.volume ?? 0) > 0 ? '+' : ''}${s.volume ?? 0}`}><input type="range" min={-6} max={6} step={1} value={s.volume ?? 0} onChange={(e) => onChange({ volume: Number(e.target.value) })} className="w-full" /><div className="mt-1 flex justify-between text-[11px] text-soft"><span>Quieter</span><button type="button" className="underline" onClick={() => onChange({ volume: 0 })}>Normal</button><span>Louder</span></div><p className="mt-1 text-[11px] text-soft">Test it in the simulator, then on a real call.</p></Field>
      </div>
      </Section>
      <Section icon={Clock} title="Call length and waiting" hint={[s.max_seconds ? `Goodbye at ${mins(s.max_seconds)}` : 'No time limit', s.hard_cut_seconds ? `hard cut at ${mins(s.hard_cut_seconds)}` : null, `wait ${s.input_wait ?? 10} s`].filter(Boolean).join(' · ')}>
      <CallLimit seconds={s.max_seconds ?? null} onChange={(v) => onChange({ max_seconds: v })} />
      <CallLimit seconds={s.hard_cut_seconds ?? null} min={5} startAt={60} onChange={(v) => onChange({ hard_cut_seconds: v })} title="Hard cut: drop the line at a set time"
        help="At this time the line is dropped at once, with no goodbye, even if the caller is silent or talking. A voicemail being recorded is kept up to that moment. Use it as a safety stop (the time limit above is the polite version)." offHelp="Off. Turn it on to drop calls with no goodbye after a set time." />
      <div className="space-y-3 rounded-xl border p-3">
        <Field label="How long to wait for an answer">
          <Select value={s.input_wait ?? 10} onChange={(e) => onChange({ input_wait: Number(e.target.value) })}>
            {[...new Set([3, 5, 8, 10, 15, 20, 30, 45, 60, s.input_wait ?? 10])].sort((x, y) => x - y).map((n) => <option key={n} value={n}>{n} seconds{n === 10 ? ' (default)' : ''}</option>)}
          </Select>
          <p className="mt-1 text-xs text-soft">After the prompt finishes, the menu waits this long for a key press or a spoken answer.</p>
        </Field>
        <div className="flex items-center justify-between gap-3"><div><div className="text-[13px] font-medium">Don’t ask again if there is no answer</div><p className="text-xs text-soft">{s.no_retry ? 'If the caller says or presses nothing, the menu moves on at once instead of repeating itself.' : 'If the caller says or presses nothing, the menu repeats the question (as often as the step allows).'}</p></div>
          <Switch checked={!!s.no_retry} onChange={(v) => onChange({ no_retry: v })} label="Don’t retry when there is no answer" /></div>
      </div>
      </Section>
      <Section icon={Wallet} title="Billing" hint={s.pulse === 30 ? 'Per 30 seconds' : 'Per minute'} open={false}>
      <Field label={locked ? 'How you are billed (set for your account)' : 'How you are billed'}>
        <div className="grid gap-2 sm:grid-cols-2">
          {([60, 30] as const).map((p) => (
            <button key={p} type="button" disabled={locked} onClick={() => onChange({ pulse: p })} aria-pressed={s.pulse === p} className={cn('rounded-xl border p-3 text-left text-sm transition', s.pulse === p ? 'border-accent bg-accent-soft' : 'hover:bg-muted/40')}>
              <div className="flex items-center justify-between font-medium">{p === 60 ? 'Per minute' : 'Per 30 seconds'}{s.pulse === p && <Check size={14} />}</div>
              <div className="mt-0.5 text-xs text-soft">{price(p) != null ? perUnit(p, price(p)!) : ''} · {p === 60 ? 'Rounded up to the next minute' : 'Rounded up to the next 30 seconds. Cheaper for short calls.'}</div>
            </button>))}
        </div>
      </Field>
      </Section>
      <Section icon={Clock} title="Business hours" hint={h.enabled ? `${w.start}–${w.end} · ${h.tz}` : 'Always open'} open={false}>
      <div>
        <div className="mb-2 flex items-center justify-between"><span className="text-[13px] font-medium">Business hours <span className="font-normal text-soft">(used by “Open or closed?” steps)</span></span><Switch checked={h.enabled} onChange={(v) => setH({ enabled: v })} label="Use business hours" /></div>
        {h.enabled && <div className="space-y-3">
          <div className="flex flex-wrap gap-2">{DAYS.map((d, i) => <button key={d} type="button" aria-pressed={w.days.includes(i)} onClick={() => setH({}, { days: w.days.includes(i) ? w.days.filter((x) => x !== i) : [...w.days, i].sort() })} className={cn('rounded-md border px-2.5 py-1 text-sm', w.days.includes(i) ? 'border-accent bg-accent-soft text-accent' : 'text-soft')}>{d}</button>)}</div>
          <div className="grid grid-cols-3 gap-3"><Field label="Opens"><TimePicker value={w.start} onChange={(v) => setH({}, { start: v })} /></Field><Field label="Closes"><TimePicker value={w.end} onChange={(v) => setH({}, { end: v })} /></Field>
            <Field label="Time zone"><Select value={h.tz} onChange={(e) => setH({ tz: e.target.value })}>{['Asia/Kolkata', 'UTC', 'Europe/London', 'America/New_York', 'America/Los_Angeles', 'Asia/Dubai', 'Asia/Singapore', 'Australia/Sydney'].map((z) => <option key={z}>{z}</option>)}</Select></Field></div>
        </div>}
      </div>
      </Section>
      <Section icon={Wand2} title="Testing and outgoing calls" hint="A/B test, number to call from" open={false}>
      {ivrId && <AbTest ivrId={ivrId} value={s.ab ?? null} onChange={(v) => onChange({ ab: v })} />}
      <OutboundNumber value={s.outbound_number ?? ''} onChange={(v) => onChange({ outbound_number: v || null })} />
      </Section>
    </div>
  )
}

export function IvrBuilderPage() {
  const { id = '' } = useParams()
  const qc = useQueryClient()
  const nav = useNavigate()
  const q = useQuery({ queryKey: ['ivr', id], queryFn: () => ivrApi.get(id) })
  const agentsQ = useQuery({ queryKey: ['agents-min'], queryFn: () => http<Agent[]>('/agents'), staleTime: 60000 })
  const [flow, setFlow] = React.useState<IvrFlow | null>(null)
  const [settings, setSettings] = React.useState<IvrSettings | null>(null)
  const [name, setName] = React.useState('')
  const [dirty, setDirty] = React.useState(false)
  const [busy, setBusy] = React.useState(false)
  const [selected, setSelected] = React.useState('')
  const [tab, setTab] = React.useState<'step' | 'try' | 'settings'>('step')
  const [panel, setPanel] = React.useState(true)
  // The builder wants every pixel: fold the main sidebar while you build, and put it back when you leave.
  React.useEffect(() => { const was = useUI.getState().collapsed; useUI.getState().set({ collapsed: true }); return () => useUI.getState().set({ collapsed: was }) }, [])
  React.useEffect(() => { if (q.data && !dirty) { setFlow(q.data.flow); setSettings(q.data.settings); setName(q.data.name) } }, [q.data, dirty])
  if (q.isPending || !flow || !settings || !q.data) return <TableSkeleton rows={4} />
  const ivr = q.data
  const agents = agentsQ.data ?? []
  const cur = flow.nodes[selected] ? selected : flow.start
  const change: Change = (fn) => { const c = structuredClone(flow); const r = fn(c); setFlow(c); setDirty(true); return r }
  const pick = (k: string) => { setSelected(k); setTab('step') }
  const save = async () => {
    setBusy(true)
    try { const r = await ivrApi.change(id, { name, flow, settings }); qc.setQueryData(['ivr', id], r); setDirty(false); qc.invalidateQueries({ queryKey: ['ivrs'] }); toast.success('Saved') } catch (e) { say(e) } finally { setBusy(false) }
  }
  const go = async (status: 'live' | 'paused') => {
    try { if (dirty) await save(); const r = await ivrApi.status(id, status); qc.setQueryData(['ivr', id], r); qc.invalidateQueries({ queryKey: ['ivrs'] }); toast.success(status === 'live' ? 'Your menu is live' : 'Paused') } catch (e) { say(e) }
  }
  const del = async () => { if (!window.confirm('Delete this menu? Numbers that use it will stop answering.')) return; try { await ivrApi.remove(id); qc.invalidateQueries({ queryKey: ['ivrs'] }); nav('/ivr') } catch (e) { say(e) } }
  const issues = dirty ? [] : ivr.problems
  const TABS = [['step', 'Step', SquarePen], ['try', 'Try it', Play], ['settings', 'Settings', Settings2]] as const
  return (
    <div className="flex flex-col lg:h-[calc(100dvh-5.5rem)] lg:min-h-[560px]">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 border-b bg-surface px-4 py-2.5">
        <Link to="/ivr" className="flex items-center gap-1 rounded-lg px-2 py-1.5 text-[13px] font-medium text-soft hover:bg-muted hover:text-ink"><ArrowLeft size={14} />Menus</Link>
        <Input aria-label="Menu name" className="h-9 w-56 border-transparent bg-transparent px-2 text-[17px] font-semibold hover:border-line focus:border-line sm:w-72" value={name} onChange={(e) => { setName(e.target.value); setDirty(true) }} />
        <Badge>{ivr.status === 'live' ? 'Live' : ivr.status === 'paused' ? 'Paused' : 'Draft'}</Badge>
        <span className="hidden truncate text-xs text-soft xl:inline">{ivr.numbers.length ? `Answers ${ivr.numbers.join(', ')}` : 'No number connected yet. Add one in Phone Numbers.'}</span>
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {issues.length > 0 && <span className="rounded-full bg-bad/10 px-2.5 py-1 text-xs font-medium text-bad" title={issues.join('\n')}>{issues.length} to fix</span>}
          {dirty && <span className="text-xs text-soft">Unsaved changes</span>}
          <Button variant="ghost" size="sm" onClick={async () => { try { const b = await ivrApi.exportJson(ivr.id); const u = URL.createObjectURL(b); const a = document.createElement('a'); a.href = u; a.download = `${(name || 'menu').replace(/[^\w-]+/g, '-')}.json`; a.click(); setTimeout(() => URL.revokeObjectURL(u), 3000) } catch (e) { say(e) } }}>Export JSON</Button>
          <Button variant="ghost" size="sm" onClick={() => setPanel((p) => !p)} aria-pressed={panel}>{panel ? 'Hide panel' : 'Show panel'}</Button>
          <Button variant="secondary" disabled={!dirty || busy} onClick={save}>{busy ? 'Saving…' : dirty ? 'Save changes' : 'Saved'}</Button>
          {ivr.status === 'live' ? <Button variant="secondary" onClick={() => go('paused')}>Pause</Button> : <Button variant="primary" onClick={() => go('live')}>Go live</Button>}
        </div>
      </div>
      {issues.length > 0 && <div className="border-b border-bad/30 bg-bad/5 px-4 py-2 text-[13px] text-bad">{issues.map((m) => <div key={m}>{m}</div>)}</div>}
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <IvrFlowEditor flow={flow} agents={agents} selected={cur} onSelect={pick} onChange={change} />
        {panel && (
          <aside className="flex w-full shrink-0 flex-col border-t bg-muted/30 lg:w-[390px] lg:overflow-hidden lg:border-l lg:border-t-0">
            <div className="space-y-3 border-b bg-surface px-3 pb-3 pt-3">
              <div className="flex items-start justify-between gap-2 px-1">
                <div className="min-w-0"><div className="text-[11px] font-medium uppercase tracking-wider text-soft">{tab === 'step' ? 'Editing this step' : tab === 'try' ? 'Test your menu' : 'Menu settings'}</div>
                  <div className="truncate text-[16px] font-semibold">{tab === 'step' ? (flow.nodes[cur]?.label || TYPE[flow.nodes[cur]?.type]?.name || cur) : tab === 'try' ? 'Hear it like a caller' : name || 'Settings'}</div></div>
                <button type="button" onClick={() => setPanel(false)} aria-label="Hide panel" className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-soft transition hover:bg-muted hover:text-ink"><X size={16} /></button>
              </div>
              <div className="grid grid-cols-3 gap-1 rounded-2xl bg-muted/70 p-1" role="tablist">
                {TABS.map(([k, label, Icon]) => <button key={k} type="button" role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
                  className={cn('flex items-center justify-center gap-1.5 rounded-xl px-2 py-2 text-[13px] font-medium transition', tab === k ? 'bg-surface text-ink shadow-sm' : 'text-soft hover:text-ink')}><Icon size={15} className={tab === k ? 'text-accent' : ''} />{label}</button>)}
              </div>
            </div>
            <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3">
              {tab === 'step' && <Card className="p-4"><StepEditor id={cur} flow={flow} agents={agents} onChange={change} onRemove={(k) => { if (removeStep(change, k)) setSelected(flow.start) }} /></Card>}
              {tab === 'try' && <Tester ivr={ivr} flow={flow} dirty={dirty} />}
              {tab === 'settings' && <><SettingsPanel ivrId={ivr.id} locked={ivr.pulse_locked} s={settings} onChange={(p) => { setSettings({ ...settings, ...p }); setDirty(true) }} /><Button variant="ghost" className="w-full text-bad" onClick={del}><Trash2 size={14} />Delete this menu</Button></>}
            </div>
          </aside>)}
      </div>
    </div>
  )
}

/* ---------------- calls ---------------- */
const EVENT: Record<string, string> = { start: 'Call reached this step', input: 'Caller answered', no_input: 'Caller said nothing', next: 'Moved on', voicemail: 'Left a voicemail', time_limit: 'Cut at the time limit', hard_cut: 'Line cut (hard cut)', dial_ended: 'Transfer ended' }
const fullTime = (iso: string | null) => (iso ? new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit', second: '2-digit' }) : '')

/** Calls in your menus right now: refreshed every few seconds. */
export function IvrLivePage() {
  const q = useQuery({ queryKey: ['ivr-live'], queryFn: ivrApi.live, refetchInterval: 2500, staleTime: 0, gcTime: 0 })
  const [openId, setOpenId] = React.useState<number | null>(null)
  return (
    <>
      <PageHeader title="Live calls" subtitle="Callers in your IVR menus right now: where they are and what they pressed. Updates every couple of seconds; a call disappears as soon as the line is cut." />
      {q.isPending ? <TableSkeleton rows={3} /> : !q.data?.length ? <EmptyState emoji="🟢" title="No one on a call right now" text="When someone calls a number connected to a menu, they show up here live." /> : (
        <Card className="divide-y">
          {q.data.map((c) => (
            <button key={c.id} onClick={() => setOpenId(c.id)} className="flex w-full flex-wrap items-center justify-between gap-3 p-4 text-left text-sm transition hover:bg-muted/50">
              <div className="min-w-0"><div className="font-medium"><span className="mr-2 inline-block h-2 w-2 animate-pulse rounded-full bg-green-500" />{c.from || 'Unknown caller'} <span className="text-soft">→ {c.ivr}</span></div>
                <div className="text-xs text-soft">{c.where}{c.step ? ` · ${c.step}` : ''}{c.pressed.length ? ` · ${c.pressed.join(' → ')}` : ''}</div></div>
              <span className="num text-soft">{mins(c.seconds)}</span>
            </button>))}
        </Card>)}
      <CallDetail id={openId} onClose={() => setOpenId(null)} />
    </>
  )
}

export function IvrCallsPage() {
  const sees = useSees()
  const [f, setF] = React.useState({ ivr: '', outcome: '', search: '', start: '', end: '' })
  const [openId, setOpenId] = React.useState<number | null>(null)
  const [exporting, setExporting] = React.useState(false)
  const menus = useQuery({ queryKey: ['ivrs'], queryFn: ivrApi.list })
  const q = useQuery({ queryKey: ['ivr-calls', f], queryFn: () => ivrApi.callList(f) })
  const filtered = Object.values(f).some(Boolean)
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value })
  async function exportFile(format: 'xlsx' | 'csv') {
    setExporting(true)
    try {
      const blob = await ivrApi.exportCalls(f, format)
      const a = document.createElement('a')
      a.href = URL.createObjectURL(blob); a.download = `ivr-calls.${format}`; document.body.appendChild(a); a.click(); a.remove()
      setTimeout(() => URL.revokeObjectURL(a.href), 2000)
    } catch (e) { say(e) } finally { setExporting(false) }
  }
  return (
    <>
      <PageHeader title="IVR calls" subtitle="Every call into your menus: the path the caller took, what they pressed, voicemails and what it cost. Click a call for the full story."
        actions={<div className="flex items-center gap-2"><Button onClick={() => exportFile('xlsx')} disabled={exporting || !q.data?.length}><Download size={14} />{exporting ? 'Preparing…' : 'Download Excel'}</Button><Button variant="ghost" size="sm" onClick={() => exportFile('csv')} disabled={exporting || !q.data?.length}>CSV</Button></div>} />
      <div className="mb-4 grid grid-cols-2 gap-2 md:grid-cols-5">
        <Input placeholder="Search a number" value={f.search} onChange={set('search')} aria-label="Search a number" />
        <Select value={f.ivr} onChange={set('ivr')} aria-label="Menu"><option value="">All menus</option>{menus.data?.map((m) => <option key={m.id} value={m.id}>{m.name}</option>)}</Select>
        <Select value={f.outcome} onChange={set('outcome')} aria-label="Outcome"><option value="">Any outcome</option>{Object.entries(OUTCOME).map(([k, v]) => <option key={k} value={k}>{v}</option>)}<option value="test">Test calls (Call me)</option></Select>
        <DatePicker value={f.start} onChange={(v) => setF({ ...f, start: v })} aria-label="From date" />
        <DatePicker value={f.end} onChange={(v) => setF({ ...f, end: v })} aria-label="To date" />
      </div>
      {q.isPending ? <TableSkeleton rows={4} /> : !q.data?.length ? <EmptyState emoji="📞" title={filtered ? 'No calls match' : 'No calls yet'} text={filtered ? 'Try clearing a filter.' : 'When a number connected to a menu gets a call, it shows up here.'} /> : (
        <Card className="divide-y">
          {q.data.map((c) => (
            <button key={c.id} onClick={() => setOpenId(c.id)} className="flex w-full flex-wrap items-center justify-between gap-3 p-4 text-left text-sm transition hover:bg-muted/50">
              <div className="min-w-0"><div className="font-medium">{c.from || 'Unknown caller'} <span className="text-soft">→ {c.ivr}</span>{c.test && <Badge className="ml-2">Test</Badge>}{c.campaign && <Badge className="ml-2">Campaign</Badge>}</div>
                <div className="text-xs text-soft">{when(c.started)} · {mins(c.seconds)} · {OUTCOME[c.outcome] ?? c.outcome}{c.pressed.length ? ` · ${c.pressed.join(' → ')}` : ''}{c.voicemail_url || c.outcome === 'voicemail' ? ' · 🎙️ Voicemail' : ''}</div></div>
              <span className="num text-soft">{sees.pricing ? (c.billed ? money(c.cost ?? 0) : 'Not billed yet') : ''}</span>
            </button>))}
        </Card>)}
      <CallDetail id={openId} onClose={() => setOpenId(null)} />
    </>
  )
}

/** The voicemail of a call, played through Swarvo so it works in any browser (the phone provider's own link can be blocked). */
function Voicemail({ id }: { id: number }) {
  const q = useQuery({ queryKey: ['ivr-vm', id], queryFn: () => http<Blob>(`/ivr/calls/${id}/voicemail`, { blob: true, timeoutMs: 60000 }), retry: false, staleTime: 3600000 })
  const url = React.useMemo(() => (q.data ? URL.createObjectURL(q.data) : null), [q.data])
  React.useEffect(() => () => { if (url) URL.revokeObjectURL(url) }, [url])
  return (
    <div className="rounded-2xl border bg-muted/30 p-3">
      <div className="mb-2 flex items-center gap-2 text-xs font-medium text-soft"><Mic size={14} />Voicemail</div>
      {q.isPending ? <div className="text-sm text-soft">Loading the recording…</div> : q.isError || !url ? (
        <div className="flex items-center justify-between gap-3 text-sm"><span className="text-soft">{q.error instanceof Error ? q.error.message : 'The recording is not available yet.'}</span><Button size="sm" variant="secondary" onClick={() => void q.refetch()}>Try again</Button></div>
      ) : (<>
        <audio controls preload="metadata" src={url} className="w-full" />
        <a href={url} download={`voicemail-call-${id}.mp3`} className="mt-1.5 inline-flex items-center gap-1 text-xs text-accent hover:underline"><Download size={12} />Download the recording</a>
      </>)}
    </div>
  )
}

function CallDetail({ id, onClose }: { id: number | null; onClose: () => void }) {
  const sees = useSees()
  const q = useQuery({ queryKey: ['ivr-call', id], queryFn: () => ivrApi.call(id!), enabled: id != null })
  const c = q.data
  const answers = Object.entries(c?.answers ?? {})
  return (
    <Dialog open={id != null} onOpenChange={(o) => !o && onClose()} side title={c ? `${c.from || 'Unknown caller'} → ${c.ivr}` : 'Call details'} description={c ? `${fullTime(c.started)} · ${mins(c.seconds)} · ${OUTCOME[c.outcome] ?? c.outcome}` : undefined}>
      <div className="min-h-0 flex-1 space-y-5 overflow-y-auto p-5 text-sm">
        {q.isPending || !c ? <TableSkeleton rows={3} /> : (<>
          <div className="grid grid-cols-2 gap-3">
            <div><div className="text-xs text-soft">Caller</div><div className="num">{c.from || 'Unknown'}</div></div>
            <div><div className="text-xs text-soft">Number called</div><div className="num">{c.to || '—'}</div></div>
            <div><div className="text-xs text-soft">Length</div><div>{mins(c.seconds)}</div></div>
            {sees.pricing && <div><div className="text-xs text-soft">Cost</div><div className="num">{c.billed ? money(c.cost ?? 0) : 'Not billed yet'}</div></div>}
          </div>
          {(c.voicemail_url || c.outcome === 'voicemail') && <Voicemail id={c.id} />}
          {c?.transcript && <div><div className="mb-1.5 flex items-center justify-between text-xs font-medium text-soft"><span>What was said</span><button className="text-accent hover:underline" onClick={() => { void navigator.clipboard.writeText(c.transcript ?? ''); toast.success('Copied') }}>Copy</button></div><pre className="max-h-56 overflow-auto whitespace-pre-wrap rounded-xl border bg-muted/40 p-3 text-[12.5px] leading-relaxed">{c.transcript}</pre></div>}
          {answers.length > 0 && <div><div className="mb-1.5 text-xs font-medium text-soft">Answers the caller gave</div><div className="rounded-xl border p-3">{answers.map(([k, v]) => <div key={k} className="flex justify-between gap-3"><span className="text-soft">{k}</span><span className="num">{v}</span></div>)}</div></div>}
          <div><div className="mb-2 text-xs font-medium text-soft">What happened, step by step</div>
            {!c.steps.length ? <p className="text-soft">No steps were recorded for this call.</p> : (
              <ol className="space-y-3 border-l pl-4">
                {c.steps.map((s, i) => (
                  <li key={i} className="relative">
                    <span className="absolute -left-[21px] top-1.5 h-2 w-2 rounded-full bg-primary" />
                    <div className="font-medium">{s.label}</div>
                    <div className="text-xs text-soft">{s.at ? new Date(s.at).toLocaleTimeString('en-IN') : ''}{s.at ? ' · ' : ''}{EVENT[s.event ?? ''] ?? s.event}</div>
                    {s.digits && <div className="mt-1"><Badge>Pressed {s.digits}</Badge></div>}
                    {s.speech && <div className="mt-1 text-xs">Said: “{s.speech}”</div>}
                  </li>))}
              </ol>)}
          </div>
        </>)}
      </div>
    </Dialog>
  )
}

/* ---------------- pricing ---------------- */
export function IvrPricingPage() {
  const o = useQuery({ queryKey: ['ivr-options'], queryFn: ivrApi.options })
  return (
    <>
      <PageHeader title="IVR pricing" subtitle="You pay for the time callers spend in your menus. Calls that an AI agent takes over are billed at your normal agent rate from that moment." />
      <div className="grid gap-4 md:grid-cols-2">
        {[{ p: 60, t: 'Per minute', d: 'Every started minute counts as a full minute.' }, { p: 30, t: 'Per 30 seconds', d: 'Every started 30 seconds counts. Best for short calls and quick menus.' }].map((x) => (
          <Card key={x.p} className="p-5"><div className="text-sm text-soft">{x.t}</div><div className="num mt-1 text-3xl font-semibold">{o.data ? rate((o.data.pricing.find((r) => r.pulse === x.p)?.per_minute ?? 0) / (x.p === 30 ? 2 : 1)) : '…'}<span className="text-base font-normal text-soft"> {x.p === 30 ? '/ 30 seconds' : '/ minute'}</span></div><p className="mt-2 text-[13px] text-soft">{x.d}</p></Card>))}
      </div>
      <p className="mt-4 text-sm text-soft">Choose how you are billed for each menu, in the menu’s settings. Free minutes and your wallet work the same as for agent calls. Playing with “Try it” in the builder is free.</p>
    </>
  )
}
