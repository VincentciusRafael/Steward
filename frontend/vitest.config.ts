import react from '@vitejs/plugin-react'
import { defineConfig } from 'vitest/config'

// Component/unit tests run in jsdom. Playwright E2E lives in e2e/ (see playwright.config.ts).
export default defineConfig({
  plugins: [react()],
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
    css: false,
    restoreMocks: true,
  },
})
