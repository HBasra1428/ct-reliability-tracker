import { rmSync } from 'node:fs'
import type { Plugin } from 'vite'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Fixtures in public/data must not ship: W6's export owns dist/data. KEEP_FIXTURES=1 keeps them for `vite preview` checks.
const dropFixtures = (): Plugin => ({
  name: 'drop-fixtures',
  apply: 'build',
  closeBundle() {
    if (!process.env.KEEP_FIXTURES) rmSync('dist/data', { recursive: true, force: true })
  },
})

export default defineConfig({
  base: './',
  plugins: [react(), tailwindcss(), dropFixtures()],
  test: { environment: 'jsdom', setupFiles: ['./src/test-setup.ts'], globals: true },
})
