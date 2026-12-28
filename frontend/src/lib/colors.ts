import { useSyncExternalStore } from 'react'

// Chart copies of the tokens in index.css (Plot needs real values). Green = service, ink = cancellations.
const LIGHT = { ontime: '#00694b', cancel: '#16191b', muted: '#9aa1a4' }
const DARK = { ontime: '#1fa677', cancel: '#f3f4f1', muted: '#6d7578' }
export type Palette = typeof LIGHT

// The theme lives on <html data-theme>, set by index.html before first paint: the saved choice, else the device's.
const root = document.documentElement
const isDark = () => root.dataset.theme === 'dark'
const subscribe = (f: () => void) => {
  const o = new MutationObserver(f)
  o.observe(root, { attributeFilter: ['data-theme'] })
  return () => o.disconnect()
}
export const useDark = () => useSyncExternalStore(subscribe, isDark)
export function toggleTheme() {
  root.dataset.theme = isDark() ? 'light' : 'dark'
  try { localStorage.setItem('theme', root.dataset.theme) } catch { /* storage blocked: the choice lasts for this visit */ }
}

export const usePalette = (): Palette => (useDark() ? DARK : LIGHT)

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
