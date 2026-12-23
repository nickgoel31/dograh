import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { useQuery } from '@tanstack/react-query'
import { ArrowRight, Check, Loader2, Phone, Play, Sparkles, Wallet } from '@/components/icons'
import { Button, Chip, Field, Input, Textarea } from '@/components/ui'
import { AgentAvatar } from '@/components/AgentAvatar'
import { VoicePlayground } from '@/components/Playground'
import { useBrandIdentity } from '@/components/SiteBrand'
import { MeshBadge, PLATFORMS, companyLabel } from '@/layout/Shell'
import { http } from '@/lib/api/http'
import { API_URL, USE_MOCKS } from '@/lib/api/env'
import { agentsApi, toAgent } from '@/lib/api/agents'
import { CHAT_LIVE } from '@/config/features'
import { useMe } from '@/lib/useMe'
import { useAllowedProducts, useSaveProducts } from '@/lib/useProducts'
import { useData } from '@/store/data'
import { useUI } from '@/store/ui'
import { cn, money } from '@/lib/utils'

/** The setup flow: takes someone from nothing to a working agent in two or three minutes. It remembers where they stopped. */
export type Form = { business: string; industry: string; what: string; template: string; tone: string; voiceId: string }
export type Saved = { step: number; form: Form; agentId?: string; finished?: boolean; autoShown?: boolean }
type Template = { key: string; name: string; emoji: string; color: string; role: string; tone: string; blurb: string }
type Voice = { id: string; name: string; language: string; gender: string | null; provider: string; available: boolean; has_sample: boolean; style: string | null }

export const EMPTY: Form = { business: '', industry: '', what: '', template: '', tone: 'Friendly', voiceId: '' }
const KEY = (id: string) => `swarvo-setup:${id}`
const OLD_SEEN = (id: string) => `swarvo-welcome:${id}`
export const loadSetup = (id: string): Saved | null => { try { const r = localStorage.getItem(KEY(id)); return r ? (JSON.parse(r) as Saved) : null } catch { return null } }
export const saveSetup = (id: string, s: Saved) => { try { localStorage.setItem(KEY(id), JSON.stringify(s)) } catch { /* it just starts over next time */ } }

const STEPS = [
  { t: 'Your products', d: 'What you will use' },
  { t: 'Your business', d: 'Who the agent speaks for' },
  { t: 'Its job', d: 'What it should handle' },
  { t: 'Voice & tone', d: 'How it sounds' },
  { t: 'Try it', d: 'Talk to your agent' },
]
const INDUSTRIES: { k: string; what: string }[] = [
  { k: 'Dental clinic', what: 'We run a dental clinic. Callers want to book, move or cancel appointments, and ask about prices, treatments and opening hours.' },
  { k: 'Salon & spa', what: 'We run a salon. Callers want to book services, ask about prices and offers, and change their appointments.' },
  { k: 'Restaurant', what: 'We run a restaurant. Callers want to book a table, ask about the menu, timings and delivery.' },
  { k: 'Real estate', what: 'We are a real estate agency. Callers ask about properties, prices and site visits. Take their name, number and what they are looking for.' },
  { k: 'Online store', what: 'We run an online store. Callers ask about orders, delivery, returns and products.' },
  { k: 'Doctor / clinic', what: 'We run a medical clinic. Callers book appointments, ask about doctors, timings and fees.' },
  { k: 'Something else', what: '' },
]
const TONES = ['Friendly', 'Professional', 'Playful']
const short = (v: number, n: number) => `${v + 1} of ${n}`


const BLURB: Record<string, string> = {
  voice: 'AI agents that answer and make phone calls for your business, day and night.',
  chat: 'Chat agents for your website and WhatsApp.',
  ivr: 'Phone menus: press 1 for sales, press 2 for support, or talk to AI.',
  api: 'Keys, docs and voices to build Swarvo into your own app.',
}

