import { test, expect } from '@playwright/test'
import { loginAsAdmin, openFirstProfile } from './helpers.js'

/**
 * Drill D (failover UX): what a user sees when they save while the site is
 * read-only (a standby, or a fenced writer during a switch). The server answers
 * 503 with a JSON `detail` and, for fenced writers, `Retry-After`.
 * Run against a read-only server (a local standby; see deploy/failover/TESTING.md S20):
 *   LP_READONLY_DRILL=1 LP_BASE_URL=http://127.0.0.1:18901 npx playwright test tests/drill_d_readonly.spec.js --project=desktop
 * Not part of the normal run: it needs a read-only server.
 */
test('saving a note while the site is read-only', async ({ page }) => {
  const seen = []
  page.on('response', (r) => { if (r.url().includes('/api/') && r.request().method() !== 'GET') seen.push(`${r.request().method()} ${new URL(r.url()).pathname} ${r.status()}`) })
  const dialogs = []
  page.on('dialog', async (d) => { dialogs.push(d.message()); await d.dismiss() })
  await loginAsAdmin(page)
  await openFirstProfile(page)
    // Open the first pillar card ("Development Pillars" grid) and add a milestone.
  await page.getByRole('button', { name: /Spiritual/ }).first().click()
  await page.getByRole('button', { name: '+ Milestone' }).first().click()
  const title = page.locator('form', { hasText: 'New Milestone' }).locator('input[type="text"]').first()
  await title.fill('Saved during failover')
  await page.locator('form', { hasText: 'New Milestone' }).locator('button[type="submit"]').click()
  await page.waitForTimeout(2500)
  const bodyText = await page.locator('body').innerText()
  console.log('WRITE RESPONSES:', JSON.stringify(seen))
  console.log('DIALOGS:', JSON.stringify(dialogs))
  console.log('READ-ONLY MESSAGE SHOWN:', /read-only|switching|retry|try again|not accepting/i.test(bodyText))
  console.log('TEXT STILL IN FORM:', await title.isVisible().catch(() => false) ? await title.inputValue() : '(form closed)')
  // The user must be told, and must not lose what they typed.
  await expect(page.getByRole('status')).toContainText(/switching servers/i)
  await expect(page.getByRole('status')).toContainText(/NOT saved/)
  await expect(title).toHaveValue('Saved during failover')
})
