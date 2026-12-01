import * as React from 'react'
import { Button, Dialog, Field, Input, Select, Textarea } from '@/components/ui'
import { Bot, Clock, GitBranch, MessageCircle, Mic2, Pencil, PhoneForwarded, PhoneOff, Plus, Trash2 } from '@/components/icons'
import { PromptField } from '@/components/StepAudio'
import type { IvrFlow, IvrNode } from '@/lib/api/ivr'
import { cn } from '@/lib/utils'

type Agent = { id: string; name: string; status: string }
type Kind = IvrNode['type']
type Slot = { k: 'next' | 'open' | 'closed' | 'on_fail' | 'opt' | 'kw'; key?: string; label: string }
type Drag = { kind: 'new'; type: Kind } | { kind: 'move'; id: string }
export type Change = (fn: (f: IvrFlow) => string | void) => string | void

export const TYPE: Record<Kind, { name: string; hint: string }> = {
  say: { name: 'Say something', hint: 'Play a message' },
  menu: { name: 'Menu', hint: 'Press 1 for sales, 2 for support' },
  hours: { name: 'Open or closed?', hint: 'Check your business hours' },
  collect: { name: 'Ask for a number', hint: 'Like an account number' },
  transfer: { name: 'Call a person', hint: 'Ring another phone' },
  voicemail: { name: 'Take a message', hint: 'Record a voicemail' },
  agent: { name: 'AI voice agent', hint: 'Let an AI agent talk' },
  hangup: { name: 'End the call', hint: 'Say goodbye and hang up' },
}
const ICON: Record<Kind, React.ComponentType<{ size?: number | string; className?: string }>> = { say: MessageCircle, menu: GitBranch, hours: Clock, collect: Pencil, transfer: PhoneForwarded, voicemail: Mic2, agent: Bot, hangup: PhoneOff }
const ORDER: Kind[] = ['say', 'menu', 'hours', 'collect', 'transfer', 'voicemail', 'agent', 'hangup']
const DIGITS = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '*', '#']
const newId = () => 's' + Math.random().toString(36).slice(2, 7)

const slotsOf = (n: IvrNode): Slot[] => {
  switch (n.type) {
    case 'menu': return [...Object.keys(n.options ?? {}).map((k) => ({ k: 'opt' as const, key: k, label: `Press ${k}` })), ...Object.keys(n.keywords ?? {}).map((k) => ({ k: 'kw' as const, key: k, label: `Says “${k}”` })), { k: 'on_fail', label: 'If they don’t answer' }]
    case 'say': case 'collect': case 'voicemail': return [{ k: 'next', label: 'Then' }]
    case 'hours': return [{ k: 'open', label: 'When you’re open' }, { k: 'closed', label: 'When you’re closed' }]
    case 'transfer': return [{ k: 'on_fail', label: 'If nobody picks up' }]
    default: return []
  }
}
const linkOf = (n: IvrNode, s: Slot): string | null | undefined => (s.k === 'opt' ? n.options?.[s.key!] : s.k === 'kw' ? n.keywords?.[s.key!] : n[s.k])
const withLink = (n: IvrNode, s: Slot, to: string | null): IvrNode => {
  if (s.k === 'opt') return { ...n, options: { ...(n.options ?? {}), [s.key!]: to ?? '' } }
  if (s.k === 'kw') return { ...n, keywords: { ...(n.keywords ?? {}), [s.key!]: to ?? '' } }
  return { ...n, [s.k]: to }
}
/** Take every link to `id` away (a menu key that led there is removed with it). */
const detach = (f: IvrFlow, id: string) => {
  for (const n of Object.values(f.nodes)) {
    for (const m of [n.options, n.keywords]) if (m) for (const [a, b] of Object.entries(m)) if (b === id) delete m[a]
    for (const p of ['next', 'open', 'closed', 'on_fail'] as const) if (n[p] === id) n[p] = null
  }
}
const base = (type: Kind): IvrNode => (({
  say: { type: 'say', say: 'Thank you for calling.', next: null }, menu: { type: 'menu', say: 'Press 1 for sales, or press 2 for support.', options: {}, keywords: {}, retries: 2 },
  hours: { type: 'hours' }, collect: { type: 'collect', say: 'Please type your number, then press hash.', digits: 4, var: 'code', next: null },
  transfer: { type: 'transfer', number: '', say: 'Connecting you now.' }, voicemail: { type: 'voicemail', say: 'Please leave a message after the beep.', seconds: 60, next: null },
  agent: { type: 'agent', agent_id: '', say: '' }, hangup: { type: 'hangup', say: 'Goodbye.' },
} as Record<Kind, IvrNode>)[type])
/** A new step, with what it needs to be valid: a menu starts with two keys, each leading to a message you can change. */
function addStep(f: IvrFlow, type: Kind): string {
  const id = newId()
  f.nodes[id] = { ...base(type), label: TYPE[type].name }
  if (type === 'menu') {
    for (const k of ['1', '2']) { const c = newId(); f.nodes[c] = { type: 'say', label: `Option ${k}`, say: `You pressed ${k}.`, next: null }; f.nodes[id].options = { ...(f.nodes[id].options ?? {}), [k]: c } }
  }
  return id
}
const nameOf = (n: IvrNode) => n.label || TYPE[n.type].name
const short = (t?: string, n = 56) => ((t ?? '').length > n ? (t ?? '').slice(0, n - 1) + '…' : t ?? '')
const summary = (n: IvrNode, agents: Agent[]) => {
  switch (n.type) {
    case 'menu': return Object.keys(n.options ?? {}).length ? `Press ${Object.keys(n.options ?? {}).join(', ')}` : short(n.say)
    case 'hours': return 'Checks your opening hours'
    case 'collect': return `Asks for ${n.digits ?? 4} digits`
    case 'transfer': return n.number || 'Add a phone number'
    case 'voicemail': return `Records up to ${n.seconds ?? 60} seconds`
    case 'agent': return agents.find((a) => a.id === n.agent_id)?.name ?? 'Choose an agent'
    default: return n.audio ? '🔊 Your recording' : short(n.say) || 'Add a message'
  }
}

