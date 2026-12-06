import type { Page } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES, tapPath } from './phone-helpers';
import { blockFixtureServiceWorkers } from './unified-helpers';

// The phone helpers every phone spec builds on: a phone's size, touch and
// user agent; the handshake a paired phone gets, not the desktop's own; and a
// tap path counted from Home.
for (const phone of PHONES)
  test.describe(phone.name, () => {
    onPhone(phone);

    test('a paired phone reaches Settings › Documents in three taps and is told Row-Bot runs on a server', async ({
      page,
    }, testInfo) => {
      await asPairedPhone(page);
      await page.goto('/app-v2/');
      const main = page.getByRole('navigation', { name: 'Main' });

      // Documents is in More settings on a phone (C3).
      const taps = await tapPath(page, [
        main.getByRole('link', { name: 'Settings' }),
        page.getByRole('link', { name: 'More settings' }),
        page.getByRole('link', { name: /^Documents/ }),
      ]);

      expect(taps).toBe(3);
      await expect(page).toHaveURL(/\/app-v2\/settings\/documents$/);
      const searchRuns = page.getByRole('radiogroup', { name: 'Search runs' });
      await expect(
        searchRuns.getByRole('radio', { name: 'Your Row-Bot server' }),
      ).toBeVisible();
      await expect(
        searchRuns.getByRole('radio', { name: 'This computer' }),
      ).toHaveCount(0);
      await screenshot(
        page,
        testInfo,
        `phone-foundations-documents-${phone.use.viewport.width}`,
      );
    });
  });

/** The handshake a sandbox's tab gets when a program, not the person, opened it. */
async function asViewOnlySandbox(page: Page): Promise<void> {
  await blockFixtureServiceWorkers(page.context());
  await page.route('**/api/v1/handshake', async (route) => {
    const response = await route.fetch();
    const view = await response.json();
    await route.fulfill({
      response,
      json: { ...view, sandbox: true, may_act: false },
    });
  });
}

const SANDBOX = /^Sandbox\. This is a sandbox/;
const VIEW_ONLY = /^View only\. To make changes here/;

// 5.4.1 real-user test R7: a sandbox opened in a narrow window looked exactly
// like the person's own Row-Bot. A phone has no sidebar, so its header says so.
for (const phone of PHONES)
  test.describe(`${phone.name} sandbox`, () => {
    onPhone(phone);

    test('a sandbox and a view-only tab say so in the phone’s header on all four tabs (R7)', async ({
      page,
    }, info) => {
      await asViewOnlySandbox(page);
      await page.goto('/app-v2/');
      const main = page.getByRole('navigation', { name: 'Main' });
      for (const tab of ['Chats', 'Workflows', 'Settings', 'Home'] as const) {
        await main.getByRole('link', { name: tab }).tap();
        await expect(main.getByRole('link', { name: tab })).toHaveAttribute(
          'aria-current',
          'page',
        );
        // Once each, at the top of the screen: the header, there being no sidebar.
        for (const notice of [SANDBOX, VIEW_ONLY]) {
          await expect(page.getByRole('status', { name: notice })).toHaveCount(
            1,
          );
          await expect(
            page.getByRole('status', { name: notice }),
          ).toBeInViewport();
        }
      }
      await expect(
        page.getByRole('heading', { level: 2, name: /^Good / }),
      ).toBeVisible();
      const width = phone.use.viewport.width;
      for (const appearance of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: appearance });
        await assertNoOverflow(page);
        await screenshot(page, info, `r7-phone-${width}-${appearance}`);
      }
      await main.getByRole('link', { name: 'Settings' }).tap();
      await expect(
        page.getByRole('heading', { level: 1, name: 'Settings' }),
      ).toBeVisible();
      for (const appearance of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: appearance });
        await assertNoOverflow(page);
        await screenshot(
          page,
          info,
          `r7-phone-${width}-settings-${appearance}`,
        );
      }
      await page.emulateMedia({ colorScheme: 'light' });
    });
  });

test('on a computer the sidebar keeps the sandbox and view-only notices, and the header has none (R7)', async ({
  page,
}, info) => {
  await asViewOnlySandbox(page);
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto('/app-v2/');
  await expect(
    page.getByRole('heading', { level: 2, name: /^Good / }),
  ).toBeVisible();
  const sidebar = page.getByRole('navigation', {
    name: 'Workspace navigation',
    exact: true,
  });
  await expect(sidebar.getByRole('status', { name: SANDBOX })).toBeVisible();
  await expect(sidebar.getByRole('status', { name: VIEW_ONLY })).toBeVisible();
  await expect(page.getByRole('status', { name: SANDBOX })).toHaveCount(1);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `r7-desktop-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
});
