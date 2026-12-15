import { readFileSync } from 'node:fs'
import { fmtClock, fmtDelay, fmtHour, fmtPct } from './format'
import { statsToTiles } from './stats'
import { unpack } from './columnar'
import { tripStory } from './story'
import type { RouteFile, TripsFile } from '../data/contract'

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
  const s = fx<RouteFile>('routes/930.json').windows['28d'].overall
  expect(s.on_time_pct).toBeNull()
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
  expect(tripStory(pts, (id) => id)).toMatch(/^Left .*arrived .*\.$/)
  expect(tripStory([], (id) => id)).toMatch(/Not enough/)
})
test('story names the biggest loss', () => {
  const mk = (stopId: string, delay: number) => ({ seq: 1, stopId, schedSecs: 0, delay, nUpdates: 1, skipped: false, lowConf: false })
  expect(tripStory([mk('A', 120), mk('B', 130), mk('C', 490), mk('D', 420)], (i) => i)).toBe('Left 2 min late, lost 6 min between B and C, arrived 7 min late (+7:00).')
})
