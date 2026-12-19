import { expect } from '@playwright/test'

export const ADMIN_USER = process.env.LP_ADMIN_USER || 'admin'
export const ADMIN_PASS = process.env.LP_ADMIN_PASS || 'changeme'

// The backend allows 10 logins per 5 minutes per user, and the desktop suite
// calls loginAsAdmin about 20 times. So the FIRST call logs in through the form
// (that path stays tested) and later calls reuse its session cookie. Before
// 2026-12-19 every call used the form, and a full run failed 15 tests on HTTP 429.
let sharedCookies = null

/**
 * Log in as admin and land on the Dashboard.
 * Returns once at least one profile card (or the "New Profile" control) is visible.
 */
export async function loginAsAdmin(page) {
  if (sharedCookies) {
    await page.context().addCookies(sharedCookies)
    await page.goto('/')
  } else {
    await page.goto('/')
    await page.getByLabel('Username').fill(ADMIN_USER)
    await page.getByLabel('Password').fill(ADMIN_PASS)
    await page.getByRole('button', { name: 'Login' }).click()
  }
  // Dashboard renders the "Profiles" section heading after auth.
  await expect(page.getByRole('heading', { name: 'Profiles' })).toBeVisible()
  if (!sharedCookies) {
    sharedCookies = (await page.context().cookies()).filter((c) => c.name === 'lp_auth')
  }
}

/**
 * Open the first profile card and wait for the profile view to render.
 */
export async function openFirstProfile(page) {
  const firstCard = page.locator('a[href^="/profile/"]').first()
  await expect(firstCard).toBeVisible()
  await firstCard.click()
  await expect(page.getByRole('heading', { name: 'Development Pillars' })).toBeVisible()
}
