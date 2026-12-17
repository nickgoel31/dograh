import * as React from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, BookOpen, CheckCircle2, Code2, Coins, Key, MessageCircle, Mic, Sparkles, Terminal } from '@/components/icons'
import { Badge, Button, Card, Chip, Select, Slider, Tab, TabPanel, Tabs, TabsList, Textarea } from '@/components/ui'
import { toast } from 'sonner'
import { CodeBlock, PageHeader } from '@/components/shared'
import { MeshBadge } from '@/layout/Shell'
import { http } from '@/lib/api/http'
import { API_URL } from '@/lib/api/env'
import { cn } from '@/lib/utils'

const base = () => (API_URL.startsWith('http') ? API_URL : `${window.location.origin}${API_URL}`).replace(/\/product\/?$/, '')

/* ---------- Chat agents: coming soon ---------- */
export function ChatAgentsPage() {
  const items = [
    ['Answer on your website and WhatsApp', 'One agent, many channels, the same knowledge as your voice agents.'],
    ['Hand over to a person', 'Pass a chat to your team with the whole conversation attached.'],
    ['Book, look up and follow up', 'The same tools and integrations your voice agents already use.'],
  ]
  return (
    <div className="mx-auto flex min-h-[calc(100dvh-11rem)] max-w-2xl flex-col items-center justify-center py-8 text-center">
      <MeshBadge className="h-16 w-16 rounded-full"><MessageCircle size={26} /></MeshBadge>
      <Badge className="mt-6">Coming soon</Badge>
      <h1 className="mt-4 text-[34px] font-semibold leading-tight tracking-[-0.03em]">Swarvo Chat Agents</h1>
      <p className="mt-3 max-w-lg text-[15px] text-soft">Everything your voice agents do, as text chat for your website and messaging apps. We are building it now.</p>
      <div className="mt-8 grid w-full gap-3 text-left sm:grid-cols-3">
        {items.map(([t, d]) => <Card key={t} className="p-4"><div className="text-[13.5px] font-semibold">{t}</div><div className="mt-1 text-xs leading-snug text-soft">{d}</div></Card>)}
      </div>
      <p className="mt-8 text-sm text-soft">Want early access? Write to us from the <Link to="/help" className="font-medium text-accent underline underline-offset-2">Help</Link> page.</p>
    </div>
  )
}

