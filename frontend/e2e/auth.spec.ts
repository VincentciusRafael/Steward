import { expect, test } from '@playwright/test'

// Override for a deployment that does not use the demo workspace.
const EMAIL = process.env.E2E_EMAIL || 'admin@steward.local'
const PASSWORD = process.env.E2E_PASSWORD || 'steward-demo'

test('guests are redirected to the login page', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Sign in' })).toBeVisible()
})

test('an operator can sign in and open every page', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email address').fill(EMAIL)
  await page.getByLabel('Password', { exact: true }).fill(PASSWORD)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await expect(page).toHaveURL(/\/$/)

  for (const path of ['/agent', '/runs', '/inbox', '/reviews', '/calendar', '/audit', '/settings']) {
    await page.goto(path)
    await expect(page.locator('h1.page-title')).toBeVisible()
    await expect(page.locator('[role="alert"]')).toHaveCount(0)
  }
})
