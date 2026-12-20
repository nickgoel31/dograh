/** The Swarvo API product: text to speech, voices, API keys, usage and prices. */
import * as React from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Download, Key, Loader2, Play, Plus, Sparkles, Volume2 } from '@/components/icons'
import { Badge, Button, Card, Dialog, Input, Slider, Switch, Textarea } from '@/components/ui'
import { CodeBlock, ConfirmDialog, CopyButton, EmptyState, PageHeader, TableSkeleton } from '@/components/shared'
import { http } from '@/lib/api/http'
import { API_URL } from '@/lib/api/env'
import { useMe } from '@/lib/useMe'
import { cn } from '@/lib/utils'

const inr = (n: number, d = 2) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: d }).format(n)
const nf = (n: number) => n.toLocaleString('en-IN')
const base = () => (API_URL.startsWith('http') ? API_URL : `${window.location.origin}${API_URL}`).replace(/\/product\/?$/, '')
const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : 'Never')

type Voice = { id: string; name: string; gender: string | null; description: string | null; recommended?: boolean }
type Info = { available: boolean; voices: Voice[]; languages: { code: string; name: string }[]; max_chars: number; rate: number; promo: string | null }
const useInfo = () => useQuery({ queryKey: ['tts-info'], queryFn: () => http<Info>('/swarvo-api/tts/voices') })

const HUES = ['from-teal-400 to-cyan-500', 'from-violet-400 to-fuchsia-500', 'from-amber-400 to-orange-500', 'from-sky-400 to-indigo-500', 'from-rose-400 to-pink-500', 'from-emerald-400 to-lime-500']
function Orb({ name, className }: { name: string; className?: string }) {
  const h = [...name].reduce((a, c) => a + c.charCodeAt(0), 0) % HUES.length
  return <span aria-hidden className={cn('grid shrink-0 place-items-center rounded-full bg-gradient-to-br text-sm font-semibold text-white', HUES[h], className ?? 'h-9 w-9')}>{name[0]}</span>
}

function Locked() {
  return <Card className="mb-4 border-accent/30 bg-accent-soft/40 p-4 text-sm">Swarvo TTS 3 is coming soon for customers. <Link to="/help" className="font-medium text-accent underline underline-offset-2">Ask for early access</Link>.</Card>
}

/* ---------- Text to speech ---------- */
const SAMPLES: { label: string; lang: string; text: string }[] = [
  { label: 'Customer support', lang: 'hi', text: 'नमस्ते! मैं आपकी कैसे मदद कर सकती हूँ? बताइए, आपको किस चीज़ की जानकारी चाहिए?' },
  { label: 'Payment reminder', lang: 'hi', text: 'नमस्ते जी, बस याद दिलाना था कि आपकी इस महीने की किस्त कल तक जमा करनी है। कोई दिक्कत हो तो बताइए।' },
  { label: 'Appointment', lang: 'en', text: 'Hi, this is a quick reminder that your appointment is tomorrow at four in the evening. See you then!' },
  { label: 'Product intro', lang: 'en', text: 'Meet the fastest way to give your app a voice. Type anything, pick a speaker, and hear it in seconds.' },
]
type Take = { url: string; voice: string; text: string; seconds: string | null }

/** Raw 16-bit mono PCM at 24 kHz as a playable .wav file. */
function pcmToWav(chunks: Uint8Array[]): Blob {
  const size = chunks.reduce((n, c) => n + c.length, 0)
  const head = new DataView(new ArrayBuffer(44))
  const put = (o: number, t: string) => { for (let i = 0; i < t.length; i++) head.setUint8(o + i, t.charCodeAt(i)) }
  put(0, 'RIFF'); head.setUint32(4, 36 + size, true); put(8, 'WAVE'); put(12, 'fmt '); head.setUint32(16, 16, true); head.setUint16(20, 1, true); head.setUint16(22, 1, true)
  head.setUint32(24, 24000, true); head.setUint32(28, 48000, true); head.setUint16(32, 2, true); head.setUint16(34, 16, true); put(36, 'data'); head.setUint32(40, size, true)
  return new Blob([head.buffer, ...chunks.map((c) => c.slice().buffer)], { type: 'audio/wav' })
}

