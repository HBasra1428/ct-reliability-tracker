import { useEffect, useState } from 'react'

// Validated with the dataviz validator (CVD ΔE ≥ 26): blue = service quality, orange = cancellations.
const LIGHT = { blue: '#257de0', orange: '#f47230', band: '#257de0', muted: '#94a3b8' }
const DARK = { blue: '#338ced', orange: '#e76624', band: '#338ced', muted: '#64748b' }
export type Palette = typeof LIGHT

export function usePalette(): Palette {
  const q = '(prefers-color-scheme: dark)'
  const [dark, setDark] = useState(() => window.matchMedia?.(q).matches ?? false)
  useEffect(() => {
    const m = window.matchMedia?.(q)
    if (!m) return
    const f = () => setDark(m.matches)
    m.addEventListener('change', f)
    return () => m.removeEventListener('change', f)
  }, [])
  return dark ? DARK : LIGHT
}

/** On-time % → cell colour: one blue hue, light → dark. Returns bg and a readable text colour. */
export function heat(pct: number): { bg: string; fg: string } {
  const t = Math.min(1, Math.max(0, (pct - 40) / 60))
  const mix = (a: number, b: number) => Math.round(a + (b - a) * t)
  return { bg: `rgb(${mix(219, 23)} ${mix(234, 78)} ${mix(254, 168)})`, fg: t > 0.45 ? '#ffffff' : '#0f172a' }
}
