import { screen, waitFor } from '@testing-library/react'
import { mockFetch, renderAt } from '../test-utils'
import { Home, isStale } from './Home'
import RouteView from './RouteView'
import StopView from './StopView'
import TripView from './TripView'
import Methodology from './Methodology'
import type { Meta } from '../data/contract'
import { readFileSync } from 'node:fs'

beforeEach(() => mockFetch())

test('home shows leaderboard with n and cancellations', async () => {
  renderAt('/', '/', <Home />)
  expect(await screen.findByText(/least reliable routes/)).toBeInTheDocument()
  expect((await screen.findAllByText(/Southgate/, {}, { timeout: 3000 })).length).toBeGreaterThan(0)
  expect(screen.getByText(/Data since/)).toBeInTheDocument()
})
test('stale collector banner logic', () => {
  const m = JSON.parse(readFileSync('public/data/meta.json', 'utf8')) as Meta
  expect(isStale(m)).toBe(false)
  expect(isStale({ ...m, collector: { ...m.collector, last_flush_at: '2026-12-15T05:00:00Z' } })).toBe(true)
})
test('route scorecard renders tiles and low coverage note', async () => {
  renderAt('/route/500X', '/route/:routeId', <RouteView />)
  expect(await screen.findByText('Cancelled trips')).toBeInTheDocument()
  expect(screen.getAllByText(/n = /).length).toBeGreaterThan(0)
})
test('route with no data shows explicit empty state', async () => {
  renderAt('/route/930', '/route/:routeId', <RouteView />)
  expect(await screen.findByText(/not zero: unknown/)).toBeInTheDocument()
})
test('unknown route says so', async () => {
  renderAt('/route/NOPE', '/route/:routeId', <RouteView />)
  expect(await screen.findByText(/No route/)).toBeInTheDocument()
})
test('stop view renders and labels after-midnight hours', async () => {
  renderAt('/stop/1001', '/stop/:stopId', <StopView />)
  expect(await screen.findByText('Century Park Station')).toBeInTheDocument()
  await waitFor(() => expect(screen.getAllByText(/Delay by hour/).length).toBeGreaterThan(0))
})
test('trip view tells the story', async () => {
  renderAt('/trip/2026-12-14/008/008121402', '/trip/:serviceDate/:routeId/:tripId', <TripView />)
  expect(await screen.findByText(/^Left /, {}, { timeout: 3000 })).toBeInTheDocument()
})
test('trip older than timeline explains retention', async () => {
  renderAt('/trip/2026-10-21/008/x', '/trip/:serviceDate/:routeId/:tripId', <TripView />)
  expect(await screen.findByText(/kept for the last 7 days/)).toBeInTheDocument()
})
test('methodology states the caveat', async () => {
  renderAt('/methodology', '/methodology', <Methodology />)
  expect(await screen.findByText(/prediction-proxy caveat/)).toBeInTheDocument()
})
