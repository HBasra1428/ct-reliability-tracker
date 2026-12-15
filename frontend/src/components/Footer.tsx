import { Link } from 'react-router-dom'

export function Footer() {
  return (
    <footer className="border-t border-slate-200 py-6 text-sm text-slate-600 dark:border-slate-800 dark:text-slate-400">
      <div className="mx-auto max-w-5xl space-y-1 px-4">
        <p>
          Contains information made available by the City of Edmonton under its{' '}
          <a href="https://data.edmonton.ca/stories/s/City-of-Edmonton-Open-Data-Terms-of-Use/msh8-if28/" target="_blank" rel="noreferrer">Open Data Terms of Use</a>.
        </p>
        <p>
          <Link to="/methodology">Methodology</Link> · <a href="https://github.com/HBasra1428/ct-reliability-tracker" target="_blank" rel="noreferrer">GitHub</a>
        </p>
      </div>
    </footer>
  )
}
