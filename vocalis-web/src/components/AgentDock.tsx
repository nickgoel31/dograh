import * as React from 'react'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowUp, Check, Loader2, Mic, Sparkles, X } from '@/components/icons'
import { Rich } from '@/layout/Shell'
import { http } from '@/lib/api/http'
import { cn } from '@/lib/utils'
import { execute, LABEL, clip, refreshAgents, type Call, type Msg } from '@/pages/AssistantHome'

type Line =
  | { k: 'user'; text: string }
  | { k: 'ai'; text: string }
  | { k: 'act'; id: string; call: Call; status: 'running' | 'done' | 'failed' | 'pending' | 'skipped'; note?: string }

// The chat of each agent survives switching tabs or closing the dock.
const MEMORY = new Map<string, { lines: Line[]; history: Msg[] }>()
const SpeechRec = typeof window !== 'undefined' ? ((window as any).SpeechRecognition || (window as any).webkitSpeechRecognition) : undefined

const IDEAS = [
  { t: 'Sound more human', p: 'Rewrite the script so it sounds like a real, warm person, not a robot.' },
  { t: 'Pick the best voice', p: 'Change the voice to the best recommended one for this agent.' },
  { t: 'Shorter answers', p: 'Make the replies shorter and more to the point.' },
  { t: 'Add FAQs', p: 'Help me add common questions and answers to this agent.' },
]

const CSS = `
@keyframes ad-float{0%,100%{transform:translateY(0)}50%{transform:translateY(-3px)}}
@keyframes ad-spin{to{transform:rotate(360deg)}}
@keyframes ad-pulse{0%{transform:scale(.9);opacity:.55}100%{transform:scale(1.9);opacity:0}}
@keyframes ad-aurora{0%{background-position:0% 50%}100%{background-position:200% 50%}}
@keyframes ad-rise{from{opacity:0;transform:translateY(10px) scale(.98)}to{opacity:1;transform:none}}
@keyframes ad-dot{0%,80%,100%{transform:scale(.55);opacity:.4}40%{transform:scale(1);opacity:1}}
.ad-orb{background:conic-gradient(from 0deg,#6356f1,#22d3ee,#a78bfa,#6356f1);animation:ad-spin 5s linear infinite}
.ad-aurora{background:linear-gradient(90deg,#6356f1,#22d3ee,#a78bfa,#6356f1);background-size:200% 100%;animation:ad-aurora 6s linear infinite}
.ad-rise{animation:ad-rise .28s cubic-bezier(.2,.8,.2,1) both}
@media (prefers-reduced-motion:reduce){.ad-orb,.ad-aurora,.ad-rise{animation:none}}
`

