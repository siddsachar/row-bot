import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { openSeedConversation } from './surface-helpers';

// SB9: Row-Bot goes away while the browser stays online (a sandbox
// restarting, a computer waking). The conversation keeps trying, at most 30 s
// apart, says so with Reconnect there to try now, and picks up by itself.

const phone = (info: TestInfo) =>
  (info.project.use.viewport?.width ?? 1440) < 700;

async function shoot(page: Page, info: TestInfo, name: string) {
  const appearance = phone(info) ? 'dark' : 'light';
  await page.emulateMedia({ colorScheme: appearance });
  await assertNoOverflow(page);
  await screenshot(
    page,
    info,
    `${name}${phone(info) ? '-phone' : ''}-${appearance}`,
  );
  await accessibility(page, info, name);
  await page.emulateMedia({ colorScheme: 'light' });
}

test('a conversation whose server goes away keeps reconnecting, says so, and picks up by itself', async ({
  page,
}, testInfo) => {
  test.setTimeout(150_000);
  // An open stream outlives a route change, so its first request waits for
  // the outage and is refused with everything after it: the server going
  // away while the browser stays online, not the browser going offline.
  let down = false;
  let startOutage = () => {};
  const outage = new Promise<void>((resolve) => (startOutage = resolve));
  const api = (url: URL) => url.pathname.startsWith('/api/v1/');
  await page.route(api, async (route) => {
    if (!down && new URL(route.request().url()).pathname === '/api/v1/events')
      await outage;
    if (down) await route.abort('connectionrefused');
    else await route.continue();
  });
  await openSeedConversation(page);
  await expect(
    page.getByRole('status').filter({ hasText: /^Connected$/ }),
  ).toBeAttached();

  // Every request to Row-Bot is refused, as from a server that isn't there.
  testInfo.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature: 'Failed to load resource: net::ERR_CONNECTION_REFUSED',
      count: 400,
      upTo: true,
      owner: 'SB9 conversation reconnect',
      fixture: 'page.route refuses /api/v1/ for the outage',
    }),
  });
  down = true;
  startOutage();

  const banner = page.locator('.reconnecting-notice');
  await expect(banner).toBeVisible({ timeout: 15_000 });
  // 1, 2, 5 and 10 s, then every 30 s: after 25 s it is on the long wait,
  // still trying, with words and a Reconnect to try now.
  await page.waitForTimeout(25_000);
  await expect(banner).toBeVisible();
  await expect(banner).toContainText(
    'Row-Bot isn’t answering yet. What you last saw is kept, and the chat picks up by itself when it’s back.',
  );
  await expect(
    banner.getByRole('button', { name: 'Try now', exact: true }),
  ).toBeVisible();
  await shoot(page, testInfo, 'reconnecting-long');

  // Row-Bot is back: the conversation picks up with no press.
  down = false;
  await expect(
    page.getByRole('status').filter({ hasText: /^Connected$/ }),
  ).toBeAttached({ timeout: 40_000 });
  await expect(banner).toHaveCount(0);
});

test('a page whose first request to Row-Bot is never answered asks again and opens by itself', async ({
  page,
}, testInfo) => {
  test.setTimeout(120_000);
  testInfo.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature:
        'Failed to load resource: the server responded with a status of 404 (Not Found)',
      count: 1,
      upTo: true,
      owner: 'conversation-reconnect',
      fixture: 'Connected again, the page reads the appearance; none is saved',
    }),
  });
  // U138: a restart or a change of network can swallow the handshake. The
  // page then waited for it until the person reloaded.
  let hold = true;
  let asked = 0;
  await page.route('**/api/v1/handshake', async (route) => {
    asked += 1;
    if (!hold) await route.continue();
  });
  await page.goto('/app-v2/');
  await expect.poll(() => asked).toBe(1);
  await page.waitForTimeout(3_000);
  await expect(page.locator('.home-view')).toHaveCount(0);
  hold = false;
  await expect(page.locator('.home-view')).toBeVisible({ timeout: 25_000 });
  expect(asked).toBe(2);
  await shoot(page, testInfo, 'opened-after-a-held-answer');

  // The same for a page left open while Row-Bot restarts.
  hold = true;
  await page.evaluate(() => {
    window.dispatchEvent(
      new PageTransitionEvent('pagehide', { persisted: true }),
    );
    window.dispatchEvent(
      new PageTransitionEvent('pageshow', { persisted: true }),
    );
  });
  await expect.poll(() => asked).toBe(3);
  await expect(page.getByText('Connecting to your workspace…')).toBeVisible();
  hold = false;
  await expect(page.getByText('Connecting to your workspace…')).toHaveCount(0, {
    timeout: 25_000,
  });
  // Long enough for everything that follows a connection: it never asks twice.
  await page.waitForTimeout(1_500);
  expect(asked).toBe(4);
});
