import { useEffect, useRef, useState } from 'react'
import * as Plot from '@observablehq/plot'

/** Renders Plot options into a ref at the container's width; cleans up on change. Memoise `options` in the caller. */
export function PlotFigure({ options, label }: { options: Plot.PlotOptions; label: string }) {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  useEffect(() => {
    const el = ref.current!
    setWidth(el.clientWidth)
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(() => setWidth(el.clientWidth))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  useEffect(() => {
    if (!width) return
    const fig = Plot.plot({ ...options, width, style: { background: 'transparent', fontSize: '12px' } })
    ref.current!.replaceChildren(fig)
    return () => fig.remove()
  }, [options, width])
  return <div ref={ref} role="img" aria-label={label} className="w-full text-slate-800 dark:text-slate-200" />
}

/** Chart + "view as table" toggle (accessibility: every chart has a table). */
export function ChartCard({ title, caption, label, options, table }: { title: string; caption?: React.ReactNode; label: string; options: Plot.PlotOptions; table: { head: string[]; rows: (string | number)[][] } }) {
  const [asTable, setAsTable] = useState(false)
  return (
    <section className="space-y-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
      <div className="flex items-center justify-between gap-2">
        <h3 className="font-semibold">{title}</h3>
        <button onClick={() => setAsTable(!asTable)} aria-pressed={asTable} className="rounded border border-slate-300 px-2 py-0.5 text-xs dark:border-slate-700">
          {asTable ? 'View as chart' : 'View as table'}
        </button>
      </div>
      {caption && <p className="text-sm text-slate-600 dark:text-slate-400">{caption}</p>}
      {asTable ? (
        <div className="max-h-72 overflow-auto">
          <table className="w-full text-left text-sm tabular-nums">
            <thead className="sticky top-0 bg-white dark:bg-slate-950"><tr>{table.head.map((h) => <th key={h} className="pr-3 font-medium">{h}</th>)}</tr></thead>
            <tbody>{table.rows.map((r, i) => <tr key={i} className="border-t border-slate-200 dark:border-slate-800">{r.map((c, j) => <td key={j} className="pr-3 py-0.5">{c}</td>)}</tr>)}</tbody>
          </table>
        </div>
      ) : (
        <PlotFigure options={options} label={label} />
      )}
    </section>
  )
}
