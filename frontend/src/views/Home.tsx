import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { getLeaderboard, getLeaderboardIndex, getMeta, getRoutes } from '../data/client'
import type { Meta } from '../data/contract'
import { Search } from '../components/Search'
import { RouteLink, Status, Toggle, Empty, routeFor } from '../components/ui'
import { fmtDate, fmtDelay, fmtInt, fmtMonth, fmtPct, fmtRate, fmtDateTime } from '../lib/format'
import { isLowCoverage } from '../lib/stats'

/** Collector is "catching up" when its last flush is > 2 h before the export. */
export const isStale = (m: Meta) => !m.collector.last_flush_at || new Date(m.generated_at).getTime() - new Date(m.collector.last_flush_at).getTime() > 2 * 3600_000

function Leaderboard() {
  const idx = useQuery({ queryKey: ['lbIndex'], queryFn: getLeaderboardIndex })
  const [month, setMonth] = useState<string>()
  const [side, setSide] = useState<'worst' | 'best'>('worst')
  const m = month ?? idx.data?.[0]?.month
  const routes = useQuery({ queryKey: ['routes'], queryFn: getRoutes })
  const lb = useQuery({ queryKey: ['lb', m], queryFn: () => getLeaderboard(m!), enabled: !!m })
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h2 className="text-xl font-semibold">{side === 'worst' ? '10 least reliable routes' : '10 most reliable routes'}{m && <> · {fmtMonth(m)}</>}</h2>
        <div className="flex flex-wrap items-center gap-3">
          <Toggle label="Ranking" value={side} onChange={setSide} options={[{ v: 'worst', label: 'Worst' }, { v: 'best', label: 'Best' }]} />
          {idx.data && (
            <label className="text-sm">Month{' '}
              <select value={m} onChange={(e) => setMonth(e.target.value)} className="rounded border border-slate-300 bg-transparent px-2 py-1 dark:border-slate-700">
                {idx.data.map((x) => <option key={x.month} value={x.month} className="text-slate-900">{fmtMonth(x.month)}</option>)}
              </select>
            </label>
          )}
        </div>
      </div>
      <Status q={idx} notFound="No leaderboard has been published yet.">
        {(i) => i.length === 0 ? <Empty>No months have enough data to rank yet.</Empty> : (
          <Status q={lb} h="h-64">
            {(l) => (
              <>
                {l[side].length === 0 ? <Empty>No route has enough observations this month (minimum {fmtInt(l.min_obs)}).</Empty> : (
                  <div className="overflow-x-auto">
                    <table className="w-full min-w-[34rem] text-left text-sm tabular-nums">
                      <thead><tr className="text-slate-600 dark:text-slate-400">
                        <th className="py-1 pr-2 font-medium">#</th><th className="pr-2 font-medium">Route</th><th className="pr-2 text-right font-medium">On time</th>
                        <th className="pr-2 text-right font-medium">Cancelled</th><th className="pr-2 text-right font-medium">p90 delay</th><th className="text-right font-medium">n (low-conf.)</th>
                      </tr></thead>
                      <tbody>
                        {l[side].map((r) => (
                          <tr key={r.route} className="border-t border-slate-200 dark:border-slate-800">
                            <td className="py-2 pr-2">{r.rank}</td>
                            <td className="pr-2"><RouteLink route={routeFor(r.route, routes.data)} />{isLowCoverage(r) && <span className="ml-2 rounded bg-amber-100 px-1 text-xs text-amber-900" title={`Collector coverage ${fmtRate(r.coverage)}`}>partial data</span>}</td>
                            <td className="pr-2 text-right font-semibold">{fmtPct(r.on_time_pct)}</td>
                            <td className="pr-2 text-right">{fmtRate(r.cancel_rate)}</td>
                            <td className="pr-2 text-right">{fmtDelay(r.p90_delay_secs)}</td>
                            <td className="text-right">{fmtInt(r.n)} ({fmtInt(r.n_low_conf)})</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
                <p className="text-xs text-slate-600 dark:text-slate-400">
                  Ranked by on-time %, ties broken by p90 delay. Routes with fewer than {fmtInt(l.min_obs)} observations are not ranked
                  {l.excluded_low_volume.length > 0 && <> ({l.excluded_low_volume.map((r, i) => <span key={r}>{i > 0 && ', '}<Link to={`/route/${encodeURIComponent(r)}`}>{r}</Link></span>)})</>}.
                </p>
              </>
            )}
          </Status>
        )}
      </Status>
    </section>
  )
}

export function Home() {
  const meta = useQuery({ queryKey: ['meta'], queryFn: getMeta })
  return (
    <>
      <section className="space-y-2">
        <h1 className="text-3xl font-bold">Is your bus always late, or just late today?</h1>
        <p className="text-slate-700 dark:text-slate-300">Edmonton Transit’s own app shows what’s happening now. This site archives the realtime feed so you can see how each route and stop actually performs over weeks.</p>
        {meta.data && (
          <p className="text-sm text-slate-600 dark:text-slate-400">
            {meta.data.data_start ? <>Data since {fmtDate(meta.data.data_start)} · </> : <>No data collected yet · </>}last updated {fmtDateTime(meta.data.generated_at)}
          </p>
        )}
        {meta.error && <p role="alert" className="text-sm text-red-700 dark:text-red-400">Couldn’t load data status: {meta.error.message}</p>}
        {meta.data && isStale(meta.data) && (
          <p role="status" className="rounded border border-slate-300 bg-slate-50 p-2 text-sm dark:border-slate-700 dark:bg-slate-900">The collector is catching up, so the newest hours may be missing from these numbers.</p>
        )}
      </section>
      <div className="grid gap-4 sm:grid-cols-2"><Search kind="route" /><Search kind="stop" /></div>
      <Leaderboard />
    </>
  )
}