/* ---------- Swarvo API: overview ---------- */
export function ApiOverviewPage() {
  const [lang, setLang] = React.useState('curl')
  const sample = 'sk_tts_xxxxxxxx'
  const code: Record<string, string> = {
    curl: `curl -X POST ${base()}/public/tts \\\n  -H "Authorization: Bearer ${sample}" \\\n  -H "Content-Type: application/json" \\\n  -d '{"text":"Namaste!","voice":"Ahana","lang":"hi"}' \\\n  --output speech.wav`,
    node: `const res = await fetch('${base()}/public/tts', {\n  method: 'POST',\n  headers: { Authorization: 'Bearer ${sample}', 'Content-Type': 'application/json' },\n  body: JSON.stringify({ text: 'Namaste!', voice: 'Ahana', lang: 'hi' }),\n})\nawait require('fs/promises').writeFile('speech.wav', Buffer.from(await res.arrayBuffer()))`,
    python: `import requests\n\nr = requests.post('${base()}/public/tts',\n    headers={'Authorization': 'Bearer ${sample}'},\n    json={'text': 'Namaste!', 'voice': 'Ahana', 'lang': 'hi'})\nr.raise_for_status()\nopen('speech.wav', 'wb').write(r.content)`,
  }
  const cards = [
    { to: '/swarvo-api/keys', icon: Key, t: 'API keys', d: 'Create a key and call Swarvo TTS 3 from your own app.' },
    { to: '/swarvo-api/docs', icon: BookOpen, t: 'Documentation', d: 'Every endpoint with an example you can copy.' },
    { to: '/swarvo-api/text-to-speech', icon: Mic, t: 'Text to speech', d: 'Type text and hear it in Swarvo TTS 3.' },
    { to: '/swarvo-api/models', icon: Sparkles, t: 'Models', d: 'Swarvo TTS 3, our own text to speech model.' },
    { to: '/swarvo-api/pricing', icon: Coins, t: 'Pricing', d: 'What Swarvo TTS 3 costs, and any offers running now.' },
  ]
  return (
    <>
      <PageHeader title="Swarvo API" subtitle="Text to speech and more, for your own apps." actions={<Link to="/swarvo-api/keys"><Button variant="primary"><Key size={15} />Create an API key</Button></Link>} />
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {cards.map((c) => (
          <Link key={c.to} to={c.to} {...(c.to.startsWith('http') ? { target: '_blank', rel: 'noopener noreferrer' } : {})} className="group rounded-2xl border bg-surface p-5 transition hover:bg-muted/40">
            <c.icon size={18} className="text-soft group-hover:text-ink" />
            <div className="mt-4 flex items-center gap-1.5 text-[14px] font-semibold">{c.t}<ArrowRight size={13} className="text-soft opacity-0 transition group-hover:opacity-100" /></div>
            <p className="mt-1 text-[13px] leading-snug text-soft">{c.d}</p>
          </Link>))}
      </div>
      <Card className="mt-6 p-6">
        <h3 className="text-[15px] font-semibold">Quick start</h3>
        <p className="mt-1 text-[13px] text-soft">Create a key on the API keys page, then send it as a bearer token. You get the audio back as a WAV file.</p>
        <Tabs value={lang} onValueChange={setLang} className="mt-4"><TabsList>{[['curl', 'cURL'], ['node', 'Node'], ['python', 'Python']].map(([v, l]) => <Tab key={v} value={v}>{l}</Tab>)}</TabsList>
          {Object.entries(code).map(([k, v]) => <TabPanel key={k} value={k}><CodeBlock code={v} /></TabPanel>)}</Tabs>
        <div className="mt-4 flex flex-wrap gap-x-6 gap-y-2 text-[13px] text-soft">
          <span>Base address <code className="rounded bg-muted px-1.5 py-0.5 text-ink">{base()}</code></span>
          <span>Limit <b className="text-ink">120 requests a minute</b> per key</span>
        </div>
      </Card>
    </>
  )
}

/* ---------- Swarvo API: models ---------- */
export function ApiModelsPage() {
  const facts = [['Type', 'Text to speech'], ['Languages', 'Hindi and English'], ['Output', 'WAV audio']]
  return (
    <>
      <PageHeader title="Models" subtitle="Our own models, available through the Swarvo API." />
      <Card className="relative overflow-hidden p-6 sm:p-8">
        <div className="pointer-events-none absolute -right-16 -top-20 h-56 w-56 rounded-full bg-[#22d3ee]/20 blur-3xl" aria-hidden />
        <div className="pointer-events-none absolute -bottom-24 right-10 h-56 w-56 rounded-full bg-[#8b5cf6]/15 blur-3xl" aria-hidden />
        <div className="relative flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-center gap-4">
            <MeshBadge className="h-14 w-14 rounded-2xl"><Mic size={22} /></MeshBadge>
            <div><h2 className="text-[22px] font-semibold tracking-[-0.02em]">Swarvo TTS 3</h2><p className="mt-0.5 text-sm text-soft">Natural, fast text to speech for voice agents and apps.</p></div>
          </div>
          </div>
        <dl className="relative mt-6 grid gap-4 sm:grid-cols-3">{facts.map(([k, v]) => <div key={k} className="rounded-xl border bg-surface/70 p-4"><dt className="text-xs text-soft">{k}</dt><dd className="mt-1 text-[14px] font-medium">{v}</dd></div>)}</dl>
        <div className="relative mt-6 flex flex-wrap gap-2">
          <Link to="/swarvo-api/text-to-speech"><Button variant="primary">Try it</Button></Link>
          <Link to="/swarvo-api/pricing"><Button>See pricing</Button></Link>
          <Link to="/help"><Button>Ask for early access</Button></Link>
        </div>
      </Card>
    </>
  )
}

