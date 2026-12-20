/** Swarvo API documentation. Keep it in step with api/product/public_api.py. */
import * as React from 'react'
import { Link } from 'react-router-dom'
import { Button } from '@/components/ui'
import { CodeBlock, PageHeader } from '@/components/shared'
import { Key } from '@/components/icons'
import { API_URL } from '@/lib/api/env'
import { cn } from '@/lib/utils'

// The public API lives at /api/v1/public, next to (not under) the app's own /api/v1/product.
const base = () => (API_URL.startsWith('http') ? API_URL : `${window.location.origin}${API_URL}`).replace(/\/product\/?$/, '')

const NAV = [
  { group: 'Getting started', items: [['introduction', 'Introduction'], ['quickstart', 'Quickstart'], ['authentication', 'Authentication']] },
  { group: 'Text to speech', items: [['create-speech', 'Create speech'], ['stream-speech', 'Stream speech'], ['languages', 'Languages'], ['openai', 'OpenAI format'], ['list-voices', 'List voices']] },
  { group: 'Agents and calls', items: [['whoami', 'Who am I'], ['list-agents', 'List agents'], ['list-calls', 'List calls'], ['get-call', 'Get a call']] },
  { group: 'Reference', items: [['errors', 'Errors'], ['limits', 'Rate limits'], ['billing', 'Billing'], ['webhooks', 'Webhooks']] },
]

const code = 'rounded bg-muted px-1.5 py-0.5 font-mono text-[12px] text-ink'
const C = ({ children }: { children: React.ReactNode }) => <code className={code}>{children}</code>

function Samples({ items }: { items: Record<string, string> }) {
  const names = Object.keys(items)
  const [on, setOn] = React.useState(names[0])
  return (
    <div>
      <div className="mb-2 flex gap-1">{names.map((n) => <button key={n} type="button" onClick={() => setOn(n)} className={cn('rounded-lg px-3 py-1 text-xs font-medium transition', on === n ? 'bg-muted text-ink' : 'text-soft hover:text-ink')}>{n}</button>)}</div>
      <CodeBlock code={items[on]} />
    </div>
  )
}

function Params({ title, rows }: { title: string; rows: [name: string, type: string, need: string, text: React.ReactNode][] }) {
  return (
    <div>
      <h4 className="text-[13px] font-semibold">{title}</h4>
      <dl className="mt-2 divide-y border-y">{rows.map(([name, type, need, text]) => (
        <div key={name} className="py-3">
          <dt className="flex flex-wrap items-baseline gap-2"><code className="font-mono text-[13px] font-semibold">{name}</code><span className="text-xs text-soft">{type}</span><span className={cn('text-[11px] font-medium', need === 'required' ? 'text-bad' : 'text-soft')}>{need}</span></dt>
          <dd className="mt-1 text-[13px] leading-relaxed text-soft">{text}</dd>
        </div>))}</dl>
    </div>
  )
}

function Section({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section id={id} className="scroll-mt-6 border-b py-10 first:pt-0 last:border-0">
      <h2 className="text-[22px] font-semibold tracking-[-0.02em]">{title}</h2>
      <div className="mt-4 space-y-5 text-sm leading-relaxed text-soft">{children}</div>
    </section>
  )
}

function Endpoint({ method, path }: { method: 'GET' | 'POST'; path: string }) {
  return (
    <div className="flex items-center gap-3 overflow-x-auto rounded-xl border bg-surface px-4 py-2.5">
      <span className={cn('rounded-md px-2 py-0.5 text-[11px] font-bold', method === 'GET' ? 'bg-ok/10 text-ok' : 'bg-accent/10 text-accent')}>{method}</span>
      <code className="whitespace-nowrap font-mono text-[13px] text-ink">{path}</code>
    </div>
  )
}

const get = (path: string, key = 'sk_live_xxxxxxxx') => ({
  cURL: `curl "${base()}${path}" \\\n  -H "Authorization: Bearer ${key}"`,
  Python: `import requests\n\nr = requests.get(\n    "${base()}${path}",\n    headers={"Authorization": "Bearer ${key}"},\n    timeout=30,\n)\nr.raise_for_status()\nprint(r.json())`,
  'Node.js': `const res = await fetch("${base()}${path}", {\n  headers: { Authorization: "Bearer ${key}" },\n});\nif (!res.ok) throw new Error(await res.text());\nconsole.log(await res.json());`,
})

