// shortcut: hand-written from plan §5; generate from data/schema once W6 merges
// Units (W6 models.py): *_pct, cancel_rate, missing_rate and coverage are all 0–100, one decimal.
export interface Stats {
  n: number
  on_time_pct: number | null
  early_pct: number | null
  late_pct: number | null
  p50_delay_secs: number | null
  p90_delay_secs: number | null
  trips_scheduled: number
  trips_observed: number
  trips_cancelled: number
  cancel_rate: number | null
  missing_rate: number | null
  coverage: number | null
  n_low_conf: number
}
export interface Route { route_id: string; short_name: string | null; long_name: string | null; route_type: number | null; color: string | null }
export interface RouteSummary extends Route { last28: Stats | null }
export type DayType = 0 | 1 // 0 weekday, 1 weekend (plan §4b stop_hour_profile)
export interface Scorecard {
  from: string
  to: string
  overall: Stats
  by_day_type: (Stats & { day_type: DayType })[]
  by_band: (Stats & { day_type: DayType; time_band: number })[]
}
export type WindowKey = '7d' | '28d' | '90d'
export interface RouteFile { route: Route; windows: Record<WindowKey, Scorecard>; daily: (Stats & { service_date: string })[] }
export interface Ranked extends Stats { rank: number; route: string } // route key; look up in routes.json
export interface LeaderboardFile { month: string; min_obs: number; worst: Ranked[]; best: Ranked[]; excluded_low_volume: string[] }
export interface LeaderboardIndexEntry { month: string; routes_ranked: number }
export interface StopInfo { stop_id: string; stop_code: string | null; name: string; lat: number | null; lon: number | null }
export interface HourStats { hour: number; n: number; on_time_pct: number | null; p10: number | null; p25: number | null; p50: number | null; p75: number | null; p90: number | null }
export interface StopFile { stop: StopInfo; window_start: string; window_end: string; routes: string[]; weekday: { hours: HourStats[] }; weekend: { hours: HourStats[] } }
export interface Columnar { seq: number[]; stop_id: (string | null)[]; sched_secs: (number | null)[]; delay: (number | null)[]; n_updates: number[]; rel: number[]; low_conf: number[] }
export interface TripRecord { trip_id: string; headsign: string | null; direction_id: number | null; first_scheduled_secs: number | null; final_delay_secs: number | null; cancelled: boolean; stops: Columnar }
export interface TripsFile { route: string; service_date: string; anchor: string; trips: TripRecord[] }
export interface CoverageDay { service_date: string; coverage: number | null; gap_minutes: number | null; longest_gap_minutes: number | null }
export interface TimeBand { id: number; label: string; start: string; end: string }
export interface Meta {
  generated_at: string
  data_start: string | null
  data_end: string | null
  last_rollup_date: string | null
  on_time_window: { min_secs: number; max_secs: number }
  time_bands: TimeBand[]
  retention_days: number
  timeline_days: number
  timeline_dates: string[]
  schedule_version: { id: number; start_date: string; end_date: string } | null
  collector: { last_flush_at: string | null; last_feed_timestamp: string | null; flush_ok_24h_pct: number | null }
}
