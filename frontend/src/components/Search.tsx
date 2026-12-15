import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getRoutes, getStopIndex } from '../data/client'
import { routeLabel } from '../lib/format'

const norm = (s: string | null | undefined) => (s ?? '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
/** Prefix matches first, then substring; stable otherwise. */
export function rank<T>(items: T[], q: string, keys: (t: T) => (string | null | undefined)[]): T[] {
  const n = norm(q).trim()
  if (!n) return []
  const score = (t: T) => { const k = keys(t).map(norm); return k.some((x) => x.startsWith(n)) ? 0 : k.some((x) => x.includes(n)) ? 1 : 2 }
  return items.map((t) => [score(t), t] as const).filter(([s]) => s < 2).sort((a, b) => a[0] - b[0]).slice(0, 8).map(([, t]) => t)
}

/** Client-side search. The index file loads the first time the box is focused. */
export function Search({ kind }: { kind: 'route' | 'stop' }) {
  const [q, setQ] = useState('')
  const [armed, setArmed] = useState(false)
  const routes = useQuery({ queryKey: ['routes'], queryFn: getRoutes, enabled: armed && kind === 'route' })
  const stops = useQuery({ queryKey: ['stopIndex'], queryFn: getStopIndex, enabled: armed && kind === 'stop' })
  const err = (kind === 'route' ? routes : stops).error
  const hits = kind === 'route'
    ? rank(routes.data ?? [], q, (r) => [r.short_name, r.route_id, r.long_name]).map((r) => ({ to: `/route/${encodeURIComponent(r.route_id)}`, text: `${routeLabel(r)} ${r.long_name ?? ''}` }))
    : rank(stops.data ?? [], q, (s) => [s.name, s.stop_code, s.stop_id]).map((s) => ({ to: `/stop/${encodeURIComponent(s.stop_id)}`, text: `${s.name}${s.stop_code ? ` (#${s.stop_code})` : ''}` }))
  return (
    <div className="relative">
      <label className="block text-sm font-medium" htmlFor={`search-${kind}`}>{kind === 'route' ? 'Find a route' : 'Find a stop'}</label>
      <input id={`search-${kind}`} type="search" value={q} onFocus={() => setArmed(true)} onChange={(e) => setQ(e.target.value)} autoComplete="off"
        placeholder={kind === 'route' ? 'e.g. 8 or Southgate' : 'e.g. University or 2201'}
        className="mt-1 w-full rounded-lg border border-slate-300 bg-transparent px-3 py-2 dark:border-slate-700" />
      {err && <p role="alert" className="mt-1 text-sm text-red-700 dark:text-red-400">Search data failed to load: {err.message}</p>}
      {q.trim() && !err && (
        <ul className="mt-1 divide-y divide-slate-200 rounded-lg border border-slate-200 text-sm dark:divide-slate-800 dark:border-slate-800">
          {hits.length ? hits.map((h) => <li key={h.to}><Link to={h.to} className="block px-3 py-2">{h.text}</Link></li>)
            : <li className="px-3 py-2 text-slate-600 dark:text-slate-400">{(kind === 'route' ? routes : stops).isPending ? 'Loading…' : `No ${kind} matches “${q}”.`}</li>}
        </ul>
      )}
    </div>
  )
}
