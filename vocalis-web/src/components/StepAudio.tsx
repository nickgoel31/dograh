import * as React from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { Button, Field, Select, Textarea } from '@/components/ui'
import { Mic2, Trash2 } from '@/components/icons'
import { ivrApi, type IvrAudio } from '@/lib/api/ivr'
import { MAX_SECONDS, startRecording, toWav } from '@/lib/audio'
import { cn } from '@/lib/utils'

const clock = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`
const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')

/**
 * What a step says: the voice reading typed words, or the person's own recording.
 * A recording is made here (microphone) or chosen from a file; either way it is converted to a plain WAV and kept in the workspace's library.
 */
export function PromptField({ label, text, audio, stepName, onText, onAudio }: { label: string; text: string; audio: string | null; stepName: string; onText: (v: string) => void; onAudio: (id: string | null) => void }) {
  const qc = useQueryClient()
  const [mine, setMine] = React.useState(!!audio)
  const [rec, setRec] = React.useState<{ stop: () => Promise<Blob>; cancel: () => void } | null>(null)
  const [secs, setSecs] = React.useState(0)
  const [busy, setBusy] = React.useState(false)
  const lib = useQuery({ queryKey: ['ivr-audio'], queryFn: ivrApi.audio, enabled: mine, staleTime: 30000 })
  const latest = React.useRef(onAudio); latest.current = onAudio // the step may have changed while a recording was uploading
  const current = lib.data?.find((a) => a.id === audio)
  const file = React.useRef<HTMLInputElement>(null)

  React.useEffect(() => { if (!rec) return; const t = window.setInterval(() => setSecs((s) => s + 1), 1000); return () => window.clearInterval(t) }, [rec])
  const live = React.useRef(rec); live.current = rec
  React.useEffect(() => () => live.current?.cancel(), []) // leaving the step stops the microphone; pressing Stop must not
  const finish = React.useCallback(async (blob: Blob) => {
    setBusy(true)
    try {
      const { blob: wav } = await toWav(blob)
      const r = await ivrApi.addAudio(stepName || 'Recording', wav)
      qc.setQueryData<IvrAudio[]>(['ivr-audio'], (old) => [r, ...(old ?? [])])
      latest.current(r.id)
    } catch (e) { say(e) } finally { setBusy(false) }
  }, [qc, stepName])
  React.useEffect(() => { if (rec && secs >= MAX_SECONDS) { const r = rec; setRec(null); void r.stop().then(finish) } }, [secs, rec, finish])

  const record = async () => { try { setSecs(0); setRec(await startRecording()) } catch (e) { say(e) } }
  const stop = async () => { if (!rec) return; const r = rec; setRec(null); void finish(await r.stop()) }
  const choose = (f: File | undefined) => { if (f) void finish(f); if (file.current) file.current.value = '' }

  return (
    <Field label={label}>
      <div className="space-y-2.5">
        <div className="grid grid-cols-2 gap-1 rounded-xl bg-muted/60 p-1" role="tablist" aria-label="How this step speaks">
          {([[false, 'Voice reads text'], [true, 'My recording']] as const).map(([m, name]) => (
            <button key={name} type="button" role="tab" aria-selected={mine === m} onClick={() => { setMine(m); if (!m) onAudio(null) }} className={cn('rounded-lg px-2 py-1.5 text-[12.5px] font-medium transition', mine === m ? 'bg-surface shadow-sm' : 'text-soft hover:text-ink')}>{name}</button>))}
        </div>
        {!mine ? <Textarea rows={3} value={text} onChange={(e) => onText(e.target.value)} placeholder="Type what to say…" /> : (
          <div className="space-y-2.5">
            {rec ? (
              <div className="flex items-center gap-3 rounded-xl border border-bad/40 bg-bad/5 p-3">
                <span className="h-2.5 w-2.5 animate-pulse rounded-full bg-bad" aria-hidden />
                <span className="num text-[14px] font-semibold">{clock(secs)}</span><span className="text-xs text-soft">Recording… speak now</span>
                <Button size="sm" variant="primary" className="ml-auto" onClick={stop}>Stop</Button>
                <Button size="sm" variant="ghost" onClick={() => { rec.cancel(); setRec(null) }}>Cancel</Button>
              </div>
            ) : busy ? <div className="rounded-xl border p-3 text-[13px] text-soft">Saving your recording…</div> : audio && current ? (
              <div className="rounded-xl border bg-surface p-3">
                <div className="mb-2 flex items-center justify-between gap-2 text-[13px]"><span className="min-w-0 truncate font-medium">{current.name}</span><span className="num shrink-0 text-xs text-soft">{clock(current.seconds)}</span></div>
                <audio controls preload="none" src={current.url} className="h-9 w-full" />
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <Button size="sm" variant="secondary" onClick={record}><Mic2 size={13} />Record again</Button>
                  <Button size="sm" variant="secondary" onClick={() => file.current?.click()}>Upload another</Button>
                  <Button size="sm" variant="ghost" className="text-bad" onClick={() => onAudio(null)}><Trash2 size={13} />Remove</Button>
                </div>
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-2">
                <button type="button" onClick={record} className="flex flex-col items-center gap-1.5 rounded-xl border-2 border-dashed p-3 text-[13px] font-medium transition hover:border-accent hover:bg-accent-soft"><Mic2 size={18} className="text-accent" />Record now</button>
                <button type="button" onClick={() => file.current?.click()} className="flex flex-col items-center gap-1.5 rounded-xl border-2 border-dashed p-3 text-[13px] font-medium transition hover:border-accent hover:bg-accent-soft"><span className="text-lg leading-none text-accent">↑</span>Upload a file</button>
              </div>)}
            <input ref={file} type="file" accept="audio/*,.mp3,.wav,.m4a,.ogg,.aac" className="hidden" onChange={(e) => choose(e.target.files?.[0])} />
            {!rec && !busy && (lib.data?.length ?? 0) > (current ? 1 : 0) && (
              <Select value="" onChange={(e) => { if (e.target.value) onAudio(e.target.value) }} aria-label="Use a saved recording">
                <option value="">Use a saved recording…</option>
                {lib.data!.filter((a) => a.id !== audio).map((a) => <option key={a.id} value={a.id}>{a.name} ({clock(a.seconds)})</option>)}
              </Select>)}
            <p className="text-[11.5px] leading-snug text-soft">Callers hear your own voice instead of the computer voice. Up to 2 minutes. mp3, wav and m4a files work.</p>
            <details className="text-[12.5px]"><summary className="cursor-pointer text-soft">Words to show in call logs (optional)</summary>
              <Textarea className="mt-2" rows={2} value={text} onChange={(e) => onText(e.target.value)} placeholder="What the recording says. The voice reads this only if the recording can’t play." />
            </details>
          </div>)}
      </div>
    </Field>
  )
}
