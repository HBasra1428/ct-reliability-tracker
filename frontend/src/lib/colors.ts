import { useEffect, useState } from 'react'

// Chart copies of the tokens in index.css (Plot needs real values). Green = service, ink = cancellations.
const LIGHT = { ontime: '#00694b', cancel: '#16191b', muted: '#9aa1a4' }
const DARK = { ontime: '#1fa677', cancel: '#f3f4f1', muted: '#6d7578' }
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

const lum = (hex: string) => [0, 2, 4].reduce((a, i) => {
  const c = parseInt(hex.slice(i, i + 2), 16) / 255
  return a + (c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4) * [0.2126, 0.7152, 0.0722][i / 2]
}, 0)
/** A route's own colour with whichever of black or white reads better on it (WCAG contrast). */
export function plate(color: string | null): { background: string; color: string } {
  const c = color ?? '3A4144'
  const l = lum(c)
  return { background: `#${c}`, color: 1.05 / (l + 0.05) >= (l + 0.05) / (lum('16191B') + 0.05) ? '#ffffff' : '#16191b' }
}