const speech = () => ({
  cURL: `curl -X POST "${base()}/public/tts" \\\n  -H "Authorization: Bearer $SWARVO_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{\n    "text": "Namaste! Aaj main aapki kaise madad kar sakti hoon?",\n    "voice": "Ahana",\n    "lang": "hi",\n    "mode": "chat",\n    "speed": 1.0\n  }' \\\n  --fail --output speech.wav`,
  Python: `import os\nimport requests\n\nr = requests.post(\n    "${base()}/public/tts",\n    headers={"Authorization": f"Bearer {os.environ['SWARVO_API_KEY']}"},\n    json={\n        "text": "Namaste! Aaj main aapki kaise madad kar sakti hoon?",\n        "voice": "Ahana",\n        "lang": "hi",\n        "mode": "chat",\n        "speed": 1.0,\n    },\n    timeout=130,\n)\nr.raise_for_status()\n\nwith open("speech.wav", "wb") as f:\n    f.write(r.content)\n\nprint(r.headers["X-Audio-Seconds"], "seconds, cost", r.headers["X-Cost"])`,
  'Node.js': `import { writeFile } from "node:fs/promises";\n\nconst res = await fetch("${base()}/public/tts", {\n  method: "POST",\n  headers: {\n    Authorization: \`Bearer \${process.env.SWARVO_API_KEY}\`,\n    "Content-Type": "application/json",\n  },\n  body: JSON.stringify({\n    text: "Namaste! Aaj main aapki kaise madad kar sakti hoon?",\n    voice: "Ahana",\n    lang: "hi",\n    mode: "chat",\n    speed: 1.0,\n  }),\n});\nif (!res.ok) throw new Error(await res.text());\n\nawait writeFile("speech.wav", Buffer.from(await res.arrayBuffer()));`,
})

const streamSpeech = () => ({
  cURL: `curl -N -X POST "${base()}/public/tts/stream" \\\n  -H "Authorization: Bearer $SWARVO_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{\n    "text": "Namaste! Aaj main aapki kaise madad kar sakti hoon?",\n    "voice": "Ahana",\n    "lang": "hi"\n  }' \\\n  | ffplay -f s16le -ar 24000 -ac 1 -nodelay -`,
  Python: `import os\nimport requests\n\nwith requests.post(\n    "${base()}/public/tts/stream",\n    headers={"Authorization": f"Bearer {os.environ['SWARVO_API_KEY']}"},\n    json={"text": "Namaste! Aaj main aapki kaise madad kar sakti hoon?", "voice": "Ahana", "lang": "hi"},\n    stream=True,\n    timeout=60,\n) as r:\n    r.raise_for_status()\n    for chunk in r.iter_content(chunk_size=4800):\n        play(chunk)  # 16-bit mono PCM at 24000 Hz: hand it to your audio output or phone call`,
  'Node.js': `const res = await fetch("${base()}/public/tts/stream", {\n  method: "POST",\n  headers: {\n    Authorization: \`Bearer \${process.env.SWARVO_API_KEY}\`,\n    "Content-Type": "application/json",\n  },\n  body: JSON.stringify({ text: "Namaste! Aaj main aapki kaise madad kar sakti hoon?", voice: "Ahana", lang: "hi" }),\n});\nif (!res.ok) throw new Error(await res.text());\n\nfor await (const chunk of res.body) {\n  play(chunk); // 16-bit mono PCM at 24000 Hz\n}`,
})

const openai = () => ({
  Python: `from openai import OpenAI\n\nclient = OpenAI(\n    api_key="sk_tts_xxxxxxxx",  # your Swarvo key\n    base_url="${base()}/public",\n)\n\nwith client.audio.speech.with_streaming_response.create(\n    model="swarvo-tts-3",\n    voice="Ahana",\n    input="Namaste! Aaj main aapki kaise madad kar sakti hoon?",\n    response_format="wav",  # "wav" = finished file, "pcm" = live audio\n    extra_body={"language": "hi"},\n) as response:\n    response.stream_to_file("speech.wav")`,
  'Node.js': `import OpenAI from "openai";\nimport { writeFile } from "node:fs/promises";\n\nconst client = new OpenAI({\n  apiKey: process.env.SWARVO_API_KEY,\n  baseURL: "${base()}/public",\n});\n\nconst res = await client.audio.speech.create({\n  model: "swarvo-tts-3",\n  voice: "Ahana",\n  input: "Namaste! Aaj main aapki kaise madad kar sakti hoon?",\n  response_format: "wav",\n  language: "hi", // extra Swarvo field\n});\nawait writeFile("speech.wav", Buffer.from(await res.arrayBuffer()));`,
  cURL: `curl -X POST "${base()}/public/audio/speech" \\\n  -H "Authorization: Bearer $SWARVO_API_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{\n    "model": "swarvo-tts-3",\n    "voice": "Ahana",\n    "input": "Namaste! Aaj main aapki kaise madad kar sakti hoon?",\n    "response_format": "wav",\n    "language": "hi"\n  }' \\\n  --fail --output speech.wav`,
})

