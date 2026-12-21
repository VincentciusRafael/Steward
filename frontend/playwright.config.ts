import { defineConfig, devices } from '@playwright/test'

// E2E runs against a real Steward stack. By default Playwright starts the backend
// (which serves the built SPA from frontend/dist) on :8000 with the demo workspace.
// Point E2E_BASE_URL at an already-running deployment to skip the web server.
const baseURL = process.env.E2E_BASE_URL || 'http://127.0.0.1:8000'
// Optional: use an installed browser channel (chrome / msedge) instead of downloading one.
const channel = process.env.E2E_CHANNEL || undefined

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.CI ? [['github'], ['html', { open: 'never' }]] : [['list']],
  use: {
    baseURL,
    trace: 'on-first-retry',
  },
  projects: [{
    name: 'chromium',
    use: { ...devices['Desktop Chrome'], ...(channel ? { channel } : {}) },
  }],
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : {
        command: 'python -m uvicorn main:app --app-dir ../backend --port 8000',
        url: `${baseURL}/api/health`,
        reuseExistingServer: !process.env.CI,
        timeout: 120_000,
      },
})
