import * as React from 'react'
import { useNavigate, useLocation } from 'react-router-dom'
import { toast } from 'sonner'
import { AnimatePresence, motion } from 'framer-motion'
import { MessageCircle, X } from '@/components/icons'
import { http } from '@/lib/api/http'
import { USE_MOCKS } from '@/lib/api'
import { useMe } from '@/lib/useMe'
import { useUI } from '@/store/ui'
import { cn } from '@/lib/utils'

type Msg = { role: 'user' | 'assistant'; content: string }
const KEY = 'support-chat'

/** **bold**, [links](/path) and line breaks: all the assistant writes. Links inside the app open without reloading. */
function Rich({ text, go }: { text: string; go: (to: string) => void }) {
  return (
    <>
      {text.split('\n').map((line, i) => (
        <React.Fragment key={i}>
          {i > 0 && <br />}
          {line.split(/(\*\*[^*]+\*\*|\[[^\]]+\]\([^)]+\))/g).map((part, j) => {
            const b = /^\*\*(.+)\*\*$/.exec(part)
            if (b) return <strong key={j}>{b[1]}</strong>
            const l = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(part)
            if (l) return l[2].startsWith('/')
              ? <button key={j} className="font-medium text-accent underline" onClick={() => go(l[2])}>{l[1]}</button>
              : <a key={j} href={l[2]} target="_blank" rel="noreferrer" className="font-medium text-accent underline">{l[1]}</a>
            return <React.Fragment key={j}>{part}</React.Fragment>
          })}
        </React.Fragment>))}
    </>
  )
}