const LANGUAGES: [string, string][] = [['hi', 'Hindi'], ['en', 'English'], ['bn', 'Bengali'], ['ta', 'Tamil'], ['te', 'Telugu'], ['mr', 'Marathi'], ['gu', 'Gujarati'], ['kn', 'Kannada'], ['ml', 'Malayalam'], ['pa', 'Punjabi'], ['or', 'Odia'], ['as', 'Assamese']]

const ERRORS: [string, string, string][] = [
  ['400', 'empty_text', 'The text is only whitespace.'],
  ['400', 'bad_choice', 'Unknown voice, language or mode.'],
  ['401', 'bad_api_key', 'The key is missing, wrong, revoked, or the wrong type for this endpoint.'],
  ['402', 'low_balance', 'Your wallet balance is too low for this request. Add money and retry.'],
  ['403', 'coming_soon', 'Swarvo TTS 3 has not been enabled for your workspace.'],
  ['403', 'product_not_enabled', 'The Swarvo API is not switched on for this account.'],
  ['404', 'call_not_found', 'No call with that id in this workspace and environment.'],
  ['422', '—', 'A field is missing, has the wrong type or is out of range. detail lists each problem.'],
  ['429', '—', 'Rate limit reached. detail is a plain message. Wait and retry.'],
  ['502', 'tts_unavailable', 'The voice engine could not produce audio. Safe to retry with backoff.'],
]

