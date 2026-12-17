import * as React from 'react'
import { toast } from 'sonner'
import { AnimatePresence, motion } from 'framer-motion'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, Check, CheckCircle2, Coins, Globe, Loader2, Mail, Wand2, Rocket, Sparkles } from '@/components/icons'
import { Button, Input } from '@/components/ui'
import { resellerApi, type ResellerForm } from '@/lib/api/reseller'
import { BRAND } from '@/config/brand'
import { money } from '@/lib/utils'

const CNAME = 'app.swarvoai.com'
const slugOf = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 30)
const PALETTES: [string, string, string][] = [['Ocean', '#2563eb', '#06b6d4'], ['Forest', '#0b5c4c', '#f59e0b'], ['Sunset', '#ea580c', '#db2777'], ['Violet', '#7c3aed', '#ec4899'], ['Midnight', '#1e293b', '#38bdf8'], ['Ruby', '#be123c', '#fb923c']]
const STEPS = ['Name', 'Look', 'Address', 'Support', 'Price', 'Launch']

/** A mini version of the sign-up page your customers will see. Updates as you type. */
export function SitePreview({ f, domain }: { f: ResellerForm; domain: string }) {
  const p = f.primary_color || '#2563eb', a = f.accent_color || '#06b6d4'
  return (
    <div className="overflow-hidden rounded-2xl border bg-surface shadow-raised">
      <div className="flex items-center gap-2 border-b px-3 py-2 text-[11px] text-soft"><span className="h-2 w-2 rounded-full bg-bad/60" /><span className="h-2 w-2 rounded-full bg-amber-400/70" /><span className="h-2 w-2 rounded-full bg-ok/60" /><span className="ml-2 flex-1 truncate rounded-md bg-muted px-2 py-0.5">🔒 {domain}</span></div>
      <div className="relative overflow-hidden p-6" style={{ background: `linear-gradient(135deg, ${p}18, ${a}26)` }}>
        <div className="pointer-events-none absolute -right-10 -top-10 h-40 w-40 rounded-full blur-3xl" style={{ background: `${a}55` }} aria-hidden />
        <div className="relative flex items-center gap-2.5 text-[17px] font-extrabold tracking-tight">
          {f.logo_url ? <img src={f.logo_url} alt="" className="h-9 w-9 rounded-lg object-contain" /> : <div className="grid h-9 w-9 place-items-center rounded-lg text-white" style={{ background: p }}>{(f.brand_name || 'A')[0].toUpperCase()}</div>}
          {f.brand_name || 'Your company'}
        </div>
        <h3 className="relative mt-7 text-[22px] font-extrabold leading-tight tracking-tight">{f.tagline || 'AI voice agents that answer your calls'}</h3>
        <div className="relative mt-5 space-y-2"><div className="h-9 rounded-lg border bg-surface/80" /><div className="h-9 rounded-lg border bg-surface/80" />
          <div className="grid h-10 place-items-center rounded-lg text-sm font-semibold text-white" style={{ background: p }}>Create your account</div></div>
        <div className="relative mt-4 text-center text-xs text-soft">{f.support_email || 'help@yourcompany.com'}{f.support_phone ? ` · ${f.support_phone}` : ''}</div>
      </div>
    </div>
  )
}

function Big({ title, text }: { title: string; text: string }) {
  return <div className="mb-6"><h2 className="text-[26px] font-extrabold leading-tight tracking-[-0.03em]">{title}</h2><p className="mt-1.5 text-[15px] text-soft">{text}</p></div>
}

