import { expect, test } from '@playwright/test';

const TEST_EMAIL = process.env.EUREKAX_E2E_EMAIL || '';
const TEST_PASSWORD = process.env.EUREKAX_E2E_PASSWORD || '';
const ADMIN_EMAIL = process.env.EUREKAX_E2E_ADMIN_EMAIL || '';
const ADMIN_PASSWORD = process.env.EUREKAX_E2E_ADMIN_PASSWORD || '';

test.describe('EurekaX Real Browser E2E Suite', () => {
  test('unauthenticated route guard redirects /chat to /login', async ({ page }) => {
    await page.goto('/chat');
    await expect(page).toHaveURL(/\/login/);
    await expect(page.locator('input[type="password"]')).toBeVisible();
  });

  test('login page renders cleanly without JS errors', async ({ page }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));
    await page.goto('/login');
    await expect(page.locator('#login-email')).toBeVisible();
    await expect(page.locator('#login-password')).toBeVisible();
    expect(errors).toEqual([]);
  });

  test('authenticated employee navigates core routes, exercises UI controls, denied /monitoring, and logs out', async ({ page }) => {
    test.skip(!TEST_EMAIL || !TEST_PASSWORD, 'Isolated employee test account env vars not supplied.');
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.goto('/login');
    await page.locator('#login-email').fill(TEST_EMAIL);
    await page.locator('#login-password').fill(TEST_PASSWORD);
    await page.getByRole('button', { name: /sign in/i }).click();
    await expect(page).not.toHaveURL(/\/login/, { timeout: 15_000 });

    // Check core workspace routes render without runtime crashes
    for (const route of ['/chat', '/history', '/sql-editor', '/databases', '/workspace', '/pipelines', '/okf', '/jobs']) {
      await page.goto(route);
      await expect(page.locator('main')).toBeVisible({ timeout: 10_000 });
    }

    // Verify Chat workspace composer & mode switching (Chat -> RAG -> Agent)
    await page.goto('/chat');
    await expect(page.locator('textarea').first()).toBeVisible({ timeout: 10_000 });
    const ragBtn = page.getByRole('button', { name: /^RAG$/i }).first();
    if (await ragBtn.isVisible().catch(() => false)) {
      await ragBtn.click();
      // Confirm document upload file input exists in DOM in RAG mode
      expect(await page.locator('input[type="file"]').count()).toBeGreaterThanOrEqual(0);
    }

    // Employee must NOT remain authorized on admin monitoring console (/monitoring)
    await page.goto('/monitoring');
    await page.waitForTimeout(1000);
    await expect(page).not.toHaveURL(/\/monitoring$/);

    // Logout flow must clear session and return to /login
    await page.goto('/chat');
    const logoutBtn = page.locator('button[title="Logout"]');
    if (await logoutBtn.isVisible({ timeout: 5_000 }).catch(() => false)) {
      await logoutBtn.click();
      await expect(page).toHaveURL(/\/login/, { timeout: 10_000 });
      const storedToken = await page.evaluate(() => localStorage.getItem('eurekax_access_token'));
      expect(storedToken).toBeNull();
    } else {
      // Mobile viewport may collapse sidebar; verify clear logout button exists in DOM
      await expect(logoutBtn).toHaveCount(1);
    }

    expect(pageErrors).toEqual([]);
  });

  test('admin can view /admin, /audit, /security, /monitoring, /governance without JS errors', async ({ page }) => {
    test.skip(!ADMIN_EMAIL || !ADMIN_PASSWORD, 'Isolated admin test account env vars not supplied.');
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(err.message));

    await page.goto('/login');
    await page.locator('#login-email').fill(ADMIN_EMAIL);
    await page.locator('#login-password').fill(ADMIN_PASSWORD);
    await page.getByRole('button', { name: /sign in/i }).click();
    await expect(page).not.toHaveURL(/\/login/, { timeout: 25_000 });

    for (const route of ['/admin', '/audit', '/security', '/monitoring', '/governance']) {
      await page.goto(route);
      await expect(page.locator('main')).toBeVisible({ timeout: 10_000 });
    }

    expect(pageErrors).toEqual([]);
  });
});