export function TextToSpeechPage() {
  const info = useInfo()
  const qc = useQueryClient()
  const [params] = useSearchParams()
  const [text, setText] = React.useState(SAMPLES[0].text)
  const [voice, setVoice] = React.useState(params.get('voice') ?? '')
  const [lang, setLang] = React.useState('hi')
  const [mode, setMode] = React.useState<'chat' | 'read'>('chat')
  const [speed, setSpeed] = React.useState(100)
  const [q, setQ] = React.useState('')
  const [live, setLive] = React.useState(true)
  const [busy, setBusy] = React.useState(false)
  const [takes, setTakes] = React.useState<Take[]>([])
  const urls = React.useRef<string[]>([])
  const audio = React.useRef<HTMLAudioElement>(null)
  React.useEffect(() => () => urls.current.forEach(URL.revokeObjectURL), [])
  const d = info.data
  const chosen = d?.voices.find((v) => v.name === voice) ?? d?.voices[0]
  const max = d?.max_chars ?? 1000
  /** Plays the audio while it is still being made, then keeps the whole thing as a file. */
  const runLive = async () => {
    const res = await http<Response>('/swarvo-api/tts/stream', { method: 'POST', json: { text, voice: chosen!.name, lang, mode, speed: speed / 100 }, raw: true, timeoutMs: 120000 })
    if (!res.body) throw new Error('Your browser cannot play live audio. Turn off "Play while it generates".')
    const t0 = performance.now()
    const ctx = new AudioContext({ sampleRate: 24000 })
    const reader = res.body.getReader()
    const kept: Uint8Array[] = []
    let spare = new Uint8Array(0), at = 0, first: number | null = null
    try {
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        if (!value?.length) continue
        kept.push(value)
        const joined = new Uint8Array(spare.length + value.length); joined.set(spare); joined.set(value, spare.length)
        const even = joined.length - (joined.length % 2)
        spare = joined.slice(even)
        if (!even) continue
        const pcm = new Int16Array(joined.buffer.slice(0, even))
        const buf = ctx.createBuffer(1, pcm.length, 24000)
        const ch = buf.getChannelData(0)
        for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768
        const src = ctx.createBufferSource(); src.buffer = buf; src.connect(ctx.destination)
        at = Math.max(at, ctx.currentTime + 0.04)
        src.start(at); at += buf.duration
        if (first === null) first = performance.now() - t0
      }
    } finally { setTimeout(() => void ctx.close(), Math.max(0, (at - ctx.currentTime) * 1000) + 500) }
    const url = URL.createObjectURL(pcmToWav(kept))
    urls.current.push(url)
    const secs = kept.reduce((n, c) => n + c.length, 0) / 48000
    setTakes((t) => [{ url, voice: chosen!.name, text, seconds: `${secs.toFixed(1)}s${first !== null ? ` · first audio in ${(first / 1000).toFixed(2)}s` : ''}` }, ...t].slice(0, 12))
    qc.invalidateQueries({ queryKey: ['tts-usage'] })
    qc.invalidateQueries({ queryKey: ['tts-pricing'] })
  }
  const run = async () => {
    if (!text.trim() || busy || !chosen) return
    setBusy(true)
    try {
      if (live) return await runLive()
      const blob = await http<Blob>('/swarvo-api/tts', { method: 'POST', json: { text, voice: chosen.name, lang, mode, speed: speed / 100 }, blob: true, timeoutMs: 120000 })
      const url = URL.createObjectURL(blob)
      urls.current.push(url)
      const seconds = await new Promise<string | null>((res) => { const a = new Audio(url); a.onloadedmetadata = () => res(Number.isFinite(a.duration) ? `${a.duration.toFixed(1)}s` : null); a.onerror = () => res(null) })
      setTakes((t) => [{ url, voice: chosen.name, text, seconds }, ...t].slice(0, 12))
      setTimeout(() => audio.current?.play().catch(() => {}), 50)
      qc.invalidateQueries({ queryKey: ['tts-usage'] })
      qc.invalidateQueries({ queryKey: ['tts-pricing'] })
    } catch (e) { say(e) } finally { setBusy(false) }
  }
  const last = takes[0]
  const code = live ? `curl -N -X POST ${base()}/public/tts/stream \\\n  -H "Authorization: Bearer $SWARVO_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify({ text: text.slice(0, 60) + (text.length > 60 ? '...' : ''), voice: chosen?.name ?? 'Ahana', lang, mode, speed: speed / 100 }).replace(/'/g, '')}' \\\n  | ffplay -f s16le -ar 24000 -ac 1 -nodelay -` : `curl -X POST ${base()}/public/tts \\\n  -H "Authorization: Bearer $SWARVO_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '${JSON.stringify({ text: text.slice(0, 60) + (text.length > 60 ? '...' : ''), voice: chosen?.name ?? 'Ahana', lang, mode, speed: speed / 100 }).replace(/'/g, '')}' \\\n  --output speech.wav`
  const seg = (on: boolean) => cn('flex-1 rounded-lg px-3 py-1.5 text-[13px] font-medium transition', on ? 'bg-surface text-ink shadow-sm ring-1 ring-line' : 'text-soft hover:text-ink')
  return (
    <>
      <PageHeader title="Text to speech" subtitle="Write something, pick a voice, hear it in Swarvo TTS 3."
        actions={<Link to="/swarvo-api/keys"><Button><Key size={15} />API keys</Button></Link>} />
      {d && !d.available && <Locked />}
      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_330px]">
        <div className="space-y-4">
          <Card className="overflow-hidden">
            <Textarea aria-label="Text to speak" className="min-h-[280px] resize-y rounded-none border-0 p-6 text-[17px] leading-relaxed shadow-none focus:ring-0" placeholder="Type or paste your text here…" maxLength={max} value={text} onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && d?.available) void run() }} />
            <div className="flex flex-wrap items-center gap-2 px-5 pb-4">
              {SAMPLES.map((s) => <button key={s.label} type="button" onClick={() => { setText(s.text); setLang(s.lang) }} className="rounded-full border px-3 py-1 text-xs font-medium text-soft transition hover:bg-muted hover:text-ink">{s.label}</button>)}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t bg-muted/30 px-5 py-3">
              <div className="text-xs text-soft"><span className="num">{text.length} / {nf(max)}</span> characters{d && <> · {inr(d.rate)} per minute of audio{d.promo && <> ({d.promo})</>}</>}</div>
              <Button variant="primary" size="lg" onClick={run} disabled={busy || !text.trim() || !d?.available}>{busy ? <><Loader2 size={16} className="animate-spin" />Generating…</> : <><Sparkles size={16} />Generate speech</>}</Button>
            </div>
          </Card>
          {last && (
            <Card className="p-5">
              <div className="flex items-center gap-3"><Orb name={last.voice} />
                <div className="min-w-0 flex-1"><div className="text-sm font-semibold">{last.voice}{last.seconds && <span className="ml-2 font-normal text-soft">{last.seconds}</span>}</div><div className="truncate text-xs text-soft">{last.text}</div></div>
                <a href={last.url} download={`swarvo-${last.voice.toLowerCase()}.wav`}><Button size="sm"><Download size={14} />Download</Button></a></div>
              <audio ref={audio} key={last.url} src={last.url} controls className="mt-3 h-10 w-full" />
            </Card>)}
          {takes.length > 1 && (
            <Card className="p-5"><h3 className="text-[13px] font-semibold">Earlier in this session</h3>
              <ul className="mt-2 divide-y">{takes.slice(1).map((t) => (
                <li key={t.url} className="flex flex-wrap items-center gap-3 py-2.5"><Orb name={t.voice} className="h-7 w-7 text-xs" /><span className="min-w-0 flex-1 truncate text-xs text-soft">{t.voice} · {t.text}</span><audio src={t.url} controls className="h-8 w-56 max-w-full" /></li>))}</ul></Card>)}
          <details className="rounded-2xl border bg-surface p-5"><summary className="cursor-pointer text-[13px] font-semibold">Use this in your code</summary><div className="mt-3"><CodeBlock code={code} /></div></details>
        </div>
        <Card className="space-y-6 p-5 lg:sticky lg:top-4 lg:self-start">
          <div className="flex items-start justify-between gap-3">
            <div><div className="text-[13px] font-medium">Play while it generates</div><p className="mt-0.5 text-xs text-soft">Streaming: you hear the first words in a fraction of a second. Turn off to get the finished file.</p></div>
            <Switch checked={live} onChange={setLive} label="Play while it generates" />
          </div>
          <div>
            <div className="mb-2 flex items-center justify-between text-[13px] font-medium"><span>Voice</span><Link to="/swarvo-api/voices" className="text-xs text-accent hover:underline">Listen to all</Link></div>
            <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search voices" aria-label="Search voices" />
            <div className="mt-2 max-h-64 space-y-1 overflow-y-auto">
              {info.isPending ? <TableSkeleton rows={4} /> : d?.voices.filter((v) => `${v.name} ${v.gender ?? ''}`.toLowerCase().includes(q.toLowerCase())).map((v) => (
                <button key={v.name} type="button" onClick={() => setVoice(v.name)} className={cn('flex w-full items-center gap-2.5 rounded-xl px-2 py-1.5 text-left transition', chosen?.name === v.name ? 'bg-accent-soft ring-1 ring-accent/30' : 'hover:bg-muted')}>
                  <Orb name={v.name} className="h-8 w-8 text-xs" /><span className="min-w-0"><span className="flex items-center gap-1.5 text-[13px] font-medium">{v.name}{v.recommended && <span className="rounded-full bg-accent-soft px-1.5 text-[10px] font-semibold text-accent">★ Recommended</span>}</span><span className="block text-[11px] text-soft">{v.gender}</span></span>
                </button>))}
            </div>
          </div>
          <div><div className="mb-2 text-[13px] font-medium">Language</div>
            <div className="flex flex-wrap gap-1.5">{d?.languages.map((l) => <button key={l.code} type="button" aria-pressed={lang === l.code} className={cn('rounded-full border px-3 py-1 text-[13px] font-medium transition', lang === l.code ? 'border-ink bg-ink text-surface' : 'text-soft hover:bg-muted hover:text-ink')} onClick={() => setLang(l.code)}>{l.name}</button>)}</div></div>
          <div><div className="mb-2 text-[13px] font-medium">Style</div>
            <div className="flex gap-1 rounded-xl bg-muted p-1">{([['chat', 'Conversational'], ['read', 'Narration']] as const).map(([k, l]) => <button key={k} type="button" className={seg(mode === k)} onClick={() => setMode(k)}>{l}</button>)}</div>
            <p className="mt-1.5 text-xs text-soft">{mode === 'chat' ? 'Natural pauses and small fillers, like a person talking.' : 'A clean, even reading of the text.'}</p></div>
          <div><div className="mb-2 flex justify-between text-[13px] font-medium"><span>Speed</span><span className="num text-soft">{(speed / 100).toFixed(2)}x</span></div>
            <Slider value={speed} onChange={setSpeed} min={70} max={150} step={5} label="Speed" /></div>
        </Card>
      </div>
    </>
  )
}