export function CompanyOnboarding({ onDone }: { onDone: () => void }) {
  const [started, setStarted] = React.useState(false)
  const [step, setStep] = React.useState(0)
  const [dir, setDir] = React.useState(1)
  const [f, setF] = React.useState<ResellerForm>({ slug: '', brand_name: '', logo_url: '', primary_color: '#2563eb', accent_color: '#06b6d4', support_email: '', support_phone: '', tagline: '', default_rate: null, custom_domain: '' })
  const [rate, setRate] = React.useState('8')
  const [minutes, setMinutes] = React.useState(2000)
  const [slugTouched, setSlugTouched] = React.useState(false)
  const [busy, setBusy] = React.useState(false)
  const [done, setDone] = React.useState(false)
  const set = <K extends keyof ResellerForm>(k: K, v: ResellerForm[K]) => setF((x) => ({ ...x, [k]: v }))
  const [dslug, setDslug] = React.useState('')
  React.useEffect(() => { const t = setTimeout(() => setDslug(f.slug), 350); return () => clearTimeout(t) }, [f.slug])
  const avail = useQuery({ queryKey: ['reseller-slug', dslug], queryFn: () => resellerApi.check(dslug), enabled: started && step === 2 && dslug.length >= 3, staleTime: 15_000 })
  const host = (f.custom_domain ?? '').trim().toLowerCase().replace(/^https?:\/\//, '').replace(/\/+$/, '')
  const hostOk = /^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,24}$/.test(host) && !host.endsWith('swarvoai.com')
  const addressOk = hostOk && f.slug.length >= 3 && dslug === f.slug && avail.data?.ok === true
  const price = Number(rate)
  const go = (n: number) => { setDir(n > step ? 1 : -1); setStep(n) }
  const ready: boolean[] = [!!f.brand_name.trim(), true, addressOk, true, price > 0, true]
  const launch = async () => {
    setBusy(true)
    try {
      await resellerApi.apply({ ...f, default_rate: price, logo_url: f.logo_url?.trim() || null, support_email: f.support_email?.trim() || null, support_phone: f.support_phone?.trim() || null, tagline: f.tagline?.trim() || null, custom_domain: f.custom_domain?.trim() || null })
      setDone(true)
    } catch (e) { toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.') } finally { setBusy(false) }
  }
  const domain = host || 'ai.yourcompany.com' 

  if (done) return (
    <motion.div initial={{ opacity: 0, scale: 0.96 }} animate={{ opacity: 1, scale: 1 }} className="mx-auto max-w-xl py-10 text-center">
      <motion.div initial={{ scale: 0 }} animate={{ scale: 1 }} transition={{ type: 'spring', delay: 0.15 }} className="mx-auto grid h-20 w-20 place-items-center rounded-full text-white shadow-glow" style={{ background: f.primary_color || '#2563eb' }}><Check size={40} /></motion.div>
      <h1 className="mt-6 text-[32px] font-extrabold tracking-[-0.03em]">{f.brand_name} is created</h1>
      <p className="mx-auto mt-2 max-w-md text-soft">We check your business details first, then switch your site on at <b>{domain}</b> and tell you your wholesale price. Phone numbers also need KYC before they can be used.</p>
      <div className="mx-auto mt-8 max-w-sm"><SitePreview f={f} domain={domain} /></div>
      <Button variant="primary" size="lg" className="mt-8" onClick={onDone}>Go to my company</Button>
    </motion.div>
  )

  if (!started) return (
    <div className="relative mx-auto max-w-3xl overflow-hidden rounded-3xl border bg-surface px-8 py-14 text-center shadow-raised">
      <div className="pointer-events-none absolute -left-20 -top-20 h-72 w-72 rounded-full bg-accent/20 blur-3xl" aria-hidden /><div className="pointer-events-none absolute -bottom-24 -right-16 h-72 w-72 rounded-full bg-[#ec4899]/20 blur-3xl" aria-hidden />
      <motion.div initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} className="relative">
        <div className="mx-auto grid h-16 w-16 place-items-center rounded-2xl bg-accent text-accent-fg shadow-glow"><Rocket size={30} /></div>
        <h1 className="mt-6 text-[38px] font-extrabold leading-[1.05] tracking-[-0.04em] sm:text-[46px]">Build your own<br />AI voice company</h1>
        <p className="mx-auto mt-4 max-w-lg text-[16px] text-soft">Your name. Your logo. Your web address. Your prices. Your customers sign up on your site, and you earn on every minute they talk. About five minutes.</p>
        <div className="mx-auto mt-8 grid max-w-xl gap-3 text-left sm:grid-cols-3">
          {[[Wand2, 'Your brand', 'Name, logo and colours everywhere'], [Globe, 'Your address', 'Runs on your own domain'], [Coins, 'Your margin', 'You set the price. You keep the difference']].map(([I, t, d], i) => { const Icon = I as typeof Wand2; return (
            <motion.div key={String(t)} initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ delay: 0.15 + i * 0.08 }} className="rounded-2xl border bg-bg/60 p-4"><Icon size={20} className="text-accent" /><div className="mt-2 font-semibold">{String(t)}</div><div className="mt-0.5 text-xs text-soft">{String(d)}</div></motion.div>) })}
        </div>
        <Button variant="primary" size="lg" className="mt-9 h-12 rounded-xl px-8 text-[15px]" onClick={() => setStarted(true)}>Let's build it <ArrowRight size={16} /></Button>
        <p className="mt-4 text-xs text-soft">Runs on {BRAND}'s voice agents, so you don't build any technology.</p>
      </motion.div>
    </div>
  )

  const body = [
    <div key="n"><Big title="What's your company called?" text="This is the name your customers see everywhere." />
      <Input autoFocus className="h-14 text-[20px] font-semibold" value={f.brand_name} maxLength={60} placeholder="Acme Voice" onChange={(e) => { set('brand_name', e.target.value); if (!slugTouched) set('slug', slugOf(e.target.value)) }} />
      <label className="mt-5 block text-sm font-medium">A one-line promise <span className="font-normal text-soft">(optional)</span></label>
      <Input className="mt-1.5" value={f.tagline ?? ''} maxLength={140} placeholder="Calls that sound like you" onChange={(e) => set('tagline', e.target.value)} /></div>,
    <div key="l"><Big title="Make it yours" text="Pick a colour style, then add your logo." />
      <div className="grid grid-cols-3 gap-2.5">{PALETTES.map(([n, p, a]) => { const on = f.primary_color === p && f.accent_color === a; return (
        <button key={n} type="button" onClick={() => { set('primary_color', p); set('accent_color', a) }} className={`group relative overflow-hidden rounded-xl border p-3 text-left transition ${on ? 'ring-2 ring-accent' : 'hover:border-accent/50'}`}>
          <div className="flex h-8 overflow-hidden rounded-lg"><div className="flex-1" style={{ background: p }} /><div className="flex-1" style={{ background: a }} /></div><div className="mt-2 text-xs font-semibold">{n}</div>{on && <CheckCircle2 size={16} className="absolute right-2 top-2 text-accent" />}</button>) })}</div>
      <div className="mt-4 flex flex-wrap items-center gap-3 text-sm">Or pick your own
        <input type="color" aria-label="Main colour" value={f.primary_color || '#2563eb'} onChange={(e) => set('primary_color', e.target.value)} className="h-9 w-11 cursor-pointer rounded-lg border bg-transparent" />
        <input type="color" aria-label="Accent colour" value={f.accent_color || '#06b6d4'} onChange={(e) => set('accent_color', e.target.value)} className="h-9 w-11 cursor-pointer rounded-lg border bg-transparent" /></div>
      <label className="mt-5 block text-sm font-medium">Logo link <span className="font-normal text-soft">(optional, starts with https://)</span></label>
      <Input className="mt-1.5" value={f.logo_url ?? ''} placeholder="https://yourcompany.com/logo.png" onChange={(e) => set('logo_url', e.target.value)} />
      <p className="mt-1.5 text-xs text-soft">No logo yet? We show your company's first letter in your colour.</p></div>,
    <div key="a"><Big title="Pick your web address" text="Your customers sign up here, on a domain you own. A subdomain of your website works well." />
      <Input autoFocus className="h-14 text-[20px] font-semibold" value={f.custom_domain ?? ''} placeholder="ai.yourcompany.com" onChange={(e) => set('custom_domain', e.target.value)} />
      {hostOk && <p className="mt-2 rounded-xl bg-muted p-3 text-xs text-soft">At your domain provider, add a <b>CNAME</b> record for <b>{host.split('.')[0]}</b> pointing to <b>{CNAME}</b>. We switch your site on once it points here.</p>}
      {!!host && !hostOk && <p className="mt-2 text-sm text-bad">Enter a domain you own, like ai.yourcompany.com.</p>}
      <label className="mt-6 block text-sm font-medium">A short id for your company</label>
      <Input className="mt-1.5" value={f.slug} maxLength={30} placeholder="acme-voice" onChange={(e) => { setSlugTouched(true); set('slug', slugOf(e.target.value)) }} />
      <div className="mt-3 flex h-6 items-center gap-2 text-sm">
        {f.slug.length < 3 ? <span className="text-soft">At least 3 letters or numbers.</span> : avail.isFetching || dslug !== f.slug ? <><Loader2 size={15} className="animate-spin text-soft" /><span className="text-soft">Checking…</span></> : avail.data?.ok ? <><CheckCircle2 size={16} className="text-ok" /><span className="font-medium text-ok">Available</span></> : <span className="font-medium text-bad">{avail.data?.reason ?? 'Try another one.'}</span>}
      </div></div>,
    <div key="s"><Big title="How do customers reach you?" text="Shown on your site and in the emails they get." />
      <label className="block text-sm font-medium">Support email</label>
      <Input className="mt-1.5" type="email" value={f.support_email ?? ''} placeholder="help@yourcompany.com" onChange={(e) => set('support_email', e.target.value)} />
      <label className="mt-4 block text-sm font-medium">Support phone</label>
      <Input className="mt-1.5" value={f.support_phone ?? ''} placeholder="+91 98765 43210" onChange={(e) => set('support_phone', e.target.value)} /></div>,
    <div key="p"><Big title="Set your price" text="What your customers pay per minute of AI calling." />
      <div className="flex items-center gap-3"><span className="text-2xl font-bold text-soft">₹</span><Input className="h-14 w-32 text-[24px] font-bold" type="number" min={1} step="0.5" value={rate} onChange={(e) => setRate(e.target.value)} /><span className="text-soft">per minute</span></div>
      <div className="mt-6 rounded-2xl border bg-bg/60 p-5">
        <div className="flex items-baseline justify-between text-sm"><span className="font-medium">If your customers talk</span><span className="num text-xl font-extrabold">{minutes.toLocaleString('en-IN')} min / month</span></div>
        <input type="range" min={500} max={50000} step={500} value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} className="mt-3 w-full accent-[hsl(var(--accent))]" aria-label="Minutes per month" />
        <div className="mt-3 text-sm text-soft">They are billed <b className="text-ink">{money(Math.max(0, price || 0) * minutes)}</b> a month. What you pay {BRAND} per minute is set when your company is switched on, and you keep the rest.</div></div></div>,
    <div key="r"><Big title="Ready to launch" text="Check how your site looks, then create your company." />
      <dl className="divide-y rounded-2xl border text-sm">
        {[['Company', f.brand_name], ['Address', domain], ['Support', [f.support_email, f.support_phone].filter(Boolean).join(' · ') || 'Not set'], ['Your price', `₹${price} per minute`]].map(([k, v]) => <div key={k} className="flex justify-between gap-4 px-4 py-3"><dt className="text-soft">{k}</dt><dd className="text-right font-medium">{v}</dd></div>)}</dl>
      <p className="mt-4 flex items-start gap-2 text-xs text-soft"><Mail size={14} className="mt-0.5 shrink-0" />We check your business details before your site goes live. You can change everything later.</p></div>,
  ]

  return (
    <div className="mx-auto max-w-5xl">
      <div className="mb-6 flex items-center gap-1.5">
        {STEPS.map((s, i) => <div key={s} className="flex-1"><div className="h-1.5 overflow-hidden rounded-full bg-muted"><motion.div className="h-full bg-accent" initial={false} animate={{ width: i <= step ? '100%' : '0%' }} transition={{ duration: 0.35 }} /></div><div className={`mt-1.5 hidden text-[11px] font-semibold uppercase tracking-wider sm:block ${i === step ? 'text-ink' : 'text-soft'}`}>{s}</div></div>)}
      </div>
      <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="min-h-[420px]">
          <AnimatePresence mode="wait" custom={dir}>
            <motion.div key={step} custom={dir} initial={{ opacity: 0, x: 28 * dir }} animate={{ opacity: 1, x: 0 }} exit={{ opacity: 0, x: -28 * dir }} transition={{ duration: 0.22 }}>{body[step]}</motion.div>
          </AnimatePresence>
          <div className="mt-8 flex items-center justify-between">
            <Button variant="ghost" onClick={() => (step === 0 ? setStarted(false) : go(step - 1))}><ArrowLeft size={15} /> Back</Button>
            {step < STEPS.length - 1
              ? <Button variant="primary" size="lg" disabled={!ready[step]} onClick={() => go(step + 1)}>Continue <ArrowRight size={16} /></Button>
              : <Button variant="primary" size="lg" disabled={busy || !ready.every(Boolean)} onClick={launch}>{busy ? 'Creating…' : <>Launch my company <Sparkles size={16} /></>}</Button>}
          </div>
        </div>
        <div className="lg:sticky lg:top-4 lg:self-start"><div className="mb-2 text-xs font-semibold uppercase tracking-wider text-soft">Live preview</div><SitePreview f={f} domain={domain} /></div>
      </div>
    </div>
  )
}
