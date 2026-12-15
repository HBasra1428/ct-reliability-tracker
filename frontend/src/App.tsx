import { Component, lazy, Suspense, type ReactNode } from 'react'
import { HashRouter, Link, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { NotFound } from './data/client'
import { Footer } from './components/Footer'
import { Home } from './views/Home'
import { Skeleton } from './components/ui'

const RouteView = lazy(() => import('./views/RouteView'))
const StopView = lazy(() => import('./views/StopView'))
const TripView = lazy(() => import('./views/TripView'))
const Methodology = lazy(() => import('./views/Methodology'))

/** A malformed data file must never blank the page. */
class Boundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error) { return { error } }
  render() {
    return this.state.error ? (
      <div role="alert" className="rounded-lg border border-red-300 bg-red-50 p-4 text-sm dark:border-red-900 dark:bg-red-950">
        <p className="font-medium">Something went wrong showing this page.</p>
        <p className="text-slate-600 dark:text-slate-400">{this.state.error.message}</p>
        <Link to="/" className="mt-2 inline-block">Back to the leaderboard</Link>
      </div>
    ) : this.props.children
  }
}
const Guarded = ({ children }: { children: ReactNode }) => <Boundary key={useLocation().pathname}>{children}</Boundary>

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
            <Guarded><Suspense fallback={<Skeleton h="h-64" />}>
              <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/route/:routeId" element={<RouteView />} />
                <Route path="/stop/:stopId" element={<StopView />} />
                <Route path="/trip/:serviceDate/:routeId/:tripId" element={<TripView />} />
                <Route path="/methodology" element={<Methodology />} />
                <Route path="*" element={<p>Page not found. <Link to="/">Back to the leaderboard</Link>.</p>} />
              </Routes>
            </Suspense></Guarded>
          </main>
          <Footer />
        </div>
      </HashRouter>
    </QueryClientProvider>
  )
}
