// Thin alias layer over the types generated from backend/schema (npm run gen:types).
// Units (W6 models.py): *_pct, cancel_rate, missing_rate and coverage are all 0–100, one decimal.
import type * as G from './generated'

export type { Stats, Scorecard, Columnar, CoverageDay, TimeBand, Meta, StopFile, TripsFile } from './generated'
export type Route = G.Route1
export type RouteSummary = G.RouteListItem
export type WindowKey = '7d' | '28d' | '90d'
export type RouteFile = Omit<G.RouteFile, 'windows'> & { windows: Record<WindowKey, G.Scorecard> }
export type Ranked = G.LeaderRow // `route` is the route key; look it up in routes.json
export type LeaderboardFile = G.Leaderboard
export type LeaderboardIndexEntry = G.LeaderboardIndexItem
export type StopInfo = G.StopRef
export type HourStats = G.Hour
export type TripRecord = G.Trip