/** The support assistant in the bottom corner: answers from the help articles and the person's own account, and can pass the chat to the team. */
export function SupportChat() {
  const me = useMe().data
  const workspaceId = useUI((s) => s.workspaceId)
  const { pathname } = useLocation()
  const nav = useNavigate()
  const [open, setOpen] = React.useState(false)
  const [msgs, setMsgs] = React.useState<Msg[]>(() => { try { return JSON.parse(sessionStorage.getItem(KEY) ?? '[]') } catch { return [] } })
  const [text, setText] = React.useState('')
  const [busy, setBusy] = React.useState(false)
  const [sent, setSent] = React.useState(false)
  const end = React.useRef<HTMLDivElement>(null)
  React.useEffect(() => { try { sessionStorage.setItem(KEY, JSON.stringify(msgs.slice(-30))) } catch { /* private window */ } }, [msgs])
  React.useEffect(() => { setMsgs([]); setSent(false) }, [workspaceId])
  React.useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth' }) }, [msgs, busy, open])
  if (USE_MOCKS) return null
  const name = me?.user?.name?.split(' ')[0]
  const hello = `Hi${name ? ` ${name}` : ''}! I'm the ${me?.branding?.name || 'Swarvo'} assistant. Ask me anything about your agents, numbers, calls or billing.`

  const send = async (q: string) => {
    q = q.trim()
    if (!q || busy) return
    const next = [...msgs, { role: 'user' as const, content: q }]
    setMsgs(next); setText(''); setBusy(true)
    try {
      const r = await http<{ reply: string }>('/assistant/chat', { method: 'POST', json: { messages: next.slice(-10), page: pathname }, timeoutMs: 60000 })
      setMsgs([...next, { role: 'assistant', content: r.reply }])
    } catch (e) {
      setMsgs([...next, { role: 'assistant', content: e instanceof Error ? e.message : 'Something went wrong. Please try again.' }])
    } finally { setBusy(false) }
  }
  const toTeam = async () => {
    const asked = msgs.filter((m) => m.role === 'user').map((m) => m.content)
    if (!asked.length) return toast.error('Write your question first, then send it to the team.')
    try {
      const r = await http<{ ticket_id: string }>('/support/request', { method: 'POST', json: { topic: 'General', summary: asked.join(' / ').slice(0, 600), transcript: msgs.map((m) => `${m.role === 'user' ? 'Customer' : 'Assistant'}: ${m.content}`).join('\n').slice(0, 3900) } })
      setSent(true)
      setMsgs((m) => [...m, { role: 'assistant', content: `Sent to our team as request **${r.ticket_id}**. They will reply to ${me?.user?.email ?? 'your email'}.` }])
    } catch (e) { toast.error(e instanceof Error ? e.message : 'Could not send. Please try again.') }
  }
  const go = (to: string) => { nav(to); if (window.innerWidth < 640) setOpen(false) }

  return (
    <>
      <AnimatePresence>
        {open && (
          <motion.div initial={{ opacity: 0, y: 16, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 16, scale: 0.98 }} transition={{ duration: 0.16 }}
            className="fixed bottom-20 right-4 z-50 flex h-[min(620px,calc(100vh-110px))] w-[min(400px,calc(100vw-32px))] flex-col overflow-hidden rounded-2xl border bg-surface shadow-2xl">
            <div className="flex items-center justify-between border-b px-4 py-3">
              <div><div className="text-[14px] font-semibold">Help</div><div className="text-xs text-soft">Answers in seconds, any time</div></div>
              <button onClick={() => setOpen(false)} className="rounded-lg p-1.5 text-soft hover:bg-muted" aria-label="Close help"><X size={16} /></button>
            </div>
            <div className="flex-1 space-y-2.5 overflow-y-auto p-4 text-[13.5px] leading-relaxed">
              <div className="max-w-[88%] rounded-2xl rounded-tl-md bg-muted px-3 py-2">{hello}</div>
              {!msgs.length && <div className="flex flex-wrap gap-1.5 pt-1">
                {['How do I connect a phone number?', 'Why did my call fail?', 'How do I top up my wallet?', 'How do I build an IVR menu?'].map((s) => (
                  <button key={s} onClick={() => send(s)} className="rounded-full border px-3 py-1 text-xs hover:bg-muted">{s}</button>))}
              </div>}
              {msgs.map((m, i) => (
                <div key={i} className={cn('max-w-[88%] whitespace-normal break-words rounded-2xl px-3 py-2', m.role === 'user' ? 'ml-auto rounded-tr-md bg-ink text-surface' : 'rounded-tl-md bg-muted')}>
                  {m.role === 'assistant' ? <Rich text={m.content} go={go} /> : m.content}
                </div>))}
              {busy && <div className="flex w-14 gap-1 rounded-2xl rounded-tl-md bg-muted px-3 py-3">{[0, 1, 2].map((d) => <span key={d} className="h-1.5 w-1.5 animate-bounce rounded-full bg-soft" style={{ animationDelay: `${d * 120}ms` }} />)}</div>}
              <div ref={end} />
            </div>
            {msgs.some((m) => m.role === 'assistant') && !sent && <button onClick={toTeam} className="border-t px-4 py-2 text-left text-xs text-soft hover:bg-muted">Still stuck? <span className="font-medium text-ink underline">Send this chat to our team</span></button>}
            <form className="flex gap-2 border-t p-3" onSubmit={(e) => { e.preventDefault(); void send(text) }}>
              <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask a question…" maxLength={1000} autoFocus
                className="h-10 flex-1 rounded-xl border bg-surface px-3 text-sm outline-none focus:border-ink/40" aria-label="Your question" />
              <button type="submit" disabled={busy || !text.trim()} className="h-10 rounded-xl bg-ink px-4 text-sm font-medium text-surface disabled:opacity-40">Send</button>
            </form>
          </motion.div>)}
      </AnimatePresence>
      <button onClick={() => setOpen((o) => !o)} aria-label={open ? 'Close help' : 'Open help'}
        className="fixed bottom-4 right-4 z-50 flex h-14 w-14 items-center justify-center rounded-full bg-[#1D1D1D] text-white shadow-xl transition hover:scale-105">
        {open ? <X size={22} /> : <MessageCircle size={22} />}
      </button>
    </>
  )
}
