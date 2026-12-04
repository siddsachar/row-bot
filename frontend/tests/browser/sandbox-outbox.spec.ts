import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';
import { blockFixtureServiceWorkers, dismissNotices } from './unified-helpers';

/*
 * X5 · In a sandbox, a workflow delivers to its made-up outbox. The fixture
 * shows this Row-Bot as a sandbox's own does: its made-up delivery targets, a
 * brought workflow delivering to the made-up Telegram and Slack, and a run
 * whose delivery was written to the outbox, each file one tap away. Nothing
 * is scheduled or run.
 */

const PHONE = { width: 390, height: 844 };
const DESKTOP = { width: 1280, height: 900 };
const NAME = 'Order replies';

async function views(page: Page, info: TestInfo, name: string, focus: Locator) {
  await dismissNotices(page);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    await focus.scrollIntoViewIfNeeded();
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

async function openWorkflows(page: Page) {
  await page.goto('/app-v2/?tab=workflows');
  await page.getByRole('searchbox', { name: 'Search workflows' }).fill(NAME);
  await page
    .getByRole('button', { name: 'Search workflows', exact: true })
    .click();
  const card = page.locator('.workflow-grid > li').filter({ hasText: NAME });
  await expect(card).toHaveCount(1);
  return card;
}

test.use({ serviceWorkers: 'allow', nativeNetwork: true });
test.beforeEach(async ({ context, page }) => {
  await blockFixtureServiceWorkers(context);
  await page.setViewportSize(DESKTOP);
  const seeded = await page.request.post('/__x5_fixture/outbox', {
    headers: fixtureHeaders(),
  });
  expect(seeded.ok(), await seeded.text()).toBe(true);
});
test.afterEach(async ({ page }) => {
  const done = await page.request.post('/__x5_fixture/reset', {
    headers: fixtureHeaders(),
  });
  expect(done.ok()).toBe(true);
});

test('a sandbox’s workflow delivers to its made-up outbox, and its run opens the file', async ({
  page,
}, info) => {
  const card = await openWorkflows(page);
  await card
    .getByRole('button', { name: `Edit workflow: ${NAME}`, exact: true })
    .click();
  const delivery = page.getByRole('group', { name: 'Send results to' });
  await expect(
    delivery.getByRole('checkbox', { name: 'Made-up Telegram' }),
  ).toBeChecked();
  await expect(
    delivery.getByRole('checkbox', { name: 'Made-up Slack' }),
  ).toBeChecked();
  await expect(
    delivery.getByRole('checkbox', { name: 'Made-up email' }),
  ).not.toBeChecked();
  await expect(
    page.getByText(
      'In this sandbox, sending writes a file to outbox/ instead.',
    ),
  ).toBeVisible();
  await views(page, info, 'x5-made-up-targets', delivery);

  const again = await openWorkflows(page);
  await again
    .getByRole('button', { name: `More actions for ${NAME}`, exact: true })
    .click();
  await page
    .getByRole('menuitem', { name: 'Run history', exact: true })
    .click();
  const runs = page.getByRole('region', {
    name: 'Task runs and approvals',
    exact: true,
  });
  const selected = runs.getByRole('region', { name: 'Selected run' });
  const did = selected.getByRole('list', { name: 'What it did' });
  await expect(
    did.getByText(/^Sent to the made-up outbox: outbox\/.+\.md$/),
  ).toHaveCount(2);
  await page.mouse.move(0, 0);
  await page.evaluate(() =>
    (document.activeElement as HTMLElement | null)?.blur(),
  );
  await views(page, info, 'x5-run-outbox', selected);
  // One tap reads what would have gone out.
  await did
    .getByRole('button', { name: /^Open .+made-up-slack-order-replies\.md$/ })
    .click();
  const viewer = page.getByRole('dialog', {
    name: /made-up-slack-order-replies\.md$/,
  });
  await expect(
    viewer.getByText(/Order 1042: thanks, it ships Friday\./),
  ).toBeVisible();
  await views(page, info, 'x5-outbox-file', viewer);
  await page.keyboard.press('Escape');
  await expect(viewer).toBeHidden();
  // A phone shows the run in the workflow's sheet (C2), opened to read it.
  await page.setViewportSize(PHONE);
  const sheet = page.getByRole('dialog', { name: NAME });
  await sheet
    .getByRole('list', { name: 'Recent runs' })
    .getByRole('button')
    .first()
    .click();
  await expect(
    sheet.getByText(/Sent to the made-up outbox: outbox\//).first(),
  ).toBeVisible();
  await views(page, info, 'x5-run-outbox-phone', sheet);
  await sheet
    .getByRole('button', {
      name: /^Open .+made-up-telegram-order-replies\.md$/,
    })
    .click();
  const phoneViewer = page.getByRole('dialog', {
    name: /made-up-telegram-order-replies\.md$/,
  });
  await expect(
    phoneViewer.getByText(/Order 1043: the blue one is back next week\./),
  ).toBeVisible();
  await views(page, info, 'x5-outbox-file-phone', phoneViewer);
});
