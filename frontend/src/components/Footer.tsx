import { Link } from 'react-router-dom'

export function Footer() {
  return (
    <footer className="mt-24 bg-sign-ink py-10 text-white">
      <div className="wrap flex flex-wrap justify-between gap-x-12 gap-y-4">
        <div className="max-w-prose space-y-1">
          <p>
            Contains information licensed under the{' '}
            <a href="https://data.edmonton.ca/stories/s/City-of-Edmonton-Open-Data-Terms-of-Use/msh8-if28/" target="_blank" rel="noreferrer">Open Government Licence – City of Edmonton</a>.
          </p>
          <p>An independent project, not affiliated with the City of Edmonton or ETS.</p>
        </div>
        <p className="flex gap-6 font-bold">
          <Link to="/methodology">How it’s measured</Link>
          <a href="https://github.com/HBasra1428/ct-reliability-tracker" target="_blank" rel="noreferrer">Source code</a>
        </p>
      </div>
    </footer>
  )
}
