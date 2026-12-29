import { readFileSync } from 'node:fs'
import { destination, fmtBandTime, fmtClock, fmtDate, fmtDateTime, fmtDelay, fmtHour, fmtPct, fmtRate, places, routeLabel } from './format'
import { fillDays, isLowCoverage, network, per100, rankRoutes, statsToTiles } from './stats'
import { plate } from './colors'
import { rank } from '../components/Search'
import { unpack } from './columnar'
import { tripStory } from './story'
import type { Meta, RouteFile, RouteSummary, Stats, TripsFile } from '../data/contract'

const fx = <T,>(p: string) => JSON.parse(readFileSync(`public/data/${p}`, 'utf8')) as T

test('delay format', () => {
  expect(fmtDelay(200)).toBe('+3:20')
  expect(fmtDelay(-45)).toBe('−0:45')
  expect(fmtDelay(0)).toBe('+0:00')
  expect(fmtDelay(null)).toBe('n/a')
})
test('after-midnight hours and clock', () => {
  expect(fmtHour(17)).toBe('17:00')
  expect(fmtHour(25)).toBe('01:00 (after midnight)')
  expect(fmtClock(24 * 3600 + 25 * 60)).toBe('12:25 am (after midnight)')
  expect(fmtClock(7 * 3600 + 30 * 60)).toBe('7:30 am')
  expect(fmtPct(null)).toBe('n/a')
})
test('n = 0 stats give n/a tiles, never 0', () => {
  const s: Stats = { n: 0, on_time_pct: null, early_pct: null, late_pct: null, p50_delay_secs: null, p90_delay_secs: null, trips_scheduled: 0, trips_observed: 0, trips_cancelled: 0, cancel_rate: null, missing_rate: null, coverage: null, n_low_conf: 0 }
  const tiles = statsToTiles(s)
  expect(tiles.every((t) => t.value === 'n/a')).toBe(true)
  expect(tiles.find((t) => t.key === 'on_time')!.value).toBe('n/a')
  expect(tiles.find((t) => t.key === 'p90')!.value).toBe('n/a')
})
test('stats with data map to tiles', () => {
  const t = statsToTiles(fx<RouteFile>('routes/500X.json').windows['28d'].overall)
  expect(t.find((x) => x.key === 'cancel')!.value).toMatch(/^\d+\.\d%$/)
  expect(t.find((x) => x.key === 'on_time')!.empty).toBe(false)
})
test('columnar unpack and story', () => {
  const f = fx<TripsFile>('trips/2026-12-14/008.json')
  const t = f.trips.find((x) => !x.cancelled && x.stops.delay.some((d) => d == null))!
  const pts = unpack(t.stops)
  expect(pts).toHaveLength(t.stops.seq.length)
  expect(pts.some((p) => p.skipped && p.delay === null)).toBe(true)
  expect(tripStory(pts, (id) => id ?? '?')).toMatch(/^Left .*arrived .*\.$/)
  expect(tripStory([], (id) => id ?? '?')).toMatch(/Not enough/)
})
test('story names the biggest loss', () => {
  const mk = (stopId: string, delay: number) => ({ seq: 1, stopId, schedSecs: 0, delay, nUpdates: 1, skipped: false, lowConf: false })
  expect(tripStory([mk('A', 120), mk('B', 130), mk('C', 490), mk('D', 420)], (i) => i ?? '?')).toBe('Left 2 min late, lost 6 min between B and C, arrived 7 min late.')
})
test('story never reports a far-ahead prediction as what happened', () => {
  const mk = (stopId: string, delay: number, lowConf: boolean) => ({ seq: 1, stopId, schedSecs: 0, delay, nUpdates: 1, skipped: false, lowConf })
  const id = (i: string | null) => i ?? '?'
  expect(tripStory([mk('A', 0, true), mk('B', 0, true), mk('C', 0, true)], id)).toMatch(/^Not enough recorded stops/)
  expect(tripStory([mk('A', 120, false), mk('B', 480, false), mk('C', 0, true)], id)).toBe('Left 2 min late, lost 6 min between A and B, was 8 min late at B, the last stop we recorded.')
  expect(tripStory([mk('A', 0, true), mk('B', 120, false), mk('C', 130, false)], id)).toBe('Was 2 min late at B, held steady along the way, arrived 2 min late.')
})

