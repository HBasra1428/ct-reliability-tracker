import { useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getRoutes, getStopIndex } from '../data/client'
import { places, routeLabel } from '../lib/format'
import { Plate } from './ui'

const norm = (s: string | null | undefined) => (s ?? '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '')
/** Exact matches first, then prefix, then substring; stable otherwise. */
export function rank<T>(items: T[], q: string, keys: (t: T) => (string | null | undefined)[]): T[] {
  const n = norm(q).trim()
  if (!n) return []
  const score = (t: T) => { const k = keys(t).map(norm); return k.includes(n) ? 0 : k.some((x) => x.startsWith(n)) ? 1 : k.some((x) => x.includes(n)) ? 2 : 3 }
  return items.map((t) => [score(t), t] as const).filter(([s]) => s < 3).sort((a, b) => a[0] - b[0]).slice(0, 5).map(([, t]) => t)
}

/** One box for routes and stops. The index files load the first time it is focused. */
export function Search({ big = false }: { big?: boolean }) {
  const [q, setQ] = useState('')
  const [armed, setArmed] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const go = useNavigate()
  const routes = useQuery({ queryKey: ['routes'], queryFn: getRoutes, enabled: armed })
  const stops = useQuery({ queryKey: ['stopIndex'], queryFn: getStopIndex, enabled: armed })
  const error = routes.error ?? stops.error
  const is = (x: string | null) => norm(x) === norm(q).trim()
  const hits = [
    ...rank(routes.data ?? [], q, (r) => [routeLabel(r), r.route_id, r.long_name]).map((r) => ({ exact: is(routeLabel(r)) || is(r.route_id), to: `/route/${encodeURIComponent(r.route_id)}`, mark: <Plate route={r} />, text: places(r.long_name).join(' – ') })),
    ...rank(stops.data ?? [], q, (s) => [s.stop_code, s.name, s.stop_id]).map((s) => ({ exact: is(s.stop_code), to: `/stop/${encodeURIComponent(s.stop_id)}`, mark: <span className="w-14 shrink-0 text-sm font-bold tabular-nums">Stop {s.stop_code ?? s.stop_id}</span>, text: s.name })),
  ]
  const id = big ? 'search' : 'search-small'
  return (
    <form role="search" className="relative" onSubmit={(e) => {
      e.preventDefault()
      // Open a page only when it is clearly the one meant; otherwise move into the list so the rider picks.
      if (hits[0] && (hits[0].exact || hits.length === 1)) { setQ(''); void go(hits[0].to) }
      else (e.currentTarget.querySelector<HTMLElement>('ul a') ?? input.current)?.focus()
    }}>
      <label htmlFor={id} className={big ? 'mb-2 block font-bold' : 'sr-only'}>Route number, stop name or stop number</label>
      <div className={`flex items-stretch ${big ? 'h-16 border-4 border-sign-ink bg-white text-sign-ink sm:h-20' : 'h-11 border-2 border-ink'}`}>
        <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="3.5" className={`shrink-0 self-center ${big ? 'ml-3 size-7 sm:ml-5 sm:size-9' : 'ml-3 size-5'}`}><circle cx="10" cy="10" r="7" /><path d="m15 15 7 7" /></svg>
        <input id={id} ref={input} type="search" value={q} onFocus={() => setArmed(true)} onChange={(e) => setQ(e.target.value)} autoComplete="off"
          placeholder={big ? 'Try 8 or University' : 'Route or stop'}
          className={`w-full min-w-0 appearance-none rounded-none bg-transparent font-semibold placeholder:font-medium ${big ? 'px-3 text-xl placeholder:text-[#5a6165] sm:px-4 sm:text-3xl' : 'px-2 placeholder:text-soft'}`} />
        {big && <button className="shrink-0 bg-sign-ink px-4 text-lg font-bold text-white hover:underline active:translate-y-px sm:px-9 sm:text-2xl">Search</button>}
      </div>
      {q.trim() && (
        <ul className="absolute inset-x-0 top-full z-10 border-4 border-t-0 border-ink bg-ground text-ink">
          {error ? <li role="alert" className="px-4 py-3">Search didn’t load: {error.message}</li>
            : hits.length ? hits.map((h) => (
              <li key={h.to} className="border-t border-line first:border-t-0">
                <Link to={h.to} onClick={() => setQ('')} className="flex min-h-12 items-center gap-3 px-4 py-2 leading-tight no-underline hover:bg-alt focus-visible:bg-alt">{h.mark}<span>{h.text}</span></Link>
              </li>
            ))
              : <li className="px-4 py-3 text-soft">{routes.isPending || stops.isPending ? 'Loading…' : `No route or stop matches “${q}”.`}</li>}
        </ul>
      )}
    </form>
  )
}
