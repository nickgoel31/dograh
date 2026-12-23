import * as React from 'react'
import { toast } from 'sonner'
import QRCode from 'qrcode'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Badge, Button, Card, Field, Input } from '@/components/ui'
import { manualPayApi, type Claim } from '@/lib/api/manualpay'
import { money } from '@/lib/utils'

const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')

/** Reads a picture into a small data: URL (shrunk first so a phone screenshot fits). */
async function pictureToUrl(file: File, max = 900): Promise<string> {
  const url = URL.createObjectURL(file)
  try {
    const img = await new Promise<HTMLImageElement>((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => bad(new Error('That file is not a picture.')); i.src = url })
    const scale = Math.min(1, max / Math.max(img.width, img.height))
    const c = document.createElement('canvas'); c.width = Math.round(img.width * scale); c.height = Math.round(img.height * scale)
    c.getContext('2d')!.drawImage(img, 0, 0, c.width, c.height)
    return c.toDataURL('image/jpeg', 0.8)
  } finally { URL.revokeObjectURL(url) }
}

/** The QR any UPI app can scan, made from the UPI id (with the amount filled in when we know it). Empty until the id looks complete. */
function useUpiQr(upiId?: string | null, name?: string | null, amount?: number) {
  const [src, setSrc] = React.useState('')
  React.useEffect(() => {
    const id = (upiId ?? '').trim()
    let live = true
    if (!/^[\w.-]{2,}@[a-z0-9.-]{2,}$/i.test(id)) { setSrc(''); return }
    const q = [`pa=${encodeURIComponent(id).replace('%40', '@')}`, name?.trim() ? `pn=${encodeURIComponent(name.trim())}` : '', amount && amount > 0 ? `am=${amount.toFixed(2)}` : '', 'cu=INR'].filter(Boolean).join('&')
    QRCode.toDataURL(`upi://pay?${q}`, { width: 400, margin: 2 }).then((d) => { if (live) setSrc(d) }).catch(() => { if (live) setSrc('') })
    return () => { live = false }
  }, [upiId, name, amount])
  return src
}

const tone = (s: Claim['status']) => (s === 'credited' ? 'green' : s === 'rejected' ? 'red' : 'orange')

/** For a company or a main account: where to be paid, and the payments customers say they made. */
export function ReceivePanel({ who = 'customers' }: { who?: string }) {
  const qc = useQueryClient()
  const mine = useQuery({ queryKey: ['mp-mine'], queryFn: manualPayApi.mine })
  const inbox = useQuery({ queryKey: ['mp-inbox'], queryFn: manualPayApi.inbox, refetchInterval: 60000 })
  const [f, setF] = React.useState({ upi_id: '', payee_name: '', note: '', qr_image: '' })
  const [open, setOpen] = React.useState<string | null>(null)
  const [amt, setAmt] = React.useState<Record<string, string>>({})
  const autoQr = useUpiQr(f.upi_id, f.payee_name)
  React.useEffect(() => { if (mine.data) setF({ upi_id: mine.data.upi_id ?? '', payee_name: mine.data.payee_name ?? '', note: mine.data.note ?? '', qr_image: mine.data.qr_image ?? '' }) }, [mine.data])
  const save = async () => { try { await manualPayApi.save({ ...f, enabled: true }); toast.success('Payment details saved'); qc.invalidateQueries({ queryKey: ['mp-mine'] }) } catch (e) { say(e) } }
  const decide = async (c: Claim, ok: boolean) => {
    try {
      if (ok) { const n = Number(amt[c.id] ?? c.amount); await manualPayApi.credit(c.id, { amount: n > 0 ? n : undefined }); toast.success('Credited') }
      else await manualPayApi.reject(c.id, { note: 'Payment not received' })
      qc.invalidateQueries({ queryKey: ['mp-inbox'] })
    } catch (e) { say(e) }
  }
  const pending = (inbox.data?.claims ?? []).filter((c) => c.status === 'pending')
  const done = (inbox.data?.claims ?? []).filter((c) => c.status !== 'pending')
  return (
    <div className="space-y-4">
      <Card className="space-y-3 p-4">
        <div><h3 className="font-semibold">Get paid by UPI or QR</h3><p className="text-sm text-soft">Your {who} see this, pay you directly, and send you the payment screenshot. Then you add the money here.</p></div>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="UPI id (Paytm, PhonePe, any)"><Input value={f.upi_id} onChange={(e) => setF({ ...f, upi_id: e.target.value })} placeholder="yourname@paytm" /></Field>
          <Field label="Name shown to payers"><Input value={f.payee_name} onChange={(e) => setF({ ...f, payee_name: e.target.value })} placeholder="Your business name" /></Field>
        </div>
        <Field label="QR picture"><div className="flex items-center gap-3">
          {(f.qr_image || autoQr) && <img src={f.qr_image || autoQr} alt="Your payment QR" className="h-24 w-24 rounded-lg border bg-white object-contain" />}
          <input type="file" accept="image/*" onChange={async (e) => { const file = e.target.files?.[0]; if (file) try { setF({ ...f, qr_image: await pictureToUrl(file, 700) }) } catch (er) { say(er) } }} className="text-sm" />
          {f.qr_image && <Button size="sm" variant="ghost" onClick={() => setF({ ...f, qr_image: '' })}>Remove</Button>}
        </div></Field>
        <p className="text-xs text-soft">The QR is made from your UPI id automatically. Upload your own only if you want to show a different one.</p>
        <Field label="A note for payers (optional)"><Input value={f.note} onChange={(e) => setF({ ...f, note: e.target.value })} placeholder="Send the screenshot after paying" /></Field>
        <div className="flex justify-end"><Button variant="primary" onClick={save}>Save payment details</Button></div>
      </Card>
      <Card className="p-0">
        <div className="border-b p-4"><h3 className="font-semibold">Payments to check {pending.length > 0 && <Badge tone="orange">{pending.length}</Badge>}</h3></div>
        {!pending.length ? <p className="p-4 text-sm text-soft">Nothing waiting. When someone says they paid, it shows up here with their screenshot.</p> : pending.map((c) => (
          <div key={c.id} className="space-y-2 border-b p-4 last:border-0">
            <div className="flex flex-wrap items-center justify-between gap-2"><div><span className="font-medium">{c.from}</span> says they paid <b>{money(c.amount)}</b>{c.reference && <span className="text-soft"> · ref {c.reference}</span>}</div>
              {c.screenshot && <button className="text-sm text-accent hover:underline" onClick={() => setOpen(open === c.id ? null : c.id)}>{open === c.id ? 'Hide screenshot' : 'View screenshot'}</button>}</div>
            {open === c.id && c.screenshot && <img src={c.screenshot} alt="Payment screenshot" className="max-h-80 rounded-lg border" />}
            <div className="flex flex-wrap items-center gap-2"><span className="text-sm text-soft">Add</span><Input className="h-8 w-28" type="number" min={0} step="any" value={amt[c.id] ?? String(c.amount)} onChange={(e) => setAmt({ ...amt, [c.id]: e.target.value })} />
              <Button size="sm" variant="primary" onClick={() => decide(c, true)}>Money received, add it</Button><Button size="sm" variant="ghost" className="text-bad" onClick={() => decide(c, false)}>Not received</Button></div>
          </div>))}
      </Card>
      {done.length > 0 && <Card className="p-0"><div className="border-b p-4"><h3 className="font-semibold">Earlier</h3></div>{done.slice(0, 10).map((c) => (
        <div key={c.id} className="flex items-center justify-between border-b p-3 text-sm last:border-0"><span>{c.from} · {money(c.credited ?? c.amount)}</span><Badge tone={tone(c.status)}>{c.status === 'credited' ? 'Added' : 'Declined'}</Badge></div>))}</Card>}
    </div>
  )
}

