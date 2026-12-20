import { test, expect } from '@playwright/test';

test('app loads the table of contents', async ({ page }) => {
  await page.goto('/');
  await expect(page.getByText('Octave', { exact: true })).toBeVisible();
  await expect(page.getByText('back of the book')).toBeVisible();
});

test('deep links still render (SPA fallback)', async ({ page }) => {
  await page.goto('/apx');
  await expect(page.getByRole('heading', { level: 1, name: 'Appendix' })).toBeVisible();
});