/* ---------- Voices ---------- */
export function ApiVoicesPage() {
  const info = useInfo()
  const nav = useNavigate()
  const [gender, setGender] = React.useState('All')
  const [loading, setLoading] = React.useState<string | null>(null)
  const player = React.useRef<HTMLAudioElement | null>(null)
  const urls = React.useRef<Record<string, string>>({})
  React.useEffect(() => () => { player.current?.pause(); Object.values(urls.current).forEach(URL.revokeObjectURL) }, [])
  const play = async (v: Voice) => {
    setLoading(v.id)
    try {
      urls.current[v.id] ??= URL.createObjectURL(await http<Blob>(`/voices/${encodeURIComponent(v.id)}/sample`, { blob: true, timeoutMs: 60000 }))
      player.current?.pause()
      player.current = new Audio(urls.current[v.id])
      await player.current.play()
    } catch (e) { say(e) } finally { setLoading(null) }
  }
  const d = info.data
  const list = (d?.voices ?? []).filter((v) => gender === 'All' || v.gender === gender) // the server already puts recommended voices first
  return (
    <>
      <PageHeader title="Voices" subtitle="Every Swarvo TTS 3 voice. The name is what you send as &quot;voice&quot; in the API." />
      {d && !d.available && <Locked />}
      <div className="mb-4 flex w-fit gap-1 rounded-xl bg-muted p-1">{['All', 'Female', 'Male'].map((g) => <button key={g} onClick={() => setGender(g)} className={cn('rounded-lg px-4 py-1.5 text-[13px] font-medium transition', gender === g ? 'bg-surface shadow-sm' : 'text-soft')}>{g}</button>)}</div>
      {info.isPending ? <TableSkeleton rows={6} /> : (
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">{list.map((v) => (
          <Card key={v.id} className="flex items-center gap-3 p-4">
            <Orb name={v.name} className="h-11 w-11" />
            <div className="min-w-0 flex-1"><div className="flex items-center gap-1.5 text-sm font-semibold">{v.name}{v.recommended && <Badge tone="accent">★ Recommended</Badge>}</div><div className="truncate text-xs text-soft">{[v.gender, v.description].filter(Boolean).join(' · ')}</div></div>
            <Button size="sm" variant="ghost" aria-label={`Listen to ${v.name}`} disabled={!d?.available || loading === v.id} onClick={() => play(v)}>{loading === v.id ? <Loader2 size={15} className="animate-spin" /> : <Play size={15} />}</Button>
            <Button size="sm" onClick={() => nav(`/swarvo-api/text-to-speech?voice=${encodeURIComponent(v.name)}`)}>Use</Button>
          </Card>))}</div>)}
    </>
  )
}

