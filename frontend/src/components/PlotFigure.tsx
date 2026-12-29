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
    const fig = Plot.plot({ marginTop: 30, ...options, width, style: { background: 'transparent', fontSize: '14px' } })
    ref.current!.replaceChildren(fig)
    return () => fig.remove()
  }, [options, width])
  return <div ref={ref} role="img" aria-label={label} className="plot w-full" />
}

/** Chart + "view as table" toggle (accessibility: every chart has a table). */
export function ChartCard({ title, caption, label, options, table }: { title: string; caption?: React.ReactNode; label: string; options: Plot.PlotOptions; table: { head: string[]; rows: (string | number)[][] } }) {
  const [asTable, setAsTable] = useState(false)
  return (
    <section className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-3xl sm:text-4xl">{title}</h2>
        <button onClick={() => setAsTable(!asTable)} aria-pressed={asTable} className="h-11 font-bold underline decoration-2 underline-offset-4 hover:decoration-4">
          {asTable ? 'Show the chart' : 'Show as a table'}
        </button>
      </div>
      {caption && <p className="max-w-prose text-soft">{caption}</p>}
      {asTable ? (
        <div className="max-h-96 overflow-auto">
          <table className="w-full text-left tabular-nums">
            <thead className="sticky top-0 bg-ground"><tr>{table.head.map((h) => <th key={h} className="pr-4 pb-1 font-bold">{h}</th>)}</tr></thead>
            <tbody>{table.rows.map((r, i) => <tr key={i} className="border-t border-line">{r.map((c, j) => <td key={j} className="py-1.5 pr-4">{c}</td>)}</tr>)}</tbody>
          </table>
        </div>
      ) : (
        <PlotFigure options={options} label={label} />
      )}
    </section>
  )
}