/** The helper for one agent: a floating dock at the bottom of the agent page that can change this agent for the person. */
export function AgentDock({ agentId, agentName, onChanged, inFlow }: { agentId: string; agentName: string; onChanged?: () => void; inFlow?: boolean }) {
  const nav = useNavigate()
  const qc = useQueryClient()
  const mem = React.useMemo(() => { let m = MEMORY.get(agentId); if (!m) { m = { lines: [], history: [] }; MEMORY.set(agentId, m) } return m }, [agentId])
  const [lines, setLines] = React.useState<Line[]>(mem.lines)
  const [open, setOpen] = React.useState(false)
  const [text, setText] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const [listening, setListening] = React.useState(false)
  const end = React.useRef<HTMLDivElement>(null)
  const input = React.useRef<HTMLInputElement>(null)
  const rec = React.useRef<any>(null)
  const wantMic = React.useRef(false)
  const [vlang, setVlang] = React.useState<'en-IN' | 'hi-IN'>('en-IN') // the language you speak to the helper in
  const round = React.useRef(0)
  // Outside the flow canvas the dock is centred on the page area (right of the sidebar, whether it is open or collapsed), not on the window.
  const [area, setArea] = React.useState<{ left: number; width: number } | null>(null)
  React.useEffect(() => {
    if (inFlow) return
    const el = document.getElementById('app-scroll')
    if (!el) return
    const measure = () => { const r = el.getBoundingClientRect(); setArea((a) => (a && a.left === r.left && a.width === r.width ? a : { left: r.left, width: r.width })) }
    measure()
    const ro = new ResizeObserver(measure); ro.observe(el)
    window.addEventListener('resize', measure)
    const t = setInterval(measure, 400) // the sidebar animates open and closed
    return () => { ro.disconnect(); window.removeEventListener('resize', measure); clearInterval(t) }
  }, [inFlow])
  React.useEffect(() => { setLines(mem.lines); setOpen(false) }, [mem])
  React.useEffect(() => { mem.lines = lines; end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [lines, mem])
  React.useEffect(() => { if (open) setTimeout(() => input.current?.focus(), 120) }, [open])
  React.useEffect(() => () => { wantMic.current = false; try { rec.current?.stop() } catch { /* already stopped */ } }, [])
  React.useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === 'Escape' && open) setOpen(false) }
    window.addEventListener('keydown', k); return () => window.removeEventListener('keydown', k)
  }, [open])

  const patch = (id: string, p: Partial<Extract<Line, { k: 'act' }>>) => setLines((xs) => xs.map((x) => (x.k === 'act' && x.id === id ? { ...x, ...p } : x)))
  const pending = React.useRef<{ call: Call; resolve: (yes: boolean) => void }[]>([])

  const think = async (): Promise<void> => {
    const out = await http<{ reply: string; calls: Call[] }>('/assistant/plan', { method: 'POST', json: { messages: mem.history.slice(-24), page: `/agents/${agentId}` }, timeoutMs: 120000 })
    mem.history.push({ role: 'assistant', content: (out.reply || '') + (out.calls.length ? `\n[I called: ${out.calls.map((c) => c.tool).join(', ')}]` : '') })
    if (out.reply) setLines((xs) => [...xs, { k: 'ai', text: out.reply }])
    if (!out.calls.length) return
    const results: string[] = []
    for (const c of out.calls) {
      setLines((xs) => [...xs, { k: 'act', id: c.id, call: c, status: c.kind === 'write' ? 'pending' : 'running' }])
      if (c.kind === 'write') {
        const yes = await new Promise<boolean>((resolve) => { pending.current.push({ call: c, resolve }) })
        if (!yes) { patch(c.id, { status: 'skipped' }); results.push(`${c.tool}: the person chose not to do this`); continue }
        patch(c.id, { status: 'running' })
      }
      try {
        const r = await execute(c, nav)
        patch(c.id, { status: 'done' }); results.push(`${c.tool}: ${clip(r.result)}`)
        if (c.kind === 'auto' || c.kind === 'write') { void qc.invalidateQueries(); void refreshAgents(); onChanged?.() }
      } catch (e) {
        patch(c.id, { status: 'failed', note: e instanceof Error ? e.message : 'Failed' }); results.push(`${c.tool}: failed, ${e instanceof Error ? e.message : 'error'}`)
      }
    }
    if (results.length && out.calls.some((c) => c.kind !== 'ui') && round.current < 4) {
      round.current += 1
      mem.history.push({ role: 'user', content: `TOOL RESULTS\n${results.join('\n')}` })
      await think()
    }
  }

  const send = async (t: string) => {
    const msg = t.trim()
    if (!msg || busy) return
    setText(''); setOpen(true); round.current = 0
    mem.history.push({ role: 'user', content: msg.slice(0, 6000) })
    setLines((xs) => [...xs, { k: 'user', text: msg }])
    setBusy(true)
    try { await think() }
    catch (e) { setLines((xs) => [...xs, { k: 'ai', text: e instanceof Error ? e.message : 'Something went wrong. Please try again.' }]) }
    finally { setBusy(false) }
  }

  const listen = () => {
    if (listening) { wantMic.current = false; rec.current?.stop(); setListening(false); return }
    if (!SpeechRec) { toast.error('Voice typing is not supported in this browser. Try Chrome.'); return }
    wantMic.current = true
    let base = text.trim(), latest = base
    const begin = () => {
      const r = new SpeechRec()
      r.lang = vlang; r.interimResults = true; r.continuous = true
      r.onresult = (e: any) => { latest = (base + ' ' + Array.from(e.results).map((x: any) => x[0].transcript).join(' ')).trim(); setText(latest) }
      r.onend = () => { if (!wantMic.current) { setListening(false); return } base = latest; setTimeout(() => { try { begin() } catch { wantMic.current = false; setListening(false) } }, 120) }
      r.onerror = (e: any) => { if (e?.error === 'no-speech' || e?.error === 'aborted') return; wantMic.current = false; setListening(false); if (e?.error === 'not-allowed') toast.error('Allow the microphone in your browser to speak.') }
      rec.current = r; r.start()
    }
    setOpen(true); setListening(true)
    try { begin() } catch { wantMic.current = false; setListening(false) }
  }

  const askPending = pending.current.length > 0 ? lines.filter((l) => l.k === 'act' && l.status === 'pending') : []
  const decide = (yes: boolean) => { const p = pending.current.shift(); p?.resolve(yes) }

  const dock = (
    <div className={cn('pointer-events-none z-30 flex justify-center px-3', inFlow ? 'absolute inset-x-0 bottom-4' : 'fixed bottom-5')}
      style={inFlow ? undefined : area ? { left: area.left, width: area.width } : { left: 0, right: 0 }}>
      <style>{CSS}</style>
      <div className={cn('pointer-events-auto relative w-full transition-[max-width] duration-500 ease-[cubic-bezier(.2,.8,.2,1)]', open ? 'max-w-[34rem]' : 'max-w-[19rem]')}>
        {/* glow under the dock */}
        <div aria-hidden className="ad-aurora absolute -inset-x-3 -bottom-2 top-6 -z-10 rounded-[2rem] opacity-30 blur-2xl transition-opacity duration-500" style={{ opacity: open || busy ? 0.45 : 0.25 }} />
        <div className={cn('overflow-hidden rounded-[1.6rem] border bg-surface/90 shadow-[0_24px_60px_-18px_hsl(var(--shadow)/.45)] backdrop-blur-xl transition-all duration-500', busy && 'border-accent/40')}>
          {open && (
            <div className="ad-rise max-h-[min(50vh,22rem)] overflow-y-auto px-4 pb-1 pt-4">
              <div className="mb-3 flex items-center gap-2 text-[12px] font-medium text-soft">
                <span className="relative flex h-5 w-5 items-center justify-center"><span className="ad-orb absolute inset-0 rounded-full opacity-90" /><Sparkles size={11} className="relative text-white" /></span>
                Helper for {agentName}
                <button onClick={() => setOpen(false)} aria-label="Close helper" className="ml-auto rounded-full p-1 transition hover:bg-muted hover:text-ink"><X size={14} /></button>
              </div>
              {lines.length === 0 && (
                <div className="ad-rise space-y-2 pb-3">
                  <p className="text-[13.5px] leading-relaxed text-soft">Tell me what to change about <b className="text-ink">{agentName}</b> and I will do it: script, voice, tone, answers, going live.</p>
                  <div className="flex flex-wrap gap-1.5">{IDEAS.map((i) => <button key={i.t} onClick={() => void send(i.p)} className="rounded-full border bg-surface px-3 py-1.5 text-[12.5px] transition hover:-translate-y-0.5 hover:border-accent/50 hover:bg-muted">{i.t}</button>)}</div>
                </div>
              )}
              <div className="space-y-2.5 pb-2">
                {lines.map((l, i) => l.k === 'user' ? (
                  <div key={i} className="ad-rise flex justify-end"><div className="max-w-[85%] rounded-2xl rounded-br-md bg-ink px-3.5 py-2 text-[13.5px] text-surface">{l.text.length > 500 ? l.text.slice(0, 500) + '…' : l.text}</div></div>
                ) : l.k === 'ai' ? (
                  <div key={i} className="ad-rise flex"><div className="max-w-[90%] rounded-2xl rounded-bl-md bg-muted px-3.5 py-2 text-[13.5px] leading-relaxed"><Rich text={l.text} go={nav} /></div></div>
                ) : (
                  <div key={l.id} className="ad-rise flex items-center gap-2 text-[12.5px] text-soft">
                    <span className={cn('flex h-5 w-5 items-center justify-center rounded-full', l.status === 'done' ? 'bg-ok/15 text-ok' : l.status === 'failed' ? 'bg-bad/15 text-bad' : 'bg-muted')}>
                      {l.status === 'done' ? <Check size={12} /> : l.status === 'failed' ? <X size={12} /> : l.status === 'running' ? <Loader2 size={12} className="animate-spin" /> : <span className="h-1.5 w-1.5 rounded-full bg-soft" />}
                    </span>
                    <span className={cn(l.status === 'done' && 'text-ink')}>{LABEL[l.call.tool] ?? l.call.tool}{l.note ? ` — ${l.note}` : ''}</span>
                    {l.status === 'pending' && askPending[0] === l && <span className="ml-auto flex gap-1.5"><button onClick={() => decide(true)} className="rounded-full bg-ink px-2.5 py-1 text-[11.5px] font-medium text-surface">Do it</button><button onClick={() => decide(false)} className="rounded-full border px-2.5 py-1 text-[11.5px]">Skip</button></span>}
                  </div>
                ))}
                {busy && <div className="flex items-center gap-1 pl-1" aria-label="Thinking">{[0, 1, 2].map((n) => <span key={n} className="h-1.5 w-1.5 rounded-full bg-accent" style={{ animation: `ad-dot 1.1s ${n * 0.16}s infinite ease-in-out` }} />)}</div>}
                <div ref={end} />
              </div>
            </div>
          )}
          <div className={cn('flex items-center gap-2 p-2', open && 'border-t')}>
            <button onClick={() => setOpen((o) => !o)} aria-label={open ? 'Hide helper' : 'Open helper'} aria-expanded={open}
              className="relative flex h-10 w-10 shrink-0 items-center justify-center rounded-full" style={{ animation: open ? undefined : 'ad-float 3.2s ease-in-out infinite' }}>
              {!open && <span aria-hidden className="absolute inset-0 rounded-full bg-accent/40" style={{ animation: 'ad-pulse 2.4s ease-out infinite' }} />}
              <span className="ad-orb absolute inset-0 rounded-full" style={{ animationDuration: busy ? '1.4s' : undefined }} />
              <span className="absolute inset-[3px] rounded-full bg-surface/85" />
              <Sparkles size={17} className={cn('relative text-accent transition-transform duration-500', open && 'rotate-12 scale-110')} />
            </button>
            <input ref={input} value={text} onChange={(e) => setText(e.target.value)} onFocus={() => setOpen(true)}
              onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); void send(text) } }}
              placeholder={listening ? 'Listening…' : open ? `Ask me to change ${agentName}…` : `Ask about ${agentName}…`}
              aria-label={`Ask the helper about ${agentName}`} className="min-w-0 flex-1 bg-transparent px-1 text-[14px] outline-none placeholder:text-soft/70" />
            <button onClick={() => { if (listening) { wantMic.current = false; rec.current?.stop(); setListening(false) } setVlang((l) => (l === 'en-IN' ? 'hi-IN' : 'en-IN')) }} title={vlang === 'en-IN' ? 'Speaking English. Tap for Hindi' : 'हिंदी में बोल रहे हैं। English के लिए टैप करें'} aria-label="Speaking language" className="shrink-0 rounded-full px-2 py-1 text-[11px] font-medium text-soft transition hover:bg-muted hover:text-ink">{vlang === 'en-IN' ? 'EN' : 'हिं'}</button>
            <button onClick={listen} aria-label={listening ? 'Stop listening' : 'Speak'} aria-pressed={listening}
              className={cn('relative flex h-9 w-9 shrink-0 items-center justify-center rounded-full transition hover:bg-muted', listening ? 'bg-bad/10 text-bad' : 'text-soft hover:text-ink')}>
              {listening && <span aria-hidden className="absolute inset-0 rounded-full bg-bad/25" style={{ animation: 'ad-pulse 1.2s ease-out infinite' }} />}<Mic size={16} className="relative" />
            </button>
            <button onClick={() => void send(text)} disabled={!text.trim() || busy} aria-label="Send"
              className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-ink text-surface transition hover:scale-105 disabled:scale-100 disabled:opacity-30"><ArrowUp size={16} /></button>
          </div>
        </div>
      </div>
    </div>
  )
  // Outside the canvas it is drawn on the page itself: a parent that is animating or transformed would otherwise carry a fixed element along with the scrolling content.
  return inFlow || typeof document === 'undefined' ? dock : createPortal(dock, document.body)
}