/* ---------------- the editor ---------------- */
/** One colour per kind of step, so the map reads at a glance. */
export const TONE: Record<Kind, { chip: string; bar: string }> = {
  say: { chip: 'bg-sky-500/15 text-sky-600 dark:text-sky-400', bar: 'bg-sky-500' },
  menu: { chip: 'bg-violet-500/15 text-violet-600 dark:text-violet-400', bar: 'bg-violet-500' },
  hours: { chip: 'bg-amber-500/15 text-amber-600 dark:text-amber-400', bar: 'bg-amber-500' },
  collect: { chip: 'bg-teal-500/15 text-teal-600 dark:text-teal-400', bar: 'bg-teal-500' },
  transfer: { chip: 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400', bar: 'bg-emerald-500' },
  voicemail: { chip: 'bg-rose-500/15 text-rose-600 dark:text-rose-400', bar: 'bg-rose-500' },
  agent: { chip: 'bg-indigo-500/15 text-indigo-600 dark:text-indigo-400', bar: 'bg-indigo-500' },
  hangup: { chip: 'bg-slate-500/15 text-slate-600 dark:text-slate-300', bar: 'bg-slate-500' },
}
const Grip = ({ className }: { className?: string }) => (
  <svg width="10" height="16" viewBox="0 0 10 16" className={className} aria-hidden fill="currentColor"><circle cx="2" cy="3" r="1.3" /><circle cx="8" cy="3" r="1.3" /><circle cx="2" cy="8" r="1.3" /><circle cx="8" cy="8" r="1.3" /><circle cx="2" cy="13" r="1.3" /><circle cx="8" cy="13" r="1.3" /></svg>
)
/** Every step reachable from `id`, `id` included: a step can never be dropped inside its own branch. */
const below = (f: IvrFlow, id: string): Set<string> => {
  const out = new Set<string>(), todo = [id]
  while (todo.length) { const k = todo.pop()!; if (out.has(k) || !f.nodes[k]) continue; out.add(k); for (const s of slotsOf(f.nodes[k])) { const t = linkOf(f.nodes[k], s); if (t) todo.push(t) } }
  return out
}
const scroller = (el: HTMLElement | null): HTMLElement | Window => {
  for (let p = el; p; p = p.parentElement) { const st = getComputedStyle(p); if (st.overflowY === 'auto' || st.overflowY === 'scroll' || st.overflowX === 'auto') return p }
  return window
}

export function IvrFlowEditor({ flow, agents, selected: sel, onSelect, onChange }: { flow: IvrFlow; agents: Agent[]; selected: string; onSelect: (id: string) => void; onChange: Change }) {
  const [picker, setPicker] = React.useState<{ owner: string; slot: Slot } | null>(null)
  const [over, setOver] = React.useState<string | null>(null)
  const [drag, setDrag] = React.useState<Drag | null>(null)
  const dragRef = React.useRef<Drag | null>(null)
  const canvas = React.useRef<HTMLDivElement>(null)
  const [zoom, setZoom] = React.useState(1)
  // The map is scaled with a transform, so its own size never depends on the zoom: fitting it cannot change what it measures, and so cannot loop.
  const inner = React.useRef<HTMLDivElement>(null)
  const [box, setBox] = React.useState({ w: 0, h: 0, avail: 0 })
  const zoomed = React.useRef(false) // once you zoom by hand, the map stops refitting itself
  const fitTo = (w: number, avail: number) => (w > 0 && avail > 0 ? Math.max(0.7, Math.min(1, Math.floor((avail / w) * 20) / 20)) : 1) // whole 5% steps, so it settles
  React.useEffect(() => {
    const el = inner.current, c = canvas.current; if (!el || !c) return
    const read = () => setBox((b) => { const w = el.offsetWidth, h = el.offsetHeight, avail = c.clientWidth; return Math.abs(b.w - w) < 2 && Math.abs(b.h - h) < 2 && Math.abs(b.avail - avail) < 8 ? b : { w, h, avail } })
    read()
    const ro = new ResizeObserver(read); ro.observe(el); ro.observe(c)
    return () => ro.disconnect()
  }, [])
  React.useEffect(() => { if (!zoomed.current) setZoom(fitTo(box.w, box.avail)) }, [box.w, box.avail])
  const fit = () => { zoomed.current = false; setZoom(fitTo(box.w, box.avail)) }
  const nodes = flow.nodes
  const reachable = React.useMemo(() => below(flow, flow.start), [flow])
  const loose = Object.keys(nodes).filter((k) => !reachable.has(k))
  const selected = nodes[sel] ? sel : flow.start
  const setSel = onSelect

  const end = React.useCallback(() => { dragRef.current = null; setDrag(null); setOver(null) }, [])
  React.useEffect(() => {
    // A drag can finish anywhere (or the dragged card can vanish mid-drag), so clean up on the window, and scroll when the pointer nears an edge.
    const edge = (e: DragEvent) => {
      if (!dragRef.current) return
      const s = scroller(canvas.current)
      const r = s instanceof Window ? { top: 0, left: 0, bottom: window.innerHeight, right: window.innerWidth } : s.getBoundingClientRect()
      if (e.clientY < r.top + 80) s.scrollBy(0, -16); else if (e.clientY > r.bottom - 80) s.scrollBy(0, 16)
      if (e.clientX < r.left + 80) s.scrollBy(-16, 0); else if (e.clientX > r.right - 80) s.scrollBy(16, 0)
    }
    window.addEventListener('dragend', end); window.addEventListener('drop', end); window.addEventListener('dragover', edge)
    return () => { window.removeEventListener('dragend', end); window.removeEventListener('drop', end); window.removeEventListener('dragover', edge) }
  }, [end])

  /** Put a step in a spot. A step that was already there is pushed down behind the new one when it can be. */
  const place = (owner: string, slot: Slot, d: Drag) => {
    const id = onChange((f) => {
      let id: string
      if (d.kind === 'new') id = addStep(f, d.type)
      else {
        id = d.id
        if (id === f.start || below(f, id).has(owner) || linkOf(f.nodes[owner], slot) === id) return
        detach(f, id)
      }
      const old = linkOf(f.nodes[owner], slot) || null
      f.nodes[owner] = withLink(f.nodes[owner], slot, id)
      if (old && old !== id && slotsOf(f.nodes[id]).some((s) => s.k === 'next') && !f.nodes[id].next) f.nodes[id] = { ...f.nodes[id], next: old }
      return id
    })
    if (id) setSel(id)
  }
  const okOwner = (owner: string) => !(dragRef.current?.kind === 'move' && below(flow, dragRef.current.id).has(owner))
  const hover = (e: React.DragEvent, key: string, owner: string) => {
    const d = dragRef.current
    if (!d || !okOwner(owner)) return
    e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = d.kind === 'new' ? 'copy' : 'move'; setOver(key)
  }
  const leave = (key: string) => setOver((o) => (o === key ? null : o))
  const dropOn = (e: React.DragEvent, owner: string, slot: Slot) => {
    e.preventDefault(); e.stopPropagation()
    const d = dragRef.current; end()
    if (d && okOwner(owner)) place(owner, slot, d)
  }
  const startDrag = (e: React.DragEvent, d: Drag) => {
    e.dataTransfer.setData('text/plain', JSON.stringify(d)); e.dataTransfer.effectAllowed = 'copyMove'
    dragRef.current = d
    window.setTimeout(() => { if (dragRef.current === d) setDrag(d) }, 0) // changing the page inside dragstart can cancel the drag
  }
  const dropLoose = (e: React.DragEvent) => {
    e.preventDefault(); const d = dragRef.current; end()
    if (d?.kind === 'move') onChange((f) => { detach(f, d.id) })
    else if (d?.kind === 'new') { const id = onChange((f) => addStep(f, d.type)); if (id) setSel(id) }
  }
  const dropTrash = (e: React.DragEvent) => {
    e.preventDefault(); const d = dragRef.current; end()
    if (d?.kind === 'move' && removeStep(onChange, d.id) && d.id === selected) setSel(flow.start)
  }
  const firstEmpty = (): { owner: string; slot: Slot } | null => {
    for (const k of [selected, ...reachable]) for (const s of slotsOf(nodes[k] ?? ({ type: 'hangup' } as IvrNode))) if (s.k !== 'opt' && s.k !== 'kw' && !linkOf(nodes[k], s)) return { owner: k, slot: s }
    return null
  }
  const addFromPalette = (type: Kind) => {
    const target = firstEmpty()
    if (target) place(target.owner, target.slot, { kind: 'new', type })
    else { const id = onChange((f) => addStep(f, type)); if (id) setSel(id) } // nowhere free: it waits below, to be dragged into place
  }
  const remove = (id: string) => { if (removeStep(onChange, id)) setSel(flow.start) }

  const seen = new Set<string>()
  const CARD_H = 72, MID = 36, LABEL = 24, GAP = 10 // every card is the same height, so branch lines can meet its middle
  const zone = (key: string, owner: string, slot: Slot, body: React.ReactNode) => (
    <div onDragOver={(e) => hover(e, key, owner)} onDragLeave={() => leave(key)} onDrop={(e) => dropOn(e, owner, slot)} style={{ height: CARD_H }}
      className={cn('flex w-[236px] items-center justify-center gap-2 rounded-xl border-2 border-dashed px-3 text-center text-[13px] transition-all [&>*]:pointer-events-none',
        over === key ? 'scale-[1.02] border-accent bg-accent-soft text-accent' : drag && okOwner(owner) ? 'animate-pulse border-accent/60 bg-surface/80 text-ink' : 'border-ink/20 bg-surface/50 text-soft')}>{body}</div>
  )
  function renderNode(id: string, at?: { owner: string; slot: Slot; key: string }): React.ReactNode {
    const n = nodes[id]
    if (seen.has(id)) return <button type="button" onClick={() => setSel(id)} style={{ marginTop: MID - 20 }} className="h-10 rounded-xl border border-dashed bg-surface/70 px-3 text-left text-[13px] text-soft hover:bg-surface">↪ goes back to <b className="text-ink">{nameOf(n)}</b></button>
    seen.add(id)
    const Icon = ICON[n.type], on = id === selected, tone = TONE[n.type], movable = id !== flow.start
    const ik = at ? `in:${at.key}` : ''
    const targeted = !!at && over === ik
    const freeKey = n.type === 'menu' && drag && okOwner(id) ? DIGITS.find((d) => !(d in (n.options ?? {}))) : undefined
    const insertHere = at && drag && !(drag.kind === 'move' && drag.id === id)
    const rows: { key: string; label: string; body: React.ReactNode }[] = []
    if (freeKey) rows.push({ key: `${id}:newkey`, label: `Press ${freeKey}`, body: zone(`${id}:newkey`, id, { k: 'opt', key: freeKey, label: `Press ${freeKey}` }, <span>Drop here to add<br />“Press {freeKey}”</span>) })
    for (const s of slotsOf(n)) {
      const to = linkOf(n, s), key = `${id}:${s.k}:${s.key ?? ''}`
      rows.push({ key, label: s.label, body: to && nodes[to] ? renderNode(to, { owner: id, slot: s, key }) : zone(key, id, s, <>
        <span>{drag ? 'Drop here' : s.k === 'on_fail' || s.k === 'next' ? 'Call ends here' : 'Empty'}</span>
        {!drag && <button type="button" onClick={() => setPicker({ owner: id, slot: s })} className="pointer-events-auto flex items-center gap-1 rounded-lg border bg-surface px-2 py-1 font-medium text-ink shadow-sm hover:bg-muted"><Plus size={13} />Add</button>}
      </>) })
    }
    return (
      <div className="flex items-start">
        <div onDragOver={insertHere ? (e) => hover(e, ik, at!.owner) : undefined} onDragLeave={at ? () => leave(ik) : undefined} onDrop={insertHere ? (e) => dropOn(e, at!.owner, at!.slot) : undefined}
          style={{ height: CARD_H }}
          className={cn('group relative w-[236px] shrink-0 rounded-xl border bg-surface shadow-card transition', on ? 'border-accent ring-2 ring-accent/25' : 'hover:border-ink/30 hover:shadow-raised', targeted && 'border-accent ring-2 ring-accent/40', drag?.kind === 'move' && drag.id === id && 'opacity-40')}>
          <span className={cn('absolute inset-y-2.5 left-0 w-1 rounded-r-full', tone.bar)} aria-hidden />
          <div className="flex h-full items-center gap-1 pl-3 pr-2">
            {movable ? <span draggable onDragStart={(e) => startDrag(e, { kind: 'move', id })} onDragEnd={end} title="Drag to move this step" className="flex h-9 w-5 shrink-0 cursor-grab items-center justify-center text-soft/60 hover:text-ink active:cursor-grabbing"><Grip /></span> : <span className="w-1" />}
            <div role="button" tabIndex={0} aria-pressed={on} onClick={() => setSel(id)} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); setSel(id) } }}
              draggable={movable} onDragStart={movable ? (e) => startDrag(e, { kind: 'move', id }) : undefined} onDragEnd={end}
              className="flex h-full min-w-0 flex-1 cursor-pointer items-center gap-2.5 text-left">
              <span className={cn('flex h-9 w-9 shrink-0 items-center justify-center rounded-lg', tone.chip)}><Icon size={17} /></span>
              <span className="min-w-0"><span className="block truncate text-[14px] font-semibold">{nameOf(n)}</span><span className="block truncate text-[12.5px] text-soft">{summary(n, agents)}</span></span>
            </div>
            {id === flow.start && <span className="shrink-0 rounded-full bg-accent-soft px-2 py-0.5 text-[11px] font-medium text-accent">Start</span>}
            {movable && <button type="button" onClick={() => remove(id)} aria-label={`Delete ${nameOf(n)}`} title="Delete this step" className="rounded-md p-1.5 text-soft opacity-0 transition hover:bg-muted hover:text-bad focus:opacity-100 group-hover:opacity-100"><Trash2 size={14} /></button>}
          </div>
          {targeted && <span className="pointer-events-none absolute -top-2.5 right-3 z-10 rounded-full bg-accent px-2 py-0.5 text-[11px] font-medium text-accent-fg shadow">Drop to put it before this step</span>}
        </div>
        {rows.length > 0 && (
          <>
            <span style={{ marginTop: MID - 1 }} className="h-0.5 w-6 shrink-0 bg-ink/20" aria-hidden />
            {/* each branch has its label above its card, so the map stays narrow; the first branch lines up with its parent */}
            <div className="flex flex-col" style={{ marginTop: -LABEL }}>
              {rows.map((r, i) => {
                const pt = LABEL + (i > 0 ? GAP : 0), c = pt + MID // where this branch's line meets its card
                return (
                  <div key={r.key} className="relative flex items-start pl-6" style={{ paddingTop: pt }}>
                    {rows.length > 1 && <span aria-hidden className="absolute left-0 w-0.5 bg-ink/20" style={{ top: i === 0 ? c : 0, bottom: i === rows.length - 1 ? `calc(100% - ${c}px)` : 0 }} />}
                    <span aria-hidden className="absolute left-0 h-0.5 w-6 bg-ink/20" style={{ top: c - 1 }} />
                    <span style={{ top: pt - 20 }} className="absolute left-6 max-w-[236px] truncate whitespace-nowrap rounded-full border bg-surface px-2 text-[11px] font-medium leading-[18px] text-soft shadow-sm">{r.label}</span>
                    {r.body}
                  </div>)
              })}
            </div>
          </>)}
      </div>
    )
  }

  const dots = { backgroundImage: 'radial-gradient(hsl(var(--soft) / .28) 1px, transparent 1px)', backgroundSize: '18px 18px' }
  return (
    <>
      <aside className="flex w-full shrink-0 flex-col gap-2 border-b bg-surface p-3 lg:w-[204px] lg:overflow-y-auto lg:border-b-0 lg:border-r">
        <div className="text-[11.5px] font-semibold uppercase tracking-wide text-soft">Add a step</div>
        <div className="grid grid-cols-2 gap-2 lg:grid-cols-1">
          {ORDER.map((t) => { const Icon = ICON[t]; return (
            <div key={t} role="button" tabIndex={0} draggable onDragStart={(e) => startDrag(e, { kind: 'new', type: t })} onDragEnd={end} onClick={() => addFromPalette(t)}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); addFromPalette(t) } }} title="Drag it into the map, or click to add it"
              className="flex cursor-grab select-none items-center gap-2.5 rounded-xl border bg-surface px-2.5 py-2 text-left shadow-card transition hover:-translate-y-px hover:border-accent hover:shadow-raised active:cursor-grabbing">
              <span className={cn('flex h-8 w-8 shrink-0 items-center justify-center rounded-lg', TONE[t].chip)}><Icon size={15} /></span>
              <span className="min-w-0"><span className="block truncate text-[13px] font-medium">{TYPE[t].name}</span><span className="hidden truncate text-[11.5px] text-soft lg:block">{TYPE[t].hint}</span></span>
            </div>) })}
        </div>
        <p className="mt-1 rounded-xl bg-muted/70 p-2.5 text-[11.5px] leading-snug text-soft"><b className="text-ink">Tip:</b> drag a step onto a dashed spot, or onto another step to put it just before. Click a step to edit it.</p>
      </aside>
      <div className="relative min-h-[460px] min-w-0 flex-1 lg:min-h-0">
        <div ref={canvas} className="absolute inset-0 overflow-auto bg-muted/60 [scrollbar-gutter:stable]" style={dots}>
          <div style={box.w ? { width: box.w * zoom, height: box.h * zoom } : undefined}>
          <div ref={inner} className="w-max p-8 pb-28" style={{ transform: `scale(${zoom})`, transformOrigin: '0 0' }}>
            {renderNode(flow.start)}
            {(loose.length > 0 || (drag && reachable.size > 0)) && (
              <div onDragOver={(e) => { if (dragRef.current) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; setOver('loose') } }} onDragLeave={() => leave('loose')} onDrop={dropLoose}
                className={cn('mt-10 w-[600px] rounded-xl border-2 border-dashed p-3 transition [&_*]:pointer-events-auto', over === 'loose' ? 'border-accent bg-accent-soft' : 'border-ink/20 bg-surface/60')}>
                <div className="mb-2 text-[13px] font-medium">Parked steps <span className="font-normal text-soft">{drag ? '· drop here to disconnect a step without deleting it' : '· not connected, so callers never reach them. Drag them onto the map.'}</span></div>
                <div className="grid grid-cols-2 gap-2">{loose.map((k) => { const n = nodes[k], Icon = ICON[n.type]; return (
                  <div key={k} draggable onDragStart={(e) => startDrag(e, { kind: 'move', id: k })} onDragEnd={end} className={cn('flex cursor-grab items-center gap-2 rounded-xl border bg-surface p-2 shadow-card active:cursor-grabbing', k === selected && 'border-accent ring-2 ring-accent/25', drag?.kind === 'move' && drag.id === k && 'opacity-40')}>
                    <Grip className="shrink-0 text-soft/60" />
                    <div role="button" tabIndex={0} onClick={() => setSel(k)} onKeyDown={(e) => { if (e.key === 'Enter') setSel(k) }} className="flex min-w-0 flex-1 items-center gap-2.5 text-left"><span className={cn('flex h-8 w-8 shrink-0 items-center justify-center rounded-lg', TONE[n.type].chip)}><Icon size={15} /></span><span className="min-w-0"><span className="block truncate text-[13px] font-medium">{nameOf(n)}</span><span className="block truncate text-xs text-soft">{summary(n, agents)}</span></span></div>
                    <button type="button" onClick={() => remove(k)} className="rounded-md p-1.5 text-soft hover:bg-muted hover:text-bad" aria-label="Delete step"><Trash2 size={14} /></button>
                  </div>) })}</div>
              </div>)}
          </div>
          </div>
        </div>
        <div className="absolute bottom-4 left-4 flex items-center gap-0.5 rounded-xl border bg-surface p-1 text-[13px] shadow-card" role="group" aria-label="Zoom">
          <button type="button" onClick={() => { zoomed.current = true; setZoom((z) => Math.max(0.4, +(z - 0.1).toFixed(1))) }} className="h-7 w-7 rounded-lg font-medium hover:bg-muted" aria-label="Zoom out">−</button>
          <button type="button" onClick={() => { zoomed.current = true; setZoom(1) }} className="h-7 min-w-[3rem] rounded-lg px-1 text-xs font-medium text-soft hover:bg-muted" title="Back to 100%">{Math.round(zoom * 100)}%</button>
          <button type="button" onClick={() => { zoomed.current = true; setZoom((z) => Math.min(1.4, +(z + 0.1).toFixed(1))) }} className="h-7 w-7 rounded-lg font-medium hover:bg-muted" aria-label="Zoom in">+</button>
          <button type="button" onClick={fit} className="h-7 rounded-lg px-2 text-xs font-medium text-soft hover:bg-muted" title="Fit the whole menu on screen">Fit</button>
        </div>
        {drag?.kind === 'move' && (
          <div onDragOver={(e) => { if (dragRef.current) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; setOver('trash') } }} onDragLeave={() => leave('trash')} onDrop={dropTrash}
            className={cn('absolute bottom-4 left-1/2 flex -translate-x-1/2 items-center justify-center gap-2 rounded-xl border-2 border-dashed px-8 py-3 text-[13px] font-medium shadow-card transition [&>*]:pointer-events-none', over === 'trash' ? 'border-bad bg-bad/15 text-bad' : 'border-bad/50 bg-surface text-bad/80')}><Trash2 size={14} />Drop here to delete this step</div>)}
      </div>
      <Dialog open={!!picker} onOpenChange={(o) => !o && setPicker(null)} title="Add a step" description="What should happen here?">
        <div className="grid gap-2 sm:grid-cols-2">{ORDER.map((t) => { const Icon = ICON[t]; return (
          <button key={t} type="button" onClick={() => { if (picker) place(picker.owner, picker.slot, { kind: 'new', type: t }); setPicker(null) }} className="flex items-center gap-3 rounded-xl border p-3 text-left transition hover:bg-muted/50">
            <span className={cn('flex h-9 w-9 shrink-0 items-center justify-center rounded-lg', TONE[t].chip)}><Icon size={16} /></span><span><span className="block text-[14px] font-medium">{TYPE[t].name}</span><span className="block text-xs text-soft">{TYPE[t].hint}</span></span>
          </button>) })}</div>
      </Dialog>
    </>
  )
}

