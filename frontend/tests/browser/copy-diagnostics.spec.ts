import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';

// P2-10: Copy diagnostics, in Settings › System › Logs. The person sees the
// exact text first; Row-Bot only reads it from this server and never sends it.

const phone = (info: TestInfo) =>
  (info.project.use.viewport?.width ?? 1440) < 700;

async function shoot(page: Page, info: TestInfo, name: string) {
  const suffix = phone(info) ? '-phone' : '';
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await page.mouse.move(0, 0);
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}${suffix}-${appearance}`);
  }
  await accessibility(page, info, `${name}${suffix}`);
  await page.emulateMedia({ colorScheme: 'light' });
}

test('Settings › System › Logs: Copy diagnostics shows the exact text first, without keys or emails', async ({
  page,
}, info) => {
  const sentOut: string[] = [];
  page.on('request', (request) => {
    if (request.method() !== 'GET') {
      const body = request.postData() ?? '';
      if (body.includes('Row-Bot diagnostics')) sentOut.push(request.url());
    }
  });
  await page.goto('/app-v2/settings/system');
  const logs = page.getByRole('region', { name: 'Logs' });
  await expect(logs).toContainText('Diagnostics for a bug report');
  await logs.getByRole('button', { name: 'Copy diagnostics' }).click();

  const dialog = page.getByRole('dialog', { name: 'Copy diagnostics' });
  await expect(dialog).toContainText('never sends it anywhere');
  const preview = dialog.getByLabel('Diagnostics', { exact: true });
  await expect(preview).toContainText('Row-Bot diagnostics');
  await expect(preview).toContainText('Version:');
  const text = (await preview.textContent()) ?? '';
  expect(text).not.toMatch(/[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/);
  expect(text).not.toMatch(/[\\/](?:Users|home)[\\/][^\\/\s~]/);
  await shoot(page, info, 'copy-diagnostics-preview');

  await dialog.getByRole('button', { name: 'Cancel' }).click();
  await expect(dialog).toBeHidden();
  expect(sentOut).toEqual([]);
});
