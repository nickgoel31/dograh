import * as React from 'react'
import { toast } from 'sonner'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Field, Input } from '@/components/ui'
import { CodeBlock, CopyButton } from '@/components/shared'
import { http } from '@/lib/api/http'
import { BASE } from '@/lib/api/env'

type Embed = { enabled: boolean; token: string | null; domains: string[]; script_url: string | null; snippet: string | null; uses: number; note: string | null }
const api = {
  get: (id: string) => http<Embed>(`/embed/${id}`),
  set: (id: string, domains: string[]) => http<Embed>(`/embed/${id}`, { method: 'PUT', json: { domains } }),
  off: (id: string) => http<void>(`/embed/${id}`, { method: 'DELETE' }),
}
const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')

const HELPER = (url: string) => `// Your page draws everything. The widget only connects the call.
<script src="${url}" async></script>
<script>
  const W = window.DograhWidget
  pressHere.onclick = () => W.start()      // asks for the mic and starts the call
  endButton.onclick = () => W.stop()
  W.onStatusChange((s) => console.log(s))  // 'connecting' | 'connected' | 'failed' | 'idle'
  W.onCallConnected(() => { const st = W.getState() /* st.stream = mic, st.audioElement.srcObject = agent voice */ })
  W.onCallEnd(() => {})
</script>`

/** A website token for one live agent, in "headless" mode: your own page draws the button and the face. */
export function WebsiteEmbed({ agentId }: { agentId: string }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['embed', agentId], queryFn: () => api.get(agentId), enabled: !!agentId })
  const [sites, setSites] = React.useState('')
  React.useEffect(() => { if (q.data) setSites(q.data.domains.join(', ')) }, [q.data])
  const save = useMutation({
    mutationFn: () => api.set(agentId, sites.split(/[\s,]+/).filter(Boolean)),
    onSuccess: (d) => { qc.setQueryData(['embed', agentId], d); toast.success('Saved.') }, onError: say,
  })
  const off = useMutation({ mutationFn: () => api.off(agentId), onSuccess: () => { qc.invalidateQueries({ queryKey: ['embed', agentId] }); toast.success('Turned off.') }, onError: say })
  if (!agentId) return null
  const d = q.data
  // the widget file is served by this app, so the address always matches the site you are on
  const url = d?.script_url ? `${window.location.origin}${BASE}/embed/dograh-widget.js${d.script_url.slice(d.script_url.indexOf('?'))}` : ''
  return (
    <Card className="mt-4 p-6">
      <div className="flex items-center gap-2"><h3 className="font-semibold">Use your own design (custom button)</h3>{d?.enabled && <Badge tone="green">On</Badge>}</div>
      <p className="mb-3 mt-1 text-[13px] text-soft">For a button or animated face you built yourself. Your page starts the call and shows what it likes. Calls use your wallet like any call.</p>
      <Field label="Websites allowed to start calls (separate with commas)" className="mb-3 max-w-xl">
        <Input value={sites} onChange={(e) => setSites(e.target.value)} placeholder="www.yoursite.com, localhost:3000" />
      </Field>
      <div className="flex gap-2">
        <Button onClick={() => save.mutate()} disabled={save.isPending}>{d?.enabled ? 'Save websites' : 'Create website token'}</Button>
        {d?.enabled && <Button variant="ghost" className="text-bad" onClick={() => off.mutate()}>Turn off</Button>}
      </div>
      {d?.enabled && url && <div className="mt-4 space-y-3">
        {d.note && <p className="text-[13px] text-warn">{d.note}</p>}
        <div><div className="mb-1 text-[13px] font-medium">Script address <span className="font-normal text-soft">({d.uses} calls so far)</span></div>
          <div className="flex items-center gap-2"><code className="min-w-0 flex-1 truncate rounded-lg border bg-muted px-3 py-2 text-xs">{url}</code><CopyButton text={url} /></div></div>
        <div><div className="mb-1 text-[13px] font-medium">Starter code</div><CodeBlock code={HELPER(url)} /></div>
        <p className="text-[12px] text-soft">The widget doesn’t send “speaking / listening / thinking”. Work them out in your page from the microphone and the agent’s voice loudness.</p>
      </div>}
    </Card>
  )
}
