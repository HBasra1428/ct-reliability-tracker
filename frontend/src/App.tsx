import { Component, lazy, Suspense, useEffect, type ReactNode } from 'react'
import { HashRouter, Link, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { NotFound } from './data/client'
import { Footer } from './components/Footer'
import { Search } from './components/Search'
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
      <div role="alert" className="wrap py-16">
        <p className="text-3xl font-black">Something went wrong showing this page.</p>
        <p className="text-soft">{this.state.error.message}</p>
        <Link to="/" className="mt-2 inline-block">Back to the search page</Link>
      </div>
    ) : this.props.children
  }
}
const Guarded = ({ children }: { children: ReactNode }) => <Boundary key={useLocation().pathname}>{children}</Boundary>

/** Yellow and joined to the search panel on the home page; a plain bar with its own search everywhere else. */
function Header() {
  const { pathname } = useLocation()
  const home = pathname === '/'
  useEffect(() => { document.documentElement.scrollTop = 0 }, [pathname])
  return (
    <header className={home ? 'bg-sign text-sign-ink' : ''}>
      <nav className="wrap flex flex-wrap items-center gap-x-4 gap-y-3 py-4 sm:gap-x-8 font-bold" aria-label="Main">
        <Link to="/" className="text-lg font-black no-underline sm:text-xl">ETS Reliability Tracker</Link>
        <Link to="/methodology" className="ml-auto py-2 text-sm sm:text-base">How it’s measured</Link>
        {!home && <div className="w-full sm:order-1 sm:ml-0 sm:w-64"><Search /></div>}
      </nav>
    </header>
  )
}

export const makeClient = () => new QueryClient({ defaultOptions: { queries: { staleTime: 5 * 60_000, retry: (n, e) => !(e instanceof NotFound) && n < 1 } } })

export function App({ client = makeClient() }: { client?: QueryClient }) {
  return (
    <QueryClientProvider client={client}>
      <HashRouter>
        <div className="flex min-h-screen flex-col">
          <Header />
          <main className="flex-1">
            <Guarded><Suspense fallback={<Skeleton h="h-96" />}>
              <Routes>
                <Route path="/" element={<Home />} />
                <Route path="/route/:routeId" element={<RouteView />} />
                <Route path="/stop/:stopId" element={<StopView />} />
                <Route path="/trip/:serviceDate/:routeId/:tripId" element={<TripView />} />
                <Route path="/methodology" element={<Methodology />} />
                <Route path="*" element={<p className="wrap py-16">Page not found. <Link to="/">Back to the search page</Link>.</p>} />
              </Routes>
            </Suspense></Guarded>
          </main>
          <Footer />
        </div>
      </HashRouter>
    </QueryClientProvider>
  )
}
