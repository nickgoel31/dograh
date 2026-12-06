import { useQuery } from '@tanstack/react-query'
import { Card, Progress } from '@/components/ui'
import { PageHeader, TableSkeleton } from '@/components/shared'
import { http } from '@/lib/api/http'
import { useUI } from '@/store/ui'

export type MyUsage = { sub_account: boolean; period: string; used_minutes: number; calls: number; cap_minutes: number | null; left_minutes: number | null; resets: string; days: { date: string; calls: number; minutes: number }[] }
export const useMyUsage = (enabled = true) => {
  const ws = useUI((s) => s.workspaceId); const mode = useUI((s) => s.mode)
  return useQuery({ queryKey: ['my-usage', ws, mode], queryFn: () => http<MyUsage>('/subaccounts/me/usage', { headers: { 'X-Environment': 'live' } }), enabled, refetchInterval: 60000 })
}
const fmt = (n: number) => (Math.round(n * 10) / 10).toLocaleString()

/** Calls and minutes this month, and for a sub-account how many minutes the main account's limit leaves. */
export default function UsagePage() {
  const { data, isPending } = useMyUsage()
  const pct = data?.cap_minutes ? Math.min(100, (100 * data.used_minutes) / data.cap_minutes) : 0
  return (
    <>
      <PageHeader title="Usage" subtitle="Your calls and minutes this month." />
      {isPending || !data ? <TableSkeleton rows={3} /> : (
        <div className="space-y-4">
          <Card className="p-5">
            <div className="flex flex-wrap items-end justify-between gap-2">
              <div><div className="text-[13px] text-soft">Minutes used this month</div><div className="num text-3xl font-semibold">{fmt(data.used_minutes)}{data.cap_minutes ? <span className="text-lg font-normal text-soft"> of {fmt(data.cap_minutes)}</span> : null}</div></div>
              {data.left_minutes != null && <div className="text-right"><div className="num text-xl font-semibold">{fmt(data.left_minutes)} min left</div><div className="text-xs text-soft">Resets on {new Date(data.resets).toLocaleDateString(undefined, { day: 'numeric', month: 'long' })}</div></div>}
            </div>
            {data.cap_minutes ? <Progress className="mt-4" value={pct} /> : <p className="mt-3 text-xs text-soft">{data.sub_account ? 'No monthly limit is set for this account.' : 'Your calls this month.'}</p>}
            {data.cap_minutes != null && data.left_minutes === 0 && <p className="mt-3 text-sm text-bad">The monthly limit is reached. New calls wait until it resets, or until the main account raises it.</p>}
          </Card>
          <div className="grid gap-4 sm:grid-cols-2"><Card className="p-5"><div className="text-[13px] text-soft">Calls this month</div><div className="num text-2xl font-semibold">{data.calls.toLocaleString()}</div></Card>
            <Card className="p-5"><div className="text-[13px] text-soft">Average call</div><div className="num text-2xl font-semibold">{data.calls ? fmt((data.used_minutes * 60) / data.calls) : 0} sec</div></Card></div>
          <Card className="overflow-hidden"><table className="w-full text-sm"><thead className="border-b bg-muted/50 text-left text-xs text-soft"><tr><th className="px-4 py-3">Day</th><th className="px-4 py-3">Calls</th><th className="px-4 py-3">Minutes</th></tr></thead>
            <tbody>{data.days.length ? data.days.map((d) => <tr key={d.date} className="border-b last:border-0"><td className="px-4 py-3">{new Date(d.date).toLocaleDateString(undefined, { day: 'numeric', month: 'short' })}</td><td className="num px-4 py-3">{d.calls}</td><td className="num px-4 py-3">{fmt(d.minutes)}</td></tr>) : <tr><td colSpan={3} className="px-4 py-6 text-center text-soft">No calls yet this month.</td></tr>}</tbody></table></Card>
        </div>)}
    </>
  )
}
