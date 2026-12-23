import * as React from 'react'
import { toast } from 'sonner'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Button, Field, Input, Select } from '@/components/ui'
import { http } from '@/lib/api/http'
import { useMe } from '@/lib/useMe'

export const PRODUCTS = [
  { id: 'voice', name: 'Voice Agents' }, { id: 'chat', name: 'Chat Agents' }, { id: 'ivr', name: 'Swarvo IVR' }, { id: 'api', name: 'Swarvo API' },
] as const
export type Login = { email: string; role: string; since?: string | null }
const say = (e: unknown) => toast.error(e instanceof Error ? e.message : 'Something went wrong. Please try again.')

/** Tick boxes for the products a sub-account may use. At least one stays ticked. */
export function ProductPicker({ value, onChange, disabled }: { value: string[]; onChange: (v: string[]) => void; disabled?: boolean }) {
  const onCompany = !!useMe().data?.branding?.reseller
  const list = onCompany ? PRODUCTS.filter((p) => p.id === 'voice' || p.id === 'ivr').map((p) => ({ ...p, name: p.name.replace(/^Swarvo /, '') })) : PRODUCTS
  return (
    <div className="grid gap-2 sm:grid-cols-2">
      {list.map((p) => {
        const on = value.includes(p.id)
        return (
          <label key={p.id} className="flex cursor-pointer items-center gap-2 rounded-xl border px-3 py-2 text-sm">
            <input type="checkbox" checked={on} disabled={disabled || (on && value.length === 1)}
              onChange={() => onChange(on ? value.filter((x) => x !== p.id) : PRODUCTS.map((x) => x.id).filter((x) => x === p.id || value.includes(x)))} />
            {p.name}
          </label>)
      })}
    </div>
  )
}

/** Emails and passwords that sign in straight to one sub-account. `base` is the logins address (main account or platform owner). */
export function SignIns({ base, list, onChanged }: { base: string; list?: Login[]; onChanged?: () => void }) {
  const qc = useQueryClient()
  const q = useQuery({ queryKey: ['logins', base], queryFn: () => http<Login[]>(base), enabled: list === undefined })
  const rows = list ?? q.data ?? []
  const [email, setEmail] = React.useState('')
  const [password, setPassword] = React.useState('')
  const [role, setRole] = React.useState('admin')
  const [busy, setBusy] = React.useState(false)
  const done = (msg: string) => { toast.success(msg); qc.invalidateQueries({ queryKey: ['logins', base] }); onChanged?.() }
  const add = async () => {
    if (!email.trim() || password.length < 8) return toast.error('Enter an email and a password of at least 8 characters.')
    setBusy(true)
    try { await http(base, { method: 'POST', json: { email: email.trim(), password, role } }); setEmail(''); setPassword(''); done('Sign-in added') } catch (e) { say(e) } finally { setBusy(false) }
  }
  const reset = async (who: string) => {
    const pw = window.prompt(`New password for ${who} (at least 8 characters)`)
    if (!pw) return
    if (pw.length < 8) return toast.error('At least 8 characters.')
    try { await http(`${base}/password`, { method: 'PUT', json: { email: who, password: pw } }); done('Password changed') } catch (e) { say(e) }
  }
  const remove = async (who: string) => {
    if (!window.confirm(`Remove the sign-in ${who}? They can no longer open this sub-account.`)) return
    try { await http(`${base}?email=${encodeURIComponent(who)}`, { method: 'DELETE' }); done('Sign-in removed') } catch (e) { say(e) }
  }
  return (
    <div className="space-y-3">
      {rows.length ? (
        <div className="divide-y rounded-xl border">
          {rows.map((l) => (
            <div key={l.email} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-sm">
              <div><div className="font-medium">{l.email}</div><div className="text-xs capitalize text-soft">{l.role}</div></div>
              <div className="flex gap-1"><Button size="sm" variant="ghost" onClick={() => reset(l.email)}>Change password</Button><Button size="sm" variant="ghost" className="text-bad" onClick={() => remove(l.email)}>Remove</Button></div>
            </div>))}
        </div>) : <p className="text-xs text-soft">No sign-ins yet. Add one so this sub-account can log in with its own email and password and see only itself.</p>}
      <div className="grid gap-2 sm:grid-cols-[1fr_1fr_auto_auto]">
        <Field label="Email"><Input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="branch@company.com" /></Field>
        <Field label="Password"><Input type="text" value={password} onChange={(e) => setPassword(e.target.value)} placeholder="At least 8 characters" /></Field>
        <Field label="Role"><Select value={role} onChange={(e) => setRole(e.target.value)}><option value="admin">Admin</option><option value="developer">Developer</option><option value="viewer">Viewer</option></Select></Field>
        <div className="flex items-end"><Button variant="primary" disabled={busy} onClick={add}>{busy ? 'Adding…' : 'Add'}</Button></div>
      </div>
    </div>
  )
}