/** The first-run setup as a full page. Step one picks the products; the rest builds a first voice agent (only if Voice Agents was picked). */
export default function OnboardingPage() {
  const me = useMe().data
  const userId = me?.user.id ?? ''
  const nav = useNavigate()
  const setUI = useUI((s) => s.set)
  const upsert = useData((s) => s.upsertAgent)
  const allowed = useAllowedProducts()
  const saveProducts = useSaveProducts()
  const brandName = useBrandIdentity().name
  const [picked, setPicked] = React.useState<string[]>(['voice'])
  const [step, setStep] = React.useState(0)
  const [form, setForm] = React.useState<Form>(EMPTY)
  const [agentId, setAgentId] = React.useState<string | undefined>()
  const [busy, setBusy] = React.useState(false)
  const [playing, setPlaying] = React.useState<string | null>(null)
  const audio = React.useRef<HTMLAudioElement | null>(null)
  const loaded = React.useRef(false)

  const onCompany = !!me?.branding?.reseller
  const choices = PLATFORMS.filter((x) => allowed.includes(x.id) && (x.id !== 'chat' || CHAT_LIVE)).map((x) => (onCompany ? { ...x, label: companyLabel(x.label) } : x))
  React.useEffect(() => { if (choices.length && !choices.some((c) => picked.includes(c.id))) setPicked([choices[0].id]) /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [choices.length])

  const welcome = useQuery({ queryKey: ['welcome'], queryFn: () => http<{ bonus: number; currency: string; minutes_available: number }>('/billing/welcome'), enabled: !USE_MOCKS && !!userId, staleTime: Infinity })
  const hasVoice = picked.includes('voice')
  const templates = useQuery({ queryKey: ['templates'], queryFn: () => http<Template[]>('/agents/templates'), enabled: !USE_MOCKS && hasVoice && step >= 2, staleTime: Infinity })
  const voices = useQuery({ queryKey: ['voices', 'setup'], queryFn: () => http<Voice[]>('/voices'), enabled: !USE_MOCKS && hasVoice && step >= 3, staleTime: 60_000 })

  React.useEffect(() => {
    if (!userId || loaded.current) return
    const s = loadSetup(userId)
    if (s) { setStep(Math.min(s.step, STEPS.length - 1)); setForm({ ...EMPTY, ...s.form }); setAgentId(s.agentId) }
    const mine = useUI.getState().chosen[userId]
    if (mine?.length) setPicked(mine)
    loaded.current = true
  }, [userId])
  const persist = (p: Partial<Saved>) => { if (userId) saveSetup(userId, { ...(loadSetup(userId) ?? {}), step, form, agentId, autoShown: true, ...p }) }
  React.useEffect(() => { if (userId && loaded.current) persist({}) /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [step, form, agentId])
  const set = (p: Partial<Form>) => setForm((f) => ({ ...f, ...p }))
  const stopAudio = () => { audio.current?.pause(); audio.current = null; setPlaying(null) }

  const picks = React.useMemo(() => {
    const ok = (voices.data ?? []).filter((v) => v.available && v.provider === 'Studio' && /hindi|english \(india\)/i.test(v.language))
    const f = ok.filter((v) => v.gender === 'Female').slice(0, 4), m = ok.filter((v) => v.gender === 'Male').slice(0, 4)
    return [...f, ...m].sort((a, b) => a.name.localeCompare(b.name))
  }, [voices.data])
  const play = (v: Voice) => {
    if (playing === v.id) return stopAudio()
    stopAudio()
    if (!v.has_sample) return
    const a = new Audio(`${API_URL}/voices/${v.id}/sample`)
    audio.current = a; setPlaying(v.id)
    a.onended = () => setPlaying((p) => (p === v.id ? null : p))
    void a.play().catch(() => setPlaying(null))
  }

  const homeOf = (list: string[]) => PLATFORMS.find((x) => list.includes(x.id))
  const finish = (to?: string) => {
    stopAudio(); persist({ finished: true })
    const first = homeOf(picked)
    if (first) setUI({ platform: first.id })
    nav(to ?? first?.home ?? '/', { replace: true })
  }
  const skip = () => { stopAudio(); persist({ finished: true, autoShown: true }); nav('/', { replace: true }) }

  const canNext = [picked.length > 0, form.business.trim().length >= 2 && form.what.trim().length >= 10, !!form.template, !!form.voiceId, true][step]
  const create = async () => {
    setBusy(true)
    try {
      let id = agentId
      const body = { business: form.business.trim().slice(0, 160), what_you_do: form.what.trim(), tone: form.tone, script: '' }
      if (!id) {
        const t = templates.data?.find((x) => x.key === form.template)
        const made = await agentsApi.create({ name: `${form.business.trim().slice(0, 50)} ${t?.name ? t.name.toLowerCase() : 'agent'}`.slice(0, 120), template: form.template || undefined, ...body })
        id = made.id; setAgentId(id)
      }
      const cur = toAgent(await agentsApi.get(id))
      const out = await agentsApi.patch(id, { voiceId: form.voiceId }, cur.version)
      upsert(toAgent(out, cur))
      setStep(4)
    } catch (e) { toast.error(e instanceof Error ? e.message : 'We could not create your agent. Please try again.') } finally { setBusy(false) }
  }
  const next = () => {
    stopAudio()
    if (step === 0) {
      saveProducts(picked)
      if (picked.includes('api') && !USE_MOCKS) void http('/swarvo-api/welcome', { method: 'POST' }).catch(() => {}) // the welcome email for the Swarvo API (sent once)
      if (!hasVoice) return finish(); setStep(1); return
    }
    if (step === 3) void create(); else setStep(step + 1)
  }
  const publish = async () => {
    if (!agentId) return
    setBusy(true)
    try { upsert(toAgent(await agentsApi.publish(agentId))); toast.success('Your agent is live'); finish('/numbers') } catch (e) { toast.error(e instanceof Error ? e.message : 'We could not put it live yet. Open the agent to see what is missing.') } finally { setBusy(false) }
  }

  const bonus = welcome.data && welcome.data.bonus > 0 ? welcome.data : null
  const steps = hasVoice ? STEPS : STEPS.slice(0, 1)
  const title = ['', 'Tell us about your business', 'What should your agent handle?', 'Choose a voice and a tone', 'Say hello to your agent'][step]
  const sub = ['', 'Your agent uses this to greet callers and answer their questions.', 'Pick the closest one. You can change everything later.', 'Press play to hear each voice.', 'Press Talk and speak. This is a private practice call. It never reaches real callers.'][step]

  return (
    <div className="relative flex min-h-dvh flex-col bg-bg">
      <div className="pointer-events-none absolute inset-x-0 top-0 h-[420px] bg-[radial-gradient(60%_100%_at_50%_0%,hsl(var(--accent-2)/.14),transparent_70%)]" aria-hidden />
      <header className="relative z-10 mx-auto flex w-full max-w-6xl items-center justify-between px-5 py-5 md:px-8">
        <div className="flex items-center gap-2.5 font-['Sora'] text-[18px] font-semibold tracking-[-0.03em]"><MeshBadge className="h-8 w-8 rounded-[10px]"><Sparkles size={15} /></MeshBadge>{brandName}</div>
        <Button variant="ghost" onClick={skip}>Skip for now</Button>
      </header>

      <div className="relative z-10 mx-auto w-full max-w-3xl px-5 md:px-8">
        <ol className="flex items-center gap-2 pt-2" aria-label="Progress">
          {steps.map((s, i) => (
            <li key={s.t} className="flex flex-1 items-center gap-2">
              <span className={cn('flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold transition', i < step ? 'bg-ink text-surface' : i === step ? 'bg-ink text-surface ring-4 ring-ink/10' : 'bg-muted text-soft')}>{i < step ? <Check size={13} /> : i + 1}</span>
              <span className={cn('hidden text-[13px] sm:block', i === step ? 'font-semibold' : 'text-soft')}>{s.t}</span>
              {i < steps.length - 1 && <span className={cn('h-px flex-1 transition', i < step ? 'bg-ink' : 'bg-line')} />}
            </li>))}
        </ol>
      </div>

      <main className="relative z-10 mx-auto w-full max-w-3xl flex-1 px-5 pb-32 pt-10 md:px-8">
        {step === 0 && (
          <div>
            {bonus && <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1 text-[12.5px] font-medium text-soft"><Wallet size={13} />{money(bonus.bonus)} added to your wallet, about {Math.floor(bonus.minutes_available).toLocaleString('en-IN')} minutes of calls</span>}
            <h1 className="mt-4 text-[38px] font-bold leading-[1.08] tracking-[-0.04em] sm:text-[46px]">Welcome{me?.user.name ? `, ${me.user.name.split(' ')[0]}` : ''}.<br /><span className="gradient-text">What will you build?</span></h1>
            <p className="mt-4 max-w-xl text-[16px] leading-relaxed text-soft">Pick what you want to use {brandName} for. Your sidebar will show only these, and you can turn the others on any time in Settings.</p>
            <div className="mt-8 grid gap-4 sm:grid-cols-2">
              {choices.map((x) => { const on = picked.includes(x.id); return (
                <button key={x.id} type="button" aria-pressed={on} onClick={() => setPicked((p) => (on ? p.filter((y) => y !== x.id) : [...p, x.id]))}
                  className={cn('group relative flex flex-col items-start rounded-3xl border bg-surface p-6 text-left shadow-[0_1px_2px_hsl(var(--shadow)/.04)] transition duration-200 hover:-translate-y-0.5 hover:shadow-raised', on ? 'border-ink ring-1 ring-ink' : 'hover:border-soft/50')}>
                  <span className={cn('flex h-12 w-12 items-center justify-center rounded-2xl transition', on ? 'bg-ink text-surface' : 'bg-accent-soft text-accent')}><x.icon size={22} /></span>
                  <span className="mt-5 text-[18px] font-semibold tracking-tight">{x.label}</span>
                  <span className="mt-1.5 text-[14px] leading-relaxed text-soft">{BLURB[x.id]}</span>
                  <span className={cn('absolute right-5 top-5 flex h-7 w-7 items-center justify-center rounded-full border transition', on ? 'border-ink bg-ink text-surface' : 'border-line text-transparent')}><Check size={14} /></span>
                </button>)})}
            </div>
            {hasVoice && <p className="mt-6 text-sm text-soft">Next we will build your first voice agent. It takes about 3 minutes.</p>}
          </div>)}

        {step > 0 && <div><h1 className="text-[32px] font-bold tracking-[-0.035em] sm:text-[38px]">{title}</h1><p className="mt-2 max-w-xl text-[15.5px] text-soft">{sub}</p></div>}

        {step === 1 && (
          <div className="mt-8 rounded-3xl border bg-surface p-6 shadow-[0_1px_2px_hsl(var(--shadow)/.04)] md:p-8">
            <Field label="Business name"><Input autoFocus placeholder="e.g. Sunrise Dental" value={form.business} maxLength={80} onChange={(e) => set({ business: e.target.value })} /></Field>
            <div className="mt-5"><div className="mb-2 text-[13px] font-medium">What kind of business?</div>
              <div className="flex flex-wrap gap-2">{INDUSTRIES.map((i) => <Chip key={i.k} active={form.industry === i.k} onClick={() => set({ industry: i.k, what: i.what && (!form.what.trim() || INDUSTRIES.some((x) => x.what === form.what)) ? i.what : form.what })}>{i.k}</Chip>)}</div></div>
            <Field label="What do you do, and what do callers ask?" className="mt-5" hint={<span className="text-xs text-soft">A couple of sentences is enough.</span>}><Textarea className="min-h-[120px]" placeholder="We run a dental clinic in Pune. Callers book appointments and ask about prices and timings." value={form.what} maxLength={1500} onChange={(e) => set({ what: e.target.value })} /></Field>
          </div>)}

        {step === 2 && (templates.isPending ? <div className="mt-8 flex items-center gap-2 text-sm text-soft"><Loader2 size={16} className="animate-spin" />Loading…</div> : (
          <div className="mt-8 grid gap-4 sm:grid-cols-2">{(templates.data ?? []).map((t) => (
            <button key={t.key} onClick={() => set({ template: t.key, tone: form.tone || t.tone })} aria-pressed={form.template === t.key}
              className={cn('flex items-start gap-3 rounded-3xl border bg-surface p-5 text-left transition hover:-translate-y-0.5 hover:shadow-raised', form.template === t.key ? 'border-ink ring-1 ring-ink' : 'hover:border-soft/50')}>
              <AgentAvatar id={t.key} className="h-11 w-11 shrink-0"><span className="text-base">{t.emoji}</span></AgentAvatar>
              <span className="min-w-0 flex-1"><span className="block text-[15px] font-semibold">{t.name}</span><span className="mt-0.5 block text-[13px] text-soft">{t.blurb}</span></span>
              {form.template === t.key && <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-ink text-surface"><Check size={13} /></span>}
            </button>))}</div>))}

        {step === 3 && (
          <div>
            {voices.isPending ? <div className="mt-8 flex items-center gap-2 text-sm text-soft"><Loader2 size={16} className="animate-spin" />Loading voices…</div> : (
              <div className="mt-8 grid gap-3 sm:grid-cols-2">{picks.map((v) => (
                <div key={v.id} role="button" tabIndex={0} onClick={() => set({ voiceId: v.id })} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') set({ voiceId: v.id }) }} aria-pressed={form.voiceId === v.id}
                  className={cn('flex cursor-pointer items-center gap-3 rounded-2xl border bg-surface p-3.5 transition hover:shadow-raised', form.voiceId === v.id ? 'border-ink ring-1 ring-ink' : 'hover:border-soft/50')}>
                  <AgentAvatar id={v.id} className="h-11 w-11 shrink-0" />
                  <span className="min-w-0 flex-1"><span className="block truncate text-sm font-semibold">{v.name}</span><span className="block truncate text-xs text-soft">{[v.language, v.gender].filter(Boolean).join(' · ')}</span></span>
                  {v.has_sample && <button type="button" aria-label={`Play ${v.name}`} onClick={(e) => { e.stopPropagation(); play(v) }} className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border transition hover:bg-muted">{playing === v.id ? <Loader2 size={14} className="animate-spin" /> : <Play size={13} />}</button>}
                  {form.voiceId === v.id && <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-ink text-surface"><Check size={13} /></span>}
                </div>))}
                {picks.length === 0 && <p className="text-sm text-soft sm:col-span-2">No voices are ready yet. Skip and pick one later from the Voices page.</p>}</div>)}
            <div className="mt-7"><div className="mb-2 text-[13px] font-medium">How should it sound?</div><div className="flex flex-wrap gap-2">{TONES.map((t) => <Chip key={t} active={form.tone === t} onClick={() => set({ tone: t })}>{t}</Chip>)}</div></div>
          </div>)}

        {step === 4 && <div className="mt-8 rounded-3xl border bg-surface p-5 shadow-[0_1px_2px_hsl(var(--shadow)/.04)] md:p-6">{agentId ? <VoicePlayground agentId={agentId} compact /> : null}</div>}
      </main>

      <footer className="fixed inset-x-0 bottom-0 z-20 border-t border-line/70 bg-surface/90 backdrop-blur">
        <div className="mx-auto flex w-full max-w-3xl items-center justify-between gap-2 px-5 py-4 md:px-8">
          <div>{step > 0 && step < 4 && <Button onClick={() => setStep(step - 1)} disabled={busy}>Back</Button>}{step === 4 && <Button variant="ghost" onClick={() => finish('/')}>Finish later</Button>}</div>
          <div className="flex gap-2">
            {step < 4 && <Button variant="primary" size="lg" disabled={!canNext || busy} onClick={next}>{busy ? 'Creating…' : step === 0 ? (hasVoice ? 'Continue' : 'Get started') : step === 3 ? 'Create my agent' : 'Continue'}<ArrowRight size={16} /></Button>}
            {step === 4 && <>
              <Button size="lg" onClick={() => finish(agentId ? `/agents/${agentId}` : '/agents')}>Fine-tune it</Button>
              <Button variant="primary" size="lg" disabled={busy} onClick={publish}><Phone size={16} />{busy ? 'Going live…' : 'Go live & get a number'}</Button></>}
          </div>
        </div>
      </footer>
    </div>
  )
}