export function ApiDocsPage() {
  const [active, setActive] = React.useState('introduction')
  React.useEffect(() => {
    const seen = new IntersectionObserver((es) => { const hit = es.find((e) => e.isIntersecting); if (hit) setActive(hit.target.id) }, { rootMargin: '0px 0px -70% 0px' })
    NAV.forEach((g) => g.items.forEach(([id]) => { const el = document.getElementById(id); if (el) seen.observe(el) }))
    return () => seen.disconnect()
  }, [])
  const go = (id: string) => { setActive(id); document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' }) }
  return (
    <>
      <PageHeader title="API documentation" subtitle="Version 1" actions={<Link to="/swarvo-api/keys"><Button variant="primary"><Key size={15} />Get an API key</Button></Link>} />
      <div className="grid gap-10 lg:grid-cols-[200px_minmax(0,1fr)]">
        <nav aria-label="Documentation" className="hidden self-start lg:sticky lg:top-4 lg:block">
          {NAV.map((g) => (
            <div key={g.group} className="mb-6">
              <div className="mb-1.5 px-3 text-[11px] font-semibold uppercase tracking-wider text-soft">{g.group}</div>
              {g.items.map(([id, label]) => <button key={id} type="button" onClick={() => go(id)} className={cn('block w-full rounded-lg px-3 py-1.5 text-left text-[13px] transition', active === id ? 'bg-muted font-medium text-ink' : 'text-soft hover:text-ink')}>{label}</button>)}
            </div>))}
        </nav>
        <div className="min-w-0 max-w-3xl pb-24">
          <Section id="introduction" title="Introduction">
            <p>The Swarvo API is a REST API served over HTTPS. Use it to generate speech with Swarvo TTS 3 and to read the agents and calls in your workspace.</p>
            <p>Requests and responses are JSON, except speech, which is returned as WAV audio. All paths on this page are relative to the base URL:</p>
            <CodeBlock code={base()} />
          </Section>

          <Section id="quickstart" title="Quickstart">
            <ol className="list-decimal space-y-2 pl-5">
              <li>Create a key on the <Link to="/swarvo-api/keys" className="font-medium text-accent hover:underline">API keys</Link> page and copy it. It is shown once.</li>
              <li>Make sure your wallet has a balance on the <Link to="/billing" className="font-medium text-accent hover:underline">Billing</Link> page.</li>
              <li>Store the key as an environment variable named <C>SWARVO_API_KEY</C>.</li>
              <li>Send your first request. It saves the audio as <C>speech.wav</C>.</li>
            </ol>
            <Samples items={speech()} />
          </Section>

          <Section id="authentication" title="Authentication">
            <p>Send your key as a bearer token on every request:</p>
            <CodeBlock code="Authorization: Bearer <your key>" />
            <Params title="Key types" rows={[
              ['sk_tts_…', 'Text to speech', '', <>Generates speech and spends from your wallet. Cannot read agents or calls. Create it on the <Link to="/swarvo-api/keys" className="text-accent hover:underline">API keys</Link> page.</>],
              ['sk_live_…', 'Read only', '', <>Reads live agents and calls. Create it on the <Link to="/developers" className="text-accent hover:underline">Developers</Link> page in Live mode.</>],
              ['sk_test_…', 'Read only', '', <>Reads test agents and practice calls. Create it on the <Link to="/developers" className="text-accent hover:underline">Developers</Link> page in Test mode.</>],
            ]} />
            <p>Keys are secrets. Call the API from your server, never from a browser or a mobile app, and revoke a key as soon as you suspect it has leaked.</p>
          </Section>

          <Section id="create-speech" title="Create speech">
            <Endpoint method="POST" path="/public/tts" />
            <p>Converts text to audio. Requires an <C>sk_tts_</C> key.</p>
            <Params title="Body" rows={[
              ['text', 'string', 'required', 'The text to speak. 1 to 1,000 characters. Split longer text into several requests.'],
              ['voice', 'string', 'required', <>A voice name from <button type="button" onClick={() => go('list-voices')} className="text-accent hover:underline">List voices</button>, for example <C>Ahana</C>. Case sensitive.</>],
              ['lang', 'string', 'optional', <>A language code, for example <C>hi</C> or <C>ta</C>. See <button type="button" onClick={() => go('languages')} className="text-accent hover:underline">Languages</button> for all 12. Default <C>hi</C>.</>],
              ['mode', 'string', 'optional', <><C>chat</C> for conversational delivery with natural pauses, or <C>read</C> for even narration. Default <C>chat</C>.</>],
              ['speed', 'number', 'optional', <>Playback speed from <C>0.7</C> to <C>1.5</C>. Default <C>1.0</C>.</>],
            ]} />
            <Samples items={speech()} />
            <Params title="Response headers" rows={[
              ['Content-Type', 'string', '', <>Always <C>audio/wav</C>. The body is the audio file.</>],
              ['X-Audio-Seconds', 'number', '', 'Length of the generated audio, in seconds.'],
              ['X-Cost', 'number', '', 'Amount charged to your wallet for this request, in INR.'],
            ]} />
          </Section>

          <Section id="stream-speech" title="Stream speech">
            <Endpoint method="POST" path="/public/tts/stream" />
            <p>Same as Create speech, but audio starts coming back while it is still being made, so you can play the first words in a fraction of a second. Use this for live conversations, phone calls and anything an end user waits on. Requires an <C>sk_tts_</C> key.</p>
            <p>The body takes the same fields as Create speech. The response is not a file: it is a continuous stream of raw audio.</p>
            <Params title="Response" rows={[
              ['Content-Type', 'string', '', <><C>audio/L16; rate=24000; channels=1</C>.</>],
              ['Audio format', 'bytes', '', <>Raw 16-bit signed little-endian PCM, mono, 24000 Hz. No header. To save it as a file, add a 44-byte WAV header, or pipe it to <C>ffmpeg</C>.</>],
              ['X-Sample-Rate', 'number', '', <>Always <C>24000</C>.</>],
            ]} />
            <Samples items={streamSpeech()} />
            <p><strong>Billing.</strong> You are charged for the audio that was actually sent, by its length, at the same price per minute as Create speech. If you close the connection early to cut speech off, you pay only for what you received. The charge is applied when the stream ends, so there is no <C>X-Cost</C> header here: see your usage under Swarvo API, Usage.</p>
            <p><strong>Errors.</strong> Problems found before audio starts (bad key, bad voice, low balance, engine unavailable) come back as a normal error with the same codes as Create speech. Once audio is flowing, a failure simply ends the stream early.</p>
          </Section>

          <Section id="languages" title="Languages">
            <p>Swarvo TTS 3 speaks 12 languages. Pass the code as <C>lang</C> (or <C>language</C> in the OpenAI format) on any speech request. The language and the voice are chosen separately; try a few voices to find the one you like best in each language. In the app, an agent speaks the first language you pick for it on its Voice tab, so a Tamil agent talks in Tamil.</p>
            <div className="overflow-hidden rounded-xl border">
              <table className="w-full text-left text-sm">
                <thead className="bg-muted/50"><tr><th className="px-4 py-2 font-medium">Code</th><th className="px-4 py-2 font-medium">Language</th></tr></thead>
                <tbody className="divide-y">{LANGUAGES.map(([c, n]) => <tr key={c}><td className="px-4 py-2"><C>{c}</C></td><td className="px-4 py-2">{n}</td></tr>)}</tbody>
              </table>
            </div>
            <p>Write the text in the language's own script (Devanagari for Hindi, Tamil script for Tamil, and so on) for the most natural result. Mixing a language with English words in Latin letters works too. The list is also returned by <button type="button" onClick={() => go('list-voices')} className="text-accent hover:underline">List voices</button>.</p>
          </Section>

          <Section id="openai" title="OpenAI format">
            <Endpoint method="POST" path="/public/audio/speech" />
            <p>The same speech, in the shape of OpenAI's text-to-speech API, so code written for OpenAI works by changing two settings: the <C>base_url</C> and the key. Use your <C>sk_tts_</C> key and set the base URL to <C>{base()}/public</C>.</p>
            <Params title="Body" rows={[
              ['model', 'string', 'optional', <>Accepted for compatibility. Use <C>swarvo-tts-3</C>.</>],
              ['input', 'string', 'required', 'The text to speak. 1 to 1,000 characters.'],
              ['voice', 'string', 'required', <>A Swarvo voice name such as <C>Ahana</C>. Not case sensitive here. OpenAI's own names (alloy, nova...) are not available.</>],
              ['response_format', 'string', 'optional', <><C>wav</C> returns the finished file (default). <C>pcm</C> streams raw 16-bit mono 24000 Hz audio while it is made, like Stream speech. mp3, opus, aac and flac are not offered, and OpenAI's SDK defaults to mp3, so always set this.</>],
              ['speed', 'number', 'optional', <>0.7 to 1.5. Values outside are clamped. Default <C>1.0</C>.</>],
              ['language', 'string', 'optional', <>Swarvo extra: a code from <button type="button" onClick={() => go('languages')} className="text-accent hover:underline">Languages</button>. Default <C>hi</C>. In the OpenAI SDKs pass it with <C>extra_body</C> (Python) or as an extra field (Node).</>],
              ['mode', 'string', 'optional', <>Swarvo extra: <C>chat</C> (natural pauses, default) or <C>read</C> (even narration).</>],
            ]} />
            <Samples items={openai()} />
            <p>Billing, the 1,000-character limit, rate limits and errors are the same as Create speech. Fields OpenAI has that we don't use (such as <C>instructions</C>) are ignored.</p>
          </Section>

          <Section id="list-voices" title="List voices">
            <Endpoint method="GET" path="/public/tts/voices" />
            <p>Returns the voice names and language codes accepted by Create speech. Requires an <C>sk_tts_</C> key. You can also <Link to="/swarvo-api/voices" className="text-accent hover:underline">listen to the voices</Link>.</p>
            <Samples items={get('/public/tts/voices', 'sk_tts_xxxxxxxx')} />
            <CodeBlock json code={`{\n  "voices": ["Abhay", "Ahana", "Akshat", "..."],\n  "languages": [\n    { "code": "hi", "name": "Hindi" },\n    { "code": "en", "name": "English" },\n    { "code": "bn", "name": "Bengali" },\n    "..."\n  ]\n}`} />
          </Section>

          <Section id="whoami" title="Who am I">
            <Endpoint method="GET" path="/public/me" />
            <p>Returns the workspace and environment a read key belongs to. Useful for checking a key works.</p>
            <Samples items={get('/public/me')} />
            <CodeBlock json code={`{\n  "workspace": "ws_8f3k2m",\n  "environment": "live"\n}`} />
          </Section>

          <Section id="list-agents" title="List agents">
            <Endpoint method="GET" path="/public/agents" />
            <p>Returns the agents available in the key's environment.</p>
            <Samples items={get('/public/agents')} />
            <CodeBlock json code={`[\n  {\n    "id": "ag_4d9x1c",\n    "name": "Front desk",\n    "status": "live"\n  }\n]`} />
          </Section>

          <Section id="list-calls" title="List calls">
            <Endpoint method="GET" path="/public/calls" />
            <p>Returns calls, newest first, one page at a time.</p>
            <Params title="Query parameters" rows={[
              ['page', 'integer', 'optional', <>Page number, starting at <C>1</C>.</>],
              ['limit', 'integer', 'optional', <>Calls per page, up to <C>100</C>. Default <C>25</C>.</>],
              ['agent', 'string', 'optional', <>Only return calls handled by this agent id.</>],
            ]} />
            <Samples items={get('/public/calls?page=1&limit=25')} />
            <CodeBlock json code={`{\n  "calls": [\n    {\n      "id": "cl_7h2n5q",\n      "caller": "Asha",\n      "duration": 84,\n      "outcome": "booked"\n    }\n  ],\n  "total": 1,\n  "page": 1,\n  "limit": 25\n}`} />
            <p>The example shows the most used fields.</p>
          </Section>

          <Section id="get-call" title="Get a call">
            <Endpoint method="GET" path="/public/calls/{id}" />
            <p>Returns one call with its transcript, summary and recording link.</p>
            <Params title="Path parameters" rows={[['id', 'string', 'required', <>The call id, for example <C>cl_7h2n5q</C>.</>]]} />
            <Samples items={get('/public/calls/cl_7h2n5q')} />
            <CodeBlock json code={`{\n  "id": "cl_7h2n5q",\n  "turns": [ ... ],\n  "summary": "Asha booked a cleaning for Friday at 4 PM.",\n  "audio_url": "https://..."\n}`} />
          </Section>

          <Section id="errors" title="Errors">
            <p>The API uses standard HTTP status codes. Errors raised by Swarvo include a stable <C>code</C> to branch on and a <C>message</C> for people:</p>
            <CodeBlock json code={`{\n  "detail": {\n    "code": "low_balance",\n    "message": "Your wallet balance is too low for this. Add money on the Billing page and try again."\n  }\n}`} />
            <div className="overflow-x-auto"><table className="w-full text-[13px]">
              <thead className="border-b text-left text-xs"><tr><th className="py-2 pr-4 font-medium">Status</th><th className="py-2 pr-4 font-medium">Code</th><th className="py-2 font-medium">Meaning</th></tr></thead>
              <tbody>{ERRORS.map(([s, c, m]) => <tr key={s + c} className="border-b align-top last:border-0"><td className="num py-2.5 pr-4 font-medium text-ink">{s}</td><td className="py-2.5 pr-4 font-mono text-xs text-ink">{c}</td><td className="py-2.5">{m}</td></tr>)}</tbody>
            </table></div>
          </Section>

          <Section id="limits" title="Rate limits">
            <p>Each key can make <b className="text-ink">120 requests per minute</b>. Requests over the limit get a <C>429</C>. Retry with exponential backoff, for example after 1, 2, 4 and then 8 seconds.</p>
            <p>A single speech request accepts up to <b className="text-ink">1,000 characters</b>.</p>
          </Section>

          <Section id="billing" title="Billing">
            <p>Speech is billed by the length of the generated audio, at your current price per minute, and charged to the money balance in your wallet. Free calling minutes do not apply. Reading agents and calls is free.</p>
            <p>See your price and any running offers on <Link to="/swarvo-api/pricing" className="text-accent hover:underline">Pricing</Link>, and what you have spent on <Link to="/swarvo-api/usage" className="text-accent hover:underline">Usage</Link>.</p>
          </Section>

          <Section id="webhooks" title="Webhooks">
            <p>Swarvo can send a signed <C>POST</C> to your server for these events: <C>call.started</C>, <C>call.ended</C>, <C>tool.failed</C> and <C>campaign.completed</C>. Add an endpoint on the <Link to="/developers" className="text-accent hover:underline">Developers</Link> page.</p>
            <CodeBlock json code={`{\n  "id": "evt_...",\n  "type": "call.ended",\n  "created": "2026-12-17T10:42:11+00:00",\n  "environment": "live",\n  "data": {\n    "call_id": "cl_7h2n5q",\n    "agent_id": "ag_4d9x1c",\n    "duration": 84,\n    "outcome": "booked"\n  }\n}`} />
            <p>Every delivery has a signature header in the form <C>t=&lt;timestamp&gt;,v1=&lt;signature&gt;</C>, where the signature is the HMAC-SHA256 of <C>{'<timestamp>.<raw body>'}</C> using your webhook secret. Verify it before trusting the payload. Reply with any <C>2xx</C>; failed deliveries are retried with backoff, up to 6 attempts.</p>
          </Section>
        </div>
      </div>
    </>
  )
}
