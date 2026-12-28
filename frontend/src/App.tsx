import { Component, lazy, Suspense, useEffect, type ReactNode } from 'react'
import { HashRouter, Link, Route, Routes, useLocation } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { NotFound } from './data/client'
import { Footer } from './components/Footer'
import { Search } from './components/Search'
import { Home } from './views/Home'
import { Skeleton } from './components/ui'
import { toggleTheme, useDark } from './lib/colors'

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

function ThemeButton() {
  const dark = useDark()
  const label = dark ? 'Light mode' : 'Dark mode'
  return (
    <button onClick={toggleTheme} aria-label={label} className="flex h-11 min-w-11 items-center justify-center gap-2 border-2 border-current px-2.5 hover:underline active:translate-y-px sm:px-3">
      <svg viewBox="0 0 24 24" aria-hidden="true" className="size-5" fill="currentColor" stroke="currentColor" strokeWidth="2.5">
        {dark ? <><circle cx="12" cy="12" r="4.5" /><path d="M12 1v3M12 20v3M1 12h3M20 12h3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1" /></> : <path stroke="none" d="M20.5 15A9.5 9.5 0 0 1 9 3.5 9.5 9.5 0 1 0 20.5 15Z" />}
      </svg>
      <span className="hidden sm:inline">{label}</span>
    </button>
  )
}

/** Yellow and joined to the search panel on the home page; a plain bar with its own search everywhere else. */
function Header() {
  const { pathname } = useLocation()
  const home = pathname === '/'
  useEffect(() => { document.documentElement.scrollTop = 0 }, [pathname])
  return (
    <header className={home ? 'bg-sign text-sign-ink' : ''}>
      <nav className="wrap flex flex-wrap items-center gap-x-3 gap-y-3 py-4 sm:gap-x-8 font-bold" aria-label="Main">
        <Link to="/" className="text-[clamp(.9rem,4.6vw,1.125rem)] font-black no-underline sm:text-xl">ETS Reliability Tracker</Link>
        <Link to="/methodology" className="ml-auto py-2"><span className="sm:hidden">About</span><span className="hidden sm:inline">How it’s measured</span></Link>
        <ThemeButton />
        {!home && <div className="w-full sm:w-64"><Search /></div>}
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