/** For a customer or sub-account: pay the company by UPI or QR and send the proof. Shows nothing when there is nobody to pay. */
export function PayCard({ inline }: { inline?: boolean }) { // inline: it stands where the online "Add money" box would be
  const qc = useQueryClient()
  const p = useQuery({ queryKey: ['mp-payee'], queryFn: manualPayApi.payee, retry: false })
  const claims = useQuery({ queryKey: ['mp-claims'], queryFn: manualPayApi.claims, enabled: !!p.data?.available })
  const [f, setF] = React.useState({ amount: '', reference: '', screenshot: '' })
  const [busy, setBusy] = React.useState(false)
  const autoQr = useUpiQr(p.data?.upi_id, p.data?.payee_name, Number(f.amount) || undefined)
  if (!p.data?.available) return null
  const send = async () => {
    const n = Number(f.amount)
    if (!(n > 0)) return toast.error('Enter the amount you paid.')
    setBusy(true)
    try { await manualPayApi.send({ amount: n, reference: f.reference.trim() || undefined, screenshot: f.screenshot || undefined }); toast.success('Sent. You will get the money in your wallet once it is checked.'); setF({ amount: '', reference: '', screenshot: '' }); qc.invalidateQueries({ queryKey: ['mp-claims'] }) } catch (e) { say(e) } finally { setBusy(false) }
  }
  return (
    <Card className={inline ? 'space-y-3 p-6' : 'mb-6 space-y-3 p-4'}>
      <div><h3 className="font-semibold">Pay {p.data.to} by UPI</h3><p className="text-sm text-soft">{p.data.note || 'Pay using any UPI app, then send the screenshot below.'}</p></div>
      <div className="flex flex-wrap items-center gap-5">
        {(p.data.qr_image || autoQr) && <img src={p.data.qr_image || autoQr} alt="Payment QR" className="h-40 w-40 rounded-lg border bg-white object-contain" />}
        <div className="text-sm">{p.data.upi_id && <div>UPI id: <b className="select-all">{p.data.upi_id}</b></div>}{p.data.payee_name && <div className="text-soft">{p.data.payee_name}</div>}</div>
      </div>
      <div className={inline ? 'grid gap-3' : 'grid gap-3 sm:grid-cols-3'}>
        <Field label="Amount you paid (₹)"><Input type="number" min={0} step="any" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
        <Field label="UPI reference (optional)"><Input value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value })} placeholder="12 digit number" /></Field>
        <Field label="Payment screenshot"><input type="file" accept="image/*" className="text-sm" onChange={async (e) => { const file = e.target.files?.[0]; if (file) try { setF({ ...f, screenshot: await pictureToUrl(file) }) } catch (er) { say(er) } }} /></Field>
      </div>
      <div className="flex justify-end"><Button variant="primary" disabled={busy} onClick={send}>{busy ? 'Sending…' : 'I have paid, send proof'}</Button></div>
      {!!claims.data?.claims.length && <div className="divide-y rounded-lg border text-sm">{claims.data.claims.slice(0, 5).map((c) => (
        <div key={c.id} className="flex items-center justify-between p-2.5"><span>{money(c.amount)}{c.reference && <span className="text-soft"> · {c.reference}</span>}</span><Badge tone={tone(c.status)}>{c.status === 'pending' ? 'Being checked' : c.status === 'credited' ? 'Added to your wallet' : 'Declined'}</Badge></div>))}</div>}
    </Card>
  )
}