/* ---------- API keys ---------- */
type TtsKey = { id: string; name: string; hint: string; created: string; last_used: string | null; key: string | null }
export function ApiKeysPage() {
  const qc = useQueryClient()
  const perms = useMe().data?.permissions
  const can = !perms || perms.includes('api_keys.manage')
  const keys = useQuery({ queryKey: ['tts-keys'], queryFn: () => http<TtsKey[]>('/swarvo-api/keys'), enabled: can })
  const [name, setName] = React.useState('')
  const [made, setMade] = React.useState<string | null>(null)
  const [ask, setAsk] = React.useState<string | null>(null)
  const create = useMutation({ mutationFn: () => http<TtsKey>('/swarvo-api/keys', { method: 'POST', json: { name: name.trim() || 'My key' } }), onSuccess: (k) => { setMade(k.key); setName(''); qc.invalidateQueries({ queryKey: ['tts-keys'] }) }, onError: say })
  if (!can) return <><PageHeader title="API keys" /><Card className="p-8 text-center text-soft">Ask a workspace owner to give you the Developer role to use this page.</Card></>
  return (
    <>
      <PageHeader title="API keys" subtitle="Keys for calling Swarvo TTS 3 from your own app or server." />
      <Card className="p-5">
        <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); create.mutate() }}>
          <Input className="min-w-[220px] flex-1" value={name} onChange={(e) => setName(e.target.value)} placeholder="Name this key, e.g. My website" aria-label="Key name" maxLength={80} />
          <Button variant="primary" disabled={create.isPending}><Plus size={15} />Create key</Button>
        </form>
        <p className="mt-2 text-xs text-soft">A key can make speech and spend from your wallet. It can't read your agents or calls. Keep it on your server, never in a web page or app code.</p>
      </Card>
      <Card className="mt-4 overflow-hidden">
        {keys.isPending ? <TableSkeleton rows={3} /> : !keys.data?.length ? <EmptyState emoji="🔑" title="No keys yet" text="Create one above and it shows up here." /> : (
          <ul className="divide-y">{keys.data.map((k) => (
            <li key={k.id} className="flex flex-wrap items-center gap-3 px-5 py-3.5">
              <Badge tone="green">Active</Badge><span className="text-sm font-medium">{k.name}</span><code className="min-w-0 flex-1 truncate text-xs text-soft">{k.hint}</code>
              <span className="text-xs text-soft">Last used {when(k.last_used)}</span><Button size="sm" variant="ghost" onClick={() => setAsk(k.id)}>Revoke</Button>
            </li>))}</ul>)}
      </Card>
      <Card className="mt-4 p-5"><h3 className="text-[15px] font-semibold">Try it</h3><p className="mb-3 mt-1 text-[13px] text-soft">Replace the key with yours. The answer is a WAV file.</p>
        <CodeBlock code={`curl -X POST ${base()}/public/tts \\\n  -H "Authorization: Bearer sk_tts_xxxxxxxx" \\\n  -H "Content-Type: application/json" \\\n  -d '{"text":"Namaste! Kaise ho?","voice":"Ahana","lang":"hi"}' \\\n  --output speech.wav`} /></Card>
      <Dialog open={!!made} onOpenChange={(o) => !o && setMade(null)} title="Your new key" description="Copy it now. For safety we only show it once."><CodeBlock code={made ?? ''} /><div className="mt-3 flex justify-end"><CopyButton text={made ?? ''} /></div></Dialog>
      <ConfirmDialog open={!!ask} onOpenChange={(o) => !o && setAsk(null)} title="Revoke this key?" text="Apps using it stop working right away." confirm="Revoke" danger
        onConfirm={() => ask && http(`/swarvo-api/keys/${ask}`, { method: 'DELETE' }).then(() => { toast.success('Key revoked'); qc.invalidateQueries({ queryKey: ['tts-keys'] }) }).catch(say)} />
    </>
  )
}

