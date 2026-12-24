import type { Page } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES, tapPath } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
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
      // The search model serves memories too: it's set in Models (A1).
      await page.getByRole('link', { name: 'Open in Models' }).click();
      await expect(page).toHaveURL(/\/app-v2\/settings\/models#search-model$/);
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

const SANDBOX = 'Sandbox · separate from your data';
const VIEW_ONLY = 'View only on this computer';
const SANDBOX_STATUS = /^Sandbox\. This sandbox has its own/;
const VIEW_ONLY_STATUS = /^View only\. To make changes here/;
const LONG_TITLE = 'Planning the quarterly supplier review with three vendors';

/** Taps a notice and reads what it means, as a phone has no hover. */
async function tapShows(page: Page, name: string, text: RegExp) {
  await page.getByRole('button', { name, exact: true }).tap();
  const popover = page.getByRole('dialog', { name, exact: true });
  await expect(popover).toContainText(text);
  await expect(popover).toBeInViewport();
  return popover;
}

// 5.4.1 real-user test R7: a sandbox opened in a narrow window looked exactly
// like the person's own Row-Bot. A phone has no sidebar, so its header says so.
for (const phone of PHONES)
  test.describe(`${phone.name} sandbox`, () => {
    onPhone(phone);

    test('a sandbox and a view-only tab say so in the phone’s header on all four tabs and in a chat, and a tap says what each means (R7)', async ({
      page,
    }, info) => {
      await asViewOnlySandbox(page);
      const created = await page.request.post(
        `/__p3_fixture/named-conversation/${encodeURIComponent(LONG_TITLE)}`,
        { headers: fixtureHeaders() },
      );
      expect(created.ok(), await created.text()).toBe(true);
      const { conversation_id: chat } = (await created.json()) as {
        conversation_id: string;
      };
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
          const button = page.getByRole('button', {
            name: notice,
            exact: true,
          });
          await expect(button).toHaveCount(1);
          await expect(button).toBeInViewport();
        }
      }
      await expect(
        page.getByRole('heading', { level: 2, name: /^Good / }),
      ).toBeVisible();
      const width = phone.use.viewport.width;
      for (const appearance of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: appearance });
        await assertNoOverflow(page);
        await screenshot(page, info, `r7-phone-${width}-home-${appearance}`);
      }
      await page.emulateMedia({ colorScheme: 'light' });
      // A tap says what each means.
      let popover = await tapShows(
        page,
        SANDBOX,
        /its own chats, memory and files, and nothing in it changes/,
      );
      await screenshot(page, info, `r7-phone-${width}-home-tap-sandbox`);
      await page.keyboard.press('Escape');
      await expect(popover).toHaveCount(0);
      popover = await tapShows(page, VIEW_ONLY, /To make changes here/);
      await page.keyboard.press('Escape');
      await expect(popover).toHaveCount(0);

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

      // An open chat: one icon after its title, whose tap says both.
      await page.goto(`/app-v2/conversations/${chat}`);
      const actions = page.getByRole('group', { name: 'Conversation actions' });
      const both = `${SANDBOX} · ${VIEW_ONLY}`;
      await expect(
        page.getByRole('heading', { level: 1, name: LONG_TITLE }),
      ).toBeVisible();
      await expect(
        actions.getByRole('button', { name: both, exact: true }),
      ).toBeInViewport();
      await assertNoOverflow(page);
      for (const appearance of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: appearance });
        await screenshot(page, info, `r7-phone-${width}-chat-${appearance}`);
      }
      await page.emulateMedia({ colorScheme: 'light' });
      popover = await tapShows(
        page,
        both,
        /its own chats, memory and files, and nothing in it changes/,
      );
      await expect(popover).toContainText(/To make changes here/);
      await screenshot(page, info, `r7-phone-${width}-chat-tap`);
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
  await expect(
    sidebar.getByRole('status', { name: SANDBOX_STATUS }),
  ).toBeVisible();
  await expect(
    sidebar.getByRole('status', { name: VIEW_ONLY_STATUS }),
  ).toBeVisible();
  await expect(page.getByRole('status', { name: SANDBOX_STATUS })).toHaveCount(
    1,
  );
  await expect(
    page.getByRole('button', { name: SANDBOX, exact: true }),
  ).toHaveCount(0);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `r7-desktop-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
});
