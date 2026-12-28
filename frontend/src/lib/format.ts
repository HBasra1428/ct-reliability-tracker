const TZ = 'America/Edmonton'

/** +3:20 / −0:45 (true minus sign). null → "n/a", never 0. */
export function fmtDelay(secs: number | null | undefined): string {
  if (secs == null) return 'n/a'
  const r = Math.round(secs)
  const a = Math.abs(r)
  return `${r < 0 ? '−' : '+'}${Math.floor(a / 60)}:${String(a % 60).padStart(2, '0')}`
}
export const fmtPct = (v: number | null | undefined, digits = 1) => (v == null ? 'n/a' : `${v.toFixed(digits)}%`)
/** fraction 0–1 → "8.5%" */
/** Rates and coverage arrive as 0–100, same as pct. */
export const fmtRate = fmtPct
export const fmtInt = (n: number) => n.toLocaleString('en-CA')

/** Service-day hour (0–29) → "17:00", or "00:00 (after midnight)" for ≥ 24. */
export function fmtHour(h: number, long = true): string {
  return h >= 24 ? `${String(h - 24).padStart(2, '0')}:00${long ? ' (after midnight)' : '*'}` : `${String(h).padStart(2, '0')}:00`
}
/** Seconds from service-day anchor → "7:30 am"; ≥ 24 h gets "(+1 day)". */
export function fmtClock(secs: number | null | undefined): string {
  if (secs == null) return 'n/a'
  const h = Math.floor(secs / 3600), m = Math.floor((secs % 3600) / 60)
  const h12 = ((h % 24) % 12) || 12
  return `${h12}:${String(m).padStart(2, '0')} ${h % 24 < 12 ? 'am' : 'pm'}${h >= 24 ? ' (after midnight)' : ''}`
}
const dtf = (o: Intl.DateTimeFormatOptions) => new Intl.DateTimeFormat('en-CA', { timeZone: TZ, ...o })
/** ISO instant → Edmonton local date and time. */
export const fmtDateTime = (iso: string | null | undefined) => (iso ? dtf({ dateStyle: 'medium', timeStyle: 'short' }).format(new Date(iso)) : 'n/a')
/** "2026-12-08" (a service date, no zone) → "Dec 8, 2026" */
export const fmtDate = (d: string | null | undefined) => (d == null ? 'n/a' : new Intl.DateTimeFormat('en-CA', { timeZone: 'UTC', dateStyle: 'medium' }).format(new Date(d + 'T00:00:00Z')))
export const fmtMonth = (m: string) => new Intl.DateTimeFormat('en-CA', { timeZone: 'UTC', month: 'long', year: 'numeric' }).format(new Date(m + '-01T00:00:00Z'))
/** The number riders know: the feed's "008" is route 8. */
export const routeLabel = (r: { short_name: string | null; route_id: string }) => (r.short_name ?? r.route_id).replace(/^0+(?=\d)/, '')
/** The bus sign's text without its own route number: "8 University" → "University". */
export const destination = (headsign: string | null, label: string) => (headsign?.startsWith(label + ' ') ? headsign.slice(label.length + 1) : headsign)
/** "Abbottsfield - Downtown - University" → its places, one per line on a sign. */
export const places = (longName: string | null) => (longName ?? '').split(/\s+[-–]\s*|\s*[-–]\s+/).filter(Boolean)
/** "28:00" → "04:00 (next day)" (service-day hours past 24). */
export function fmtBandTime(t: string): string {
  const [h, m] = t.split(':').map(Number)
  return h >= 24 ? `${String(h - 24).padStart(2, '0')}:${String(m).padStart(2, '0')} (next day)` : t
}