/* ---------- Usage ---------- */
type Usage = {
  days: { date: string; minutes: number; cost: number; requests: number }[]
  totals: { minutes: number; cost: number; requests: number; characters: number }
  recent: { time: string; voice: string; source: 'app' | 'api'; characters: number; seconds: number; cost: number; promo: string | null }[]
}
export function ApiUsagePage() {
  const q = useQuery({ queryKey: ['tts-usage'], queryFn: () => http<Usage>('/swarvo-api/usage') })
  const u = q.data
  const top = Math.max(0.01, ...(u?.days ?? []).map((d) => d.minutes))
  const stats = [['Audio made', `${nf(u?.totals.minutes ?? 0)} min`], ['Requests', nf(u?.totals.requests ?? 0)], ['Characters', nf(u?.totals.characters ?? 0)], ['Spent', inr(u?.totals.cost ?? 0)]]
  return (
    <>
      <PageHeader title="Usage" subtitle="Speech made in the last 30 days, in the app and through your keys." />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">{stats.map(([k, v]) => <Card key={k} className="p-5"><div className="text-[13px] text-soft">{k}</div><div className="num mt-2 text-[26px] font-semibold leading-none">{v}</div></Card>)}</div>
      <Card className="mt-4 p-5"><h3 className="text-[15px] font-semibold">Minutes a day</h3>
        <div className="mt-5 flex h-40 items-end gap-1">{u?.days.map((d) => (
          <div key={d.date} className="group relative flex h-full flex-1 items-end" title={`${d.date}: ${d.minutes} min, ${d.requests} requests, ${inr(d.cost)}`}>
            <div className={cn('w-full rounded-t transition', d.minutes ? 'bg-accent/80 group-hover:bg-accent' : 'bg-muted')} style={{ height: d.minutes ? `${Math.max(4, (d.minutes / top) * 100)}%` : '3px' }} /></div>))}</div>
        {u && <div className="mt-2 flex justify-between text-[11px] text-soft"><span>{u.days[0]?.date}</span><span>Today</span></div>}
      </Card>
      <Card className="mt-4 overflow-x-auto">
        {q.isPending ? <TableSkeleton rows={5} /> : !u?.recent.length ? <EmptyState emoji="🎧" title="Nothing yet" text="Speech you make shows up here." /> : (
          <table className="w-full text-sm"><thead className="border-b"><tr>{['When', 'Voice', 'From', 'Characters', 'Length', 'Cost'].map((h, i) => <th key={h} className={cn('px-5 py-2.5 text-xs font-medium text-soft', i > 2 ? 'text-right' : 'text-left')}>{h}</th>)}</tr></thead>
            <tbody>{u.recent.map((r, i) => <tr key={i} className="border-b last:border-0"><td className="px-5 py-3 text-soft">{when(r.time)}</td><td className="px-5 py-3">{r.voice}</td><td className="px-5 py-3"><Badge>{r.source === 'api' ? 'API' : 'App'}</Badge></td><td className="num px-5 py-3 text-right">{nf(r.characters)}</td><td className="num px-5 py-3 text-right">{r.seconds.toFixed(1)}s</td><td className="num px-5 py-3 text-right">{inr(r.cost)}</td></tr>)}</tbody></table>)}
      </Card>
    </>
  )
}

