import { readFileSync, existsSync } from 'node:fs'
import { render } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { makeClient } from './App'

/** fetch mock serving the fixture files in public/data (404 when absent). */
/** `over` maps a data path (e.g. "meta.json") to a replacement body/status. */
export function mockFetch(over: Record<string, { status?: number; body?: unknown }> = {}) {
  vi.stubGlobal('fetch', async (url: string) => {
    const path = String(url).split('data/')[1]
    const o = over[path]
    if (o) return new Response(JSON.stringify(o.body ?? {}), { status: o.status ?? 200, headers: { 'content-type': 'application/json' } })
    const f = `public/data/${path}`
    return existsSync(f)
      ? new Response(readFileSync(f, 'utf8'), { status: 200, headers: { 'content-type': 'application/json' } })
      : new Response('not found', { status: 404 })
  })
}
export function renderAt(path: string, pattern: string, el: ReactNode) {
  return render(
    <QueryClientProvider client={makeClient()}>
      <MemoryRouter initialEntries={[path]}><Routes><Route path={pattern} element={el} /></Routes></MemoryRouter>
    </QueryClientProvider>,
  )
}
