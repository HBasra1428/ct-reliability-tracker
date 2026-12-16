import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import './index.css'

// A tab opened before a deploy asks for chunk hashes that no longer exist: reload once to get the new index.
window.addEventListener('vite:preloadError', (e) => {
  if (sessionStorage.getItem('ctrt-reloaded')) return
  sessionStorage.setItem('ctrt-reloaded', '1')
  e.preventDefault()
  location.reload()
})
window.addEventListener('load', () => setTimeout(() => sessionStorage.removeItem('ctrt-reloaded'), 10_000))

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>)