/* ---------- Pricing ---------- */
type Promo = { name: string; rate: number; start: string | null; end: string | null; after_minutes: number; up_to_minutes: number | null }
type Pricing = { steps: { from_minutes: number; rate: number }[]; promos: Promo[]; your_rate: number; your_promo: string | null; your_minutes: number }
const day = (iso: string) => new Date(`${iso}T00:00:00`).toLocaleDateString('en-IN', { day: 'numeric', month: 'long', year: 'numeric' })
const terms = (p: Promo) => [
  p.start && p.end ? `${day(p.start)} to ${day(p.end)}` : p.end ? `Until ${day(p.end)}` : p.start ? `From ${day(p.start)}` : null,
  p.after_minutes > 0 ? `after your first ${nf(p.after_minutes)} minutes` : null,
  p.up_to_minutes != null ? `up to ${nf(p.up_to_minutes)} minutes${p.start ? '' : ' a month'}` : null,
].filter(Boolean).join(' · ') || 'No end date yet'

export function ApiPricingPage() {
  const q = useQuery({ queryKey: ['tts-pricing'], queryFn: () => http<Pricing>('/swarvo-api/pricing') })
  const p = q.data
  return (
    <>
      <PageHeader title="Pricing" subtitle="Swarvo TTS 3 is billed by the length of the audio it makes." />
      {!p ? <Card className="p-8 text-sm text-soft">Loading…</Card> : <>
        {p.promos.map((x) => (
          <Card key={x.name} className="mb-4 flex flex-wrap items-center gap-4 border-accent/30 bg-accent-soft/50 p-5">
            <Sparkles size={20} className="text-accent" />
            <div className="min-w-0 flex-1"><div className="text-sm font-semibold">{x.name}</div><div className="text-xs text-soft">{terms(x)}</div></div>
            <div className="num text-[22px] font-semibold">{inr(x.rate)}<span className="ml-1 text-xs font-normal text-soft">/ min</span></div>
          </Card>))}
        <div className="grid gap-4 sm:grid-cols-3">
          <Card className="p-5"><div className="text-[13px] text-soft">Your price now</div><div className="num mt-2 text-[28px] font-semibold leading-none">{inr(p.your_rate)}<span className="ml-1 text-sm font-normal text-soft">/ min</span></div><div className="mt-2 text-xs text-soft">{p.your_promo ?? 'From the price steps below'}</div></Card>
          <Card className="p-5"><div className="text-[13px] text-soft">Lowest regular price</div><div className="num mt-2 text-[28px] font-semibold leading-none">{inr(Math.min(...p.steps.map((s) => s.rate)))}<span className="ml-1 text-sm font-normal text-soft">/ min</span></div><div className="mt-2 text-xs text-soft">As your usage grows</div></Card>
          <Card className="p-5"><div className="text-[13px] text-soft">Your usage this month</div><div className="num mt-2 text-[28px] font-semibold leading-none">{nf(p.your_minutes)}<span className="ml-1 text-sm font-normal text-soft">min</span></div><div className="mt-2 text-xs text-soft">Resets on the 1st</div></Card>
        </div>
        <Card className="mt-4 overflow-hidden">
          <div className="border-b px-5 py-4"><h3 className="text-[15px] font-semibold">Price steps</h3><p className="mt-0.5 text-[13px] text-soft">The more speech you make in a month, the lower the price per minute.</p></div>
          <table className="w-full text-sm"><thead className="border-b"><tr>{['Minutes a month', 'Price per minute'].map((h, i) => <th key={h} className={cn('px-5 py-2.5 text-xs font-medium text-soft', i === 1 ? 'text-right' : 'text-left')}>{h}</th>)}</tr></thead>
            <tbody>{p.steps.map((s, i) => { const next = p.steps[i + 1]; return <tr key={s.from_minutes} className="border-b last:border-0 hover:bg-muted/30"><td className="num px-5 py-3.5">{next ? `${nf(s.from_minutes)} to ${nf(next.from_minutes)}` : `${nf(s.from_minutes)}+`}</td><td className="num px-5 py-3.5 text-right font-semibold">{inr(s.rate)}</td></tr> })}</tbody></table>
        </Card>
        <p className="mt-6 flex items-center gap-1.5 text-xs text-soft"><Volume2 size={12} />Charged from the money in your wallet. Add some on the <Link to="/billing" className="font-medium text-accent underline underline-offset-2">Billing</Link> page.</p>
      </>}
    </>
  )
}