/** Delete a step and every link to it. The first step stays. Returns true when something was deleted. */
export function removeStep(onChange: Change, id: string): boolean {
  let done = false
  onChange((f) => { if (id === f.start || Object.keys(f.nodes).length < 2) return; detach(f, id); delete f.nodes[id]; done = true })
  return done
}

/** The editor for the selected step: only that step's own settings, in plain words. */
export function StepEditor({ id, flow, agents, onChange, onRemove }: { id: string; flow: IvrFlow; agents: Agent[]; onChange: Change; onRemove: (id: string) => void }) {
  const n = flow.nodes[id]
  if (!n) return <p className="text-sm text-soft">Click a step to edit it.</p>
  const Icon = ICON[n.type]
  const set = (p: Partial<IvrNode>) => { onChange((f) => { f.nodes[id] = { ...f.nodes[id], ...p } }) }
  const opts = Object.entries(n.options ?? {}), kws = Object.entries(n.keywords ?? {})
  const rekey = (m: Record<string, string>, from: string, to: string) => Object.fromEntries(Object.entries(m).map(([k, v]) => (k === from ? [to, v] : [k, v])))
  const addKey = () => onChange((f) => {
    const cur = f.nodes[id]; const free = DIGITS.find((d) => !(d in (cur.options ?? {}))); if (!free) return
    const c = newId(); f.nodes[c] = { type: 'say', label: `Option ${free}`, say: `You pressed ${free}.`, next: null }
    f.nodes[id] = { ...cur, options: { ...(cur.options ?? {}), [free]: c } }
  })
  const addWords = () => onChange((f) => {
    const cur = f.nodes[id]; const c = newId(); f.nodes[c] = { type: 'say', label: 'When they say it', say: 'Okay.', next: null }
    f.nodes[id] = { ...cur, keywords: { ...(cur.keywords ?? {}), [`word${Object.keys(cur.keywords ?? {}).length + 1}`]: c } }
  })
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3"><span className={cn('flex h-9 w-9 items-center justify-center rounded-lg', TONE[n.type].chip)}><Icon size={17} /></span>
        <div className="min-w-0 flex-1"><div className="text-[12px] text-soft">{TYPE[n.type].name}</div><Input className="h-8 border-transparent px-1 text-[15px] font-semibold hover:border-line focus:border-line" value={n.label ?? ''} onChange={(e) => set({ label: e.target.value })} placeholder={TYPE[n.type].name} aria-label="Step name" /></div></div>
      {['menu', 'say', 'collect', 'transfer', 'voicemail', 'agent', 'hangup'].includes(n.type) && (
        <PromptField key={id} label={n.type === 'collect' ? 'What to ask' : n.type === 'voicemail' ? 'Before the beep' : n.type === 'transfer' ? 'Say before ringing' : n.type === 'agent' ? 'Say before the AI agent starts (optional)' : 'What callers hear'}
          text={n.say ?? ''} audio={n.audio ?? null} stepName={nameOf(n)} onText={(v) => set({ say: v })} onAudio={(a) => set({ audio: a })} />)}
      {n.type === 'menu' && <>
        <div><div className="mb-1.5 text-[13px] font-medium">When they press a key</div>
          <div className="space-y-1.5">{opts.map(([k, target], i) => (
            <div key={i} className="flex items-center gap-2"><Select className="w-20" value={k} onChange={(e) => onChange((f) => { f.nodes[id] = { ...f.nodes[id], options: rekey(f.nodes[id].options ?? {}, k, e.target.value) } })} aria-label="Key">{DIGITS.filter((d) => d === k || !(d in (n.options ?? {}))).map((d) => <option key={d}>{d}</option>)}</Select>
              <span className="min-w-0 flex-1 truncate text-[13px] text-soft">goes to <b className="text-ink">{flow.nodes[target] ? nameOf(flow.nodes[target]) : '—'}</b></span>
              <button type="button" onClick={() => onChange((f) => { const o = { ...(f.nodes[id].options ?? {}) }; delete o[k]; f.nodes[id] = { ...f.nodes[id], options: o } })} className="rounded-md p-1.5 text-soft hover:bg-muted hover:text-bad" aria-label="Remove key"><Trash2 size={14} /></button></div>))}</div>
          <Button size="sm" variant="ghost" className="mt-1" onClick={addKey}><Plus size={13} />Add a key</Button></div>
        <div><div className="mb-1.5 text-[13px] font-medium">Or when they say a word <span className="font-normal text-soft">(callers can also speak)</span></div>
          <div className="space-y-1.5">{kws.map(([k, target], i) => (
            <div key={i} className="flex items-center gap-2"><Input className="flex-1" value={k.startsWith('word') && /^word\d+$/.test(k) ? '' : k} placeholder="sales, price, buy" onChange={(e) => onChange((f) => { f.nodes[id] = { ...f.nodes[id], keywords: rekey(f.nodes[id].keywords ?? {}, k, e.target.value || k) } })} aria-label="Words" />
              <span className="shrink-0 text-xs text-soft">→ {flow.nodes[target] ? short(nameOf(flow.nodes[target]), 14) : '—'}</span>
              <button type="button" onClick={() => onChange((f) => { const o = { ...(f.nodes[id].keywords ?? {}) }; delete o[k]; f.nodes[id] = { ...f.nodes[id], keywords: o } })} className="rounded-md p-1.5 text-soft hover:bg-muted hover:text-bad" aria-label="Remove words"><Trash2 size={14} /></button></div>))}</div>
          <Button size="sm" variant="ghost" className="mt-1" onClick={addWords}><Plus size={13} />Add words</Button></div>
        <details className="rounded-xl border p-3 text-[13px]"><summary className="cursor-pointer font-medium">More options</summary>
          <div className="mt-3 space-y-3">
            <Field label="If they say something else, let an AI agent answer"><Select value={n.agent_id ?? ''} onChange={(e) => set({ agent_id: e.target.value || null })}><option value="">No, ask again</option>{agents.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}</Select></Field>
            <Field label="How many times to ask again"><Input type="number" min={0} max={5} value={n.retries ?? 2} onChange={(e) => set({ retries: Number(e.target.value) })} /></Field>
            <Field label="What to say when they don’t get it right"><Input value={n.invalid ?? ''} onChange={(e) => set({ invalid: e.target.value })} placeholder="Sorry, I didn’t get that." /></Field>
          </div></details>
      </>}
      {n.type === 'collect' && <div className="grid grid-cols-2 gap-3"><Field label="How many digits"><Input type="number" min={1} max={20} value={n.digits ?? 4} onChange={(e) => set({ digits: Number(e.target.value) })} /></Field><Field label="Remember it as"><Input value={n.var ?? 'code'} onChange={(e) => set({ var: e.target.value })} /></Field></div>}
      {n.type === 'transfer' && <><Field label="Phone number to ring"><Input value={n.number ?? ''} onChange={(e) => set({ number: e.target.value })} placeholder="+919876543210" /></Field><Field label="Say if nobody picks up"><Input value={n.fail_say ?? ''} onChange={(e) => set({ fail_say: e.target.value })} placeholder="Sorry, nobody is free right now." /></Field></>}
      {n.type === 'voicemail' && <Field label="Longest message (seconds)"><Input type="number" min={10} max={180} value={n.seconds ?? 60} onChange={(e) => set({ seconds: Number(e.target.value) })} /></Field>}
      {n.type === 'agent' && <Field label="Which AI agent takes the call"><Select value={n.agent_id ?? ''} onChange={(e) => set({ agent_id: e.target.value })}><option value="">Choose an agent…</option>{agents.map((a) => <option key={a.id} value={a.id}>{a.name}{a.status !== 'live' ? ' (not live yet)' : ''}</option>)}</Select></Field>}
      {n.type === 'hours' && <p className="rounded-xl bg-muted/50 p-3 text-[13px] text-soft">Callers go one way when you’re open and another way when you’re closed. Set your opening hours in Settings.</p>}
      {id !== flow.start && <Button variant="ghost" size="sm" className="text-bad" onClick={() => onRemove(id)}><Trash2 size={13} />Delete this step</Button>}
    </div>
  )
}
