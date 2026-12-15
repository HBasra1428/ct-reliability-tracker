import type { StopPoint } from './columnar'
import { fmtDelay } from './format'

const mins = (s: number) => {
  const a = Math.abs(Math.round(s)), m = Math.floor(a / 60), r = a % 60
  return r === 0 ? `${m} min` : m === 0 ? `${r} s` : `${m} min ${r} s`
}
const late = (s: number) => (Math.abs(s) < 30 ? 'on time' : s > 0 ? `${mins(s)} late` : `${mins(s)} early`)

/** One-sentence story of a trip: left X, biggest swing between stops, arrived Y. */
export function tripStory(points: StopPoint[], name: (stopId: string | null) => string): string {
  const seen = points.filter((p) => p.delay != null)
  if (seen.length < 2) return 'Not enough observed stops to tell this trip’s story.'
  const first = seen[0], last = seen[seen.length - 1]
  let best = { d: 0, a: first, b: first }
  for (let i = 1; i < seen.length; i++) {
    const d = seen[i].delay! - seen[i - 1].delay!
    if (Math.abs(d) > Math.abs(best.d)) best = { d, a: seen[i - 1], b: seen[i] }
  }
  const mid = Math.abs(best.d) >= 60
    ? `, ${best.d > 0 ? 'lost' : 'made up'} ${mins(best.d)} between ${name(best.a.stopId)} and ${name(best.b.stopId)}`
    : ', held steady along the way'
  return `Left ${late(first.delay!)}${mid}, arrived ${late(last.delay!)} (${fmtDelay(last.delay)}).`
}
