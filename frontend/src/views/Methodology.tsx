import { useQuery } from '@tanstack/react-query'
import { getMeta } from '../data/client'
import { fmtBandTime, fmtDelay } from '../lib/format'

export default function Methodology() {
  const meta = useQuery({ queryKey: ['meta'], queryFn: getMeta }).data
  const w = meta?.on_time_window
  return (
    <article className="max-w-prose space-y-4 [&_h2]:mt-6 [&_h2]:text-xl [&_h2]:font-semibold [&_li]:ml-5 [&_li]:list-disc">
      <h1 className="text-3xl font-bold">Methodology</h1>
      <p>These numbers come from archiving Edmonton Transit Service’s public GTFS-Realtime trip-update feed roughly once a minute and comparing it with the published schedule.</p>
      <h2>The prediction-proxy caveat</h2>
      <p>The feed carries <em>predictions</em>, not measured arrivals. For every trip and stop we keep the last prediction made before the bus reached that stop, and treat it as the actual arrival. It is a proxy: close to the truth when the bus is near the stop, less so when the last prediction was made much earlier. Predictions made more than 10 minutes before the arrival are flagged <b>low confidence</b> and excluded from the statistics; their counts are shown next to every number.</p>
      <h2>What “on time” means</h2>
      <p>An arrival counts as on time when it is between {w ? fmtDelay(w.min_secs) : '−1:00'} (early) and {w ? fmtDelay(w.max_secs) : '+5:00'} (late) of the schedule, in minutes:seconds. Earlier is <i>early</i>, later is <i>late</i>. Delays are shown as +3:20 (late) and −0:45 (early).</p>
      <h2>Time bands and service days</h2>
      <p>Arrivals are grouped by their scheduled time in Edmonton local time:</p>
      <ul>{(meta?.time_bands ?? []).map((b) => <li key={b.id}>{b.label}: {fmtBandTime(b.start)}–{fmtBandTime(b.end)}</li>)}</ul>
      <p>A service day can run past midnight, so a 00:25 trip belongs to the previous day’s schedule. After-midnight hours are labelled “(after midnight)”. Weekday and weekend are split because service differs; public holidays count as weekdays.</p>
      <h2>Cancellations and missing trips</h2>
      <p>A <b>cancelled</b> trip was scheduled and the feed explicitly marked it cancelled. A <b>missing</b> trip was scheduled but never appeared in the feed and was not cancelled: it may not have run, or the feed may have left it out. The missing rate counts only time bands when our collector was running at least 95% of the time, so our own downtime is not blamed on the agency. Routes that never appear in the realtime feed, including the LRT lines, are not measured at all. Both rates are shown separately and are not counted as late.</p>
      <h2>Coverage</h2>
      <p>The collector is a single program and sometimes goes down. Coverage is the share of the period with working feed fetches. Below 95% we say so on the page, and days with gaps are greyed on charts. A low-coverage day shows missing data, not good service.</p>
      <h2>Retention</h2>
      <p>Raw per-stop observations are kept for {meta?.retention_days ?? 10} days and only after that day has been rolled up. Daily rollups (counts and a delay histogram) are kept indefinitely, so longer-range percentiles are merged from histograms and are accurate to one minute.</p>
      <h2>Small numbers</h2>
      <p>Every figure shows its sample size (<i>n</i>). Hours or time slots with no observations show “no data” or “not enough data”, never 0. Routes with very few observations in a month aren’t ranked on the leaderboard.</p>
      <h2>Data and licence</h2>
      <p>Contains information licensed under the <a href="https://data.edmonton.ca/stories/s/City-of-Edmonton-Open-Data-Terms-of-Use/msh8-if28/" target="_blank" rel="noreferrer">Open Government Licence – City of Edmonton</a>. This is an independent project, not affiliated with the City of Edmonton or ETS.</p>
    </article>
  )
}
