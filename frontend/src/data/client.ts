import type { CoverageDay, LeaderboardFile, LeaderboardIndexEntry, Meta, RouteFile, RouteSummary, StopFile, StopInfo, TripsFile } from './contract'
import { safeId } from '../lib/safeId.local'

export class NotFound extends Error {}

// Relative URL so the site works under /ct-reliability-tracker/ and on any path.
export async function getJSON<T>(path: string): Promise<T> {
  const res = await fetch(`${import.meta.env.BASE_URL}data/${path}`)
  if (res.status === 404 || res.headers.get('content-type')?.includes('text/html')) throw new NotFound(path) // dev/preview servers answer 404s with index.html
  if (!res.ok) throw new Error(`${path}: HTTP ${res.status}`)
  return res.json() as Promise<T>
}

export const getMeta = () => getJSON<Meta>('meta.json')
export const getRoutes = () => getJSON<RouteSummary[]>('routes.json')
export const getRoute = (id: string) => getJSON<RouteFile>(`routes/${safeId(id)}.json`)
export const getLeaderboardIndex = () => getJSON<LeaderboardIndexEntry[]>('leaderboard/index.json')
export const getLeaderboard = (month: string) => getJSON<LeaderboardFile>(`leaderboard/${month}.json`)
export const getStopIndex = () => getJSON<StopInfo[]>('stops/index.json')
export const getStop = (id: string) => getJSON<StopFile>(`stops/${safeId(id)}.json`)
export const getTrips = (date: string, routeId: string) => getJSON<TripsFile>(`trips/${date}/${safeId(routeId)}.json`)
export const getCoverage = () => getJSON<CoverageDay[]>('coverage.json')