test('null-safe formatters', () => {
  expect(fmtDate(null)).toBe('n/a')
  expect(fmtDateTime(null)).toBe('n/a')
  expect(fmtClock(null)).toBe('n/a')
})
test('rates are already 0–100; band end past 24h', () => {
  expect(fmtRate(8.7)).toBe('8.7%')
  expect(fmtBandTime('28:00')).toBe('04:00 (next day)')
  expect(fmtBandTime('07:00')).toBe('07:00')
})
test('low coverage is < 95 and unknown coverage is not flagged', () => {
  const base = fx<RouteFile>('routes/500X.json').windows['28d'].overall
  expect(isLowCoverage({ ...base, coverage: 62 })).toBe(true)
  expect(isLowCoverage({ ...base, coverage: 98.5 })).toBe(false)
  expect(isLowCoverage({ ...base, coverage: null })).toBe(false)
})

test('per100 always adds up to 100 and is null without data', () => {
  expect(per100({ on_time_pct: 55.8, late_pct: 12.8 })).toEqual({ early: 31, on: 56, late: 13 })
  expect(per100({ on_time_pct: 0.5, late_pct: 99.5 })).toEqual({ early: 0, on: 1, late: 99 })
  expect(per100({ on_time_pct: null, late_pct: null })).toBeNull()
})
test('ranking: least on time first; school specials only when asked; thin and unseen routes never', () => {
  const mk = (route_id: string, on_time_pct: number, n: number, trips_scheduled: number) => ({ route_id, last28: { n, on_time_pct, late_pct: 0, p90_delay_secs: 0, trips_scheduled } }) as unknown as RouteSummary
  const rows = [mk('8', 56, 9000, 1900), mk('626', 24, 900, 34), mk('9', 50, 9000, 1900), mk('204', 10, 40, 48), { route_id: '930', last28: null } as unknown as RouteSummary]
  const meta = { data_start: '2026-12-14', data_end: '2026-12-27' } as Meta
  expect(rankRoutes(rows, meta, true).map((r) => r.route_id)).toEqual(['9', '8'])
  expect(rankRoutes(rows, meta, false).map((r) => r.route_id)).toEqual(['626', '9', '8'])
  expect(network([mk('a', 100, 300, 1), mk('b', 0, 100, 1)]).on_time_pct).toBe(75)
  expect(network([]).on_time_pct).toBeNull()
})
test('riders search by the number on the bus, not the feed id', () => {
  expect(routeLabel({ short_name: '008', route_id: '008' })).toBe('8')
  expect(routeLabel({ short_name: null, route_id: '500X' })).toBe('500X')
  expect(destination('8 University', '8')).toBe('University')
  expect(destination('80 Street', '8')).toBe('80 Street')
  expect(destination(null, '8')).toBeNull()
  expect(places("Rapperswill - Gov't Centre")).toEqual(['Rapperswill', "Gov't Centre"])
  expect(places('Capilano-Vimy Ridge')).toEqual(['Capilano-Vimy Ridge'])
  expect(rank(['80', '8', '108'], '8', (x) => [x])).toEqual(['8', '80', '108'])
})
test('days without data break the line instead of being bridged', () => {
  const d = fillDays([{ service_date: '2026-12-21', on_time_pct: 53 }, { service_date: '2026-12-23', on_time_pct: 56 }])
  expect(d.map((x) => x.on_time_pct)).toEqual([53, null, 56])
  expect(fillDays([])).toEqual([])
})
test('route plates pick the readable text colour', () => {
  expect(plate('005087').color).toBe('#ffffff')
  expect(plate('FFC629').color).toBe('#16191b')
  expect(plate('F37727').color).toBe('#16191b')
})
