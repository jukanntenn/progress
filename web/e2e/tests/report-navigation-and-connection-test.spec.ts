import { test, expect } from '../lib/fixtures'
import type { APIRequestContext } from '@playwright/test'
import {
  deleteReports,
  getConfig,
  loginAsAdmin,
  putConfigSection,
  seedReport,
} from '../lib/helpers'

// Report-detail previous/next navigation (cards + P/N keys) and the config
// console's per-section "Test connection" button (POST /config/{section}/test).
//
// Reports are seeded oldest→newest so ids and created_at agree with the list
// order (newest first): for the middle report, "previous" is the newer one and
// "next" the older one. The changelog section is pointed at the container's own
// /healthz (reachable) and a refused port so the dialog shows one success and
// one failure; the section is restored in afterAll.

let authToken: string

test.beforeAll(async ({ request }) => {
  authToken = await loginAsAdmin(request as unknown as APIRequestContext)
})

function authInit(token: string) {
  localStorage.setItem('progress.locale', 'en')
  localStorage.setItem('progress.token', token)
}

test.describe('report detail: previous / next navigation', () => {
  let oldest: number
  let middle: number
  let newest: number

  test.beforeAll(() => {
    oldest = seedReport({ title: 'Nav E2E oldest' }).id
    middle = seedReport({ title: 'Nav E2E middle' }).id
    newest = seedReport({ title: 'Nav E2E newest' }).id
  })

  test.afterAll(() => {
    deleteReports([oldest, middle, newest])
  })

  test('cards walk the list order and P / N keys switch reports', async ({ page }) => {
    await page.addInitScript(authInit, authToken)
    await page.goto(`/reports/${middle}`)
    await page.waitForLoadState('networkidle')

    const nav = page.getByRole('navigation', { name: 'Report navigation' })
    await expect(nav).toBeVisible()
    await expect(
      nav.getByRole('link', { name: /Previous report: Nav E2E newest/ }),
    ).toHaveAttribute('href', `/reports/${newest}`)
    await expect(nav.getByRole('link', { name: /Next report: Nav E2E oldest/ })).toHaveAttribute(
      'href',
      `/reports/${oldest}`,
    )

    // Compact shortcuts sit in the top toolbar as well.
    await expect(page.getByRole('link', { name: 'Previous report (P)' })).toHaveAttribute(
      'href',
      `/reports/${newest}`,
    )
    await expect(page.getByRole('link', { name: 'Next report (N)' })).toHaveAttribute(
      'href',
      `/reports/${oldest}`,
    )

    // Clicking the "next" card lands on the older report, which is the end of
    // the list: it offers "previous" only.
    await nav.getByRole('link', { name: /Next report: Nav E2E oldest/ }).click()
    await expect(page).toHaveURL(new RegExp(`/reports/${oldest}$`))
    await expect(page.getByRole('heading', { name: 'Nav E2E oldest' })).toBeVisible()
    await expect(page.getByText('No older report')).toBeVisible()
    await expect(page.getByRole('link', { name: 'Next report (N)' })).toHaveCount(0)

    // P goes back up to the middle report, N comes back down. Each press waits
    // for the destination page to render its navigation first, so the key
    // reaches the new page's listener rather than the previous page's.
    const pressWhenRendered = async (key: string, destination: number) => {
      await expect(
        page.locator(`nav[aria-label="Report navigation"] a[href="/reports/${destination}"]`),
      ).toBeVisible()
      await page.keyboard.press(key)
      await expect(page).toHaveURL(new RegExp(`/reports/${destination}$`))
      await expect(page.locator('nav[aria-label="Report navigation"]')).toBeVisible()
    }
    await pressWhenRendered('p', middle)
    await pressWhenRendered('n', oldest)
    // N at the end of the list stays put.
    await page.keyboard.press('n')
    await expect(page).toHaveURL(new RegExp(`/reports/${oldest}$`))
  })
})

test.describe('config console: Test connection', () => {
  let originalChangelog: Record<string, unknown>

  test.beforeAll(async ({ request }) => {
    const config = await getConfig(request as unknown as APIRequestContext, authToken)
    originalChangelog = (config.plugins as Record<string, Record<string, unknown>>).changelog ?? {}
    await putConfigSection(
      request as unknown as APIRequestContext,
      'changelog',
      {
        trackers: [
          { name: 'Self', url: 'http://localhost:5000/healthz' },
          { name: 'Refused', url: 'http://127.0.0.1:9/timeout' },
        ],
      },
      authToken,
    )
  })

  test.afterAll(async ({ request }) => {
    await putConfigSection(
      request as unknown as APIRequestContext,
      'changelog',
      originalChangelog,
      authToken,
    )
  })

  test('lists one result per configured tracker', async ({ page }) => {
    await page.addInitScript(authInit, authToken)
    await page.goto('/settings/config/changelog')
    await page.waitForLoadState('networkidle')

    await page.getByRole('button', { name: /Test connection/i }).click()

    const dialog = page.getByRole('dialog', { name: 'Connection test' })
    await expect(dialog).toBeVisible()
    await expect(dialog.getByRole('status')).toHaveText('1 of 2 connections failed')
    const results = dialog.getByRole('list', { name: 'Connection results' })
    await expect(results.getByRole('listitem')).toHaveCount(2)
    await expect(results.getByRole('listitem').filter({ hasText: 'Self' })).toContainText(
      'HTTP 200',
    )
    await expect(results.getByRole('listitem').filter({ hasText: 'Refused' })).toContainText(
      /Cannot connect|network error/,
    )

    await dialog.getByRole('button', { name: 'Close' }).last().click()
    await expect(dialog).toBeHidden()
    // Probing never saves: the form stays clean.
    await expect(page.getByText('No changes').first()).toBeVisible()
  })

  test('the button is hidden for a section without a probe', async ({ page }) => {
    await page.addInitScript(authInit, authToken)
    await page.goto('/settings/config/proposal')
    await page.waitForLoadState('networkidle')
    await expect(page.getByRole('button', { name: /Test connection/i })).toHaveCount(0)
  })
})
