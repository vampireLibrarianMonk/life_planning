import { test, expect } from '@playwright/test'
import { loginAsAdmin, openFirstProfile } from './helpers.js'

/**
 * Child Development screen-capture walkthrough.
 *
 * Walks the CD section end-to-end and captures a screenshot at every step
 * into test-results/cd-walkthrough/ — dashboard, age-group cards, the 24mo
 * detail view (legend, tri-state marks, domains, CDC items), and the
 * 36/48/60mo views with the instruction-following + danger-awareness items.
 *
 * Seeds the 36/48/60mo age groups via the API (idempotent) so their items
 * render; marks are never changed.
 */

const SHOT_DIR = 'test-results/cd-walkthrough'

async function shot(page, name) {
  await page.screenshot({ path: `${SHOT_DIR}/${name}.png`, fullPage: true })
}

test.describe('Child Development walkthrough (screen capture)', () => {
  test('captures the CD section end-to-end', async ({ page }) => {
    await loginAsAdmin(page)
    await openFirstProfile(page)
    await shot(page, '01-profile-dashboard')

    // Open the Child Development section (dashboard card: Early Growth Markers).
    await page.getByRole('button', { name: /Early Growth Markers/ }).click()
    await expect(page.getByRole('heading', { name: 'Child Development' })).toBeVisible()
    await shot(page, '02-cd-age-group-cards')

    // The 30mo group must appear in the catalog (CDC crosswalk addition).
    await expect(page.getByText('~30 Months (2.5 years)')).toBeVisible()

    // Open the 24mo age group, activating it if this profile hasn't yet. (It used
    // to assume the group was already active, true only on a hand-used dev
    // database; on a fresh test server it failed.)
    await page.getByRole('button', { name: /~24 Months/ }).click()
    await expect(page.getByRole('heading', { name: /~24 Months/ })).toBeVisible()
    const addGroup = page.getByRole('button', { name: 'Add this age group' })
    if (await addGroup.isVisible().catch(() => false)) {
      await addGroup.click()
    }
    await shot(page, '03-cd-24mo-detail-top')

    // Legend renders as bullets with the three marks.
    await expect(page.getByText('How to mark:')).toBeVisible()
    for (const mark of ['not yet', 'emerging', 'doing']) {
      await expect(page.locator('.cd-legend-list li', { hasText: mark }).first()).toBeVisible()
    }

    // The owner-requested CDC 24mo item is present.
    await expect(
      page.getByText('Notices when others are hurt or upset', { exact: false }),
    ).toBeVisible()

    // Scroll to the bottom of the checklist and capture the full sheet.
    await page.locator('.cd-notes').scrollIntoViewIfNeeded()
    await shot(page, '04-cd-24mo-detail-full')

    // Back to the age-group cards.
    await page.getByRole('button', { name: /All age groups/ }).click()
    await expect(page.getByRole('heading', { name: 'Child Development' })).toBeVisible()
    await shot(page, '05-cd-back-to-cards')

    // --- Instruction-following + danger-awareness capture (36/48/60mo) ---
    // Seed the older groups via the API (idempotent) so their items render,
    // then capture each and assert the research-backed additions.
    const profileId = page.url().match(/\/profile\/(\d+)/)?.[1]
    for (const band of ['36mo', '48mo', '60mo']) {
      await page.request.post(
        `/api/profiles/${profileId}/child-development/${band}/seed`,
      )
    }

    await page.getByRole('button', { name: /~36 Months/ }).click()
    await expect(page.getByRole('heading', { name: /~36 Months/ })).toBeVisible()
    await expect(
      page.getByText('Follows instructions with two or three steps', { exact: false }),
    ).toBeVisible()
    await expect(
      page.getByText('Names the family danger rules', { exact: false }),
    ).toBeVisible()
    await shot(page, '06-cd-36mo-commands-danger')

    await page.getByRole('button', { name: /All age groups/ }).click()
    await page.getByRole('button', { name: /~48 Months/ }).click()
    await expect(page.getByRole('heading', { name: /~48 Months/ })).toBeVisible()
    await expect(
      page.getByText('Carries out a multi-step instruction after a delay', { exact: false }),
    ).toBeVisible()
    await expect(
      page.getByText('Explains why each family danger rule exists', { exact: false }),
    ).toBeVisible()
    await expect(
      page.getByText('Walks down stairs alternating feet', { exact: false }),
    ).toBeVisible()
    await shot(page, '07-cd-48mo-commands-danger-stairs')

    await page.getByRole('button', { name: /All age groups/ }).click()
    await page.getByRole('button', { name: /~60 Months/ }).click()
    await expect(page.getByRole('heading', { name: /~60 Months/ })).toBeVisible()
    await expect(
      page.getByText('Follows complex multi-step instructions', { exact: false }),
    ).toBeVisible()
    await expect(
      page.getByText('Applies the family danger rules', { exact: false }),
    ).toBeVisible()
    await expect(
      page.getByText('Does jumping jacks or scissor jumps', { exact: false }),
    ).toBeVisible()
    await shot(page, '08-cd-60mo-commands-danger-jumping')
  })
})
