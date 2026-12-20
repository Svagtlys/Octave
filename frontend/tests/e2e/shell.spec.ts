import { test, expect } from '@playwright/test';

test('appendix links switch to the machine views', async ({ page }) => {
  await page.goto('/apx');
  await page.getByRole('button', { name: /Tools \(MCP\)/ }).click();
  await expect(page).toHaveURL(/\/mcp$/);
  await expect(page.getByRole('heading', { level: 1, name: 'MCP Servers' })).toBeVisible();

  await page.getByRole('link', { name: /← contents/ }).click();
  await expect(page).toHaveURL(/\/$/);
});

test('deep link to /settings renders the inference panel', async ({ page }) => {
  await page.goto('/settings');
  await expect(page.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible();
});

test('unknown route renders Not Found inside the shell', async ({ page }) => {
  await page.goto('/does-not-exist');
  await expect(page.getByRole('heading', { level: 2, name: 'Not Found' })).toBeVisible();
});

test('health pill renders in one of its three states', async ({ page }) => {
  await page.goto('/');
  const pill = page.getByTestId('health-pill');
  await expect(pill).toBeVisible();
  await expect(pill).toContainText(/Healthy|Unreachable|Checking/);
});

test('the Now pile add-note button is present', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByRole('button', { name: '✎ note' })).toBeVisible();
});
