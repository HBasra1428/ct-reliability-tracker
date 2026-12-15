import { lazy, Suspense } from 'react'
import { HashRouter, Link, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { NotFound } from './data/client'
import { Footer } from './components/Footer'
import { Home } from './views/Home'
import { Skeleton } from './components/ui'

const RouteView = lazy(() => import('./views/RouteView'))
const StopView = lazy(() => import('./views/StopView'))
const TripView = lazy(() => import('./views/TripView'))
const Methodology = lazy(() => import('./views/Methodology'))

export const makeClient = () => new QueryClient({ defaultOptions: { queries: { staleTime: 5 * 60_000, retry: (n, e) => !(e instanceof NotFound) && n < 1 } } })

export function App({ client = makeClient() }: { client?: QueryClient }) {
  return (
    <QueryClientProvider client={client}>
      <HashRouter>
        <div className="flex min-h-screen flex-col">
          <header className="border-b border-slate-200 dark:border-slate-800">
            <nav className="mx-auto flex max-w-5xl items-center justify-between gap-4 px-4 py-3" aria-label="Main">
              <Link to="/" className="font-bold text-slate-900 no-underline dark:text-slate-100">ETS Reliability Tracker</Link>
              <div className="flex gap-4 text-sm"><Link to="/">Leaderboard</Link><Link to="/methodology">Methodology</Link></div>
            </nav>
          </header>
          <main className="mx-auto w-full max-w-5xl flex-1 space-y-6 px-4 py-6">
            <Suspense fallback={<Skeleton h="h-64" />}>
              <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/route/:routeId" element={<RouteView />} />
                <Route path="/stop/:stopId" element={<StopView />} />
                <Route path="/trip/:serviceDate/:routeId/:tripId" element={<TripView />} />
                <Route path="/methodology" element={<Methodology />} />
                <Route path="*" element={<p>Page not found. <Link to="/">Back to the leaderboard</Link>.</p>} />
              </Routes>
            </Suspense>
          </main>
          <Footer />
        </div>
      </HashRouter>
    </QueryClientProvider>
  )
}
