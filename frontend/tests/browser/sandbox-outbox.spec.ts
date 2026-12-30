import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';
import { blockFixtureServiceWorkers, dismissNotices } from './unified-helpers';

/*
 * X5 · In a sandbox, a workflow delivers to its outbox. The fixture
 * shows this Row-Bot as a sandbox's own does: its outbox delivery targets, a
 * brought workflow delivering to the Telegram and Slack outboxes, and a run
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
  // Leave the page first: an open run still asks for its workflow's run review, and the reset deletes it (a 404).
  await page.goto('about:blank');
  const done = await page.request.post('/__x5_fixture/reset', {
    headers: fixtureHeaders(),
  });
  expect(done.ok()).toBe(true);
});

test('a sandbox’s workflow delivers to its outbox, and its run opens the file', async ({
  page,
}, info) => {
  const card = await openWorkflows(page);
  await card
    .getByRole('button', { name: `Edit workflow: ${NAME}`, exact: true })
    .click();
  const delivery = page.getByRole('group', { name: 'Send results to' });
  await expect(
    delivery.getByRole('checkbox', { name: 'Telegram outbox' }),
  ).toBeChecked();
  await expect(
    delivery.getByRole('checkbox', { name: 'Slack outbox' }),
  ).toBeChecked();
  await expect(
    delivery.getByRole('checkbox', { name: 'Email outbox' }),
  ).not.toBeChecked();
  await expect(
    page.getByText(
      'In this sandbox nothing is sent: each message is saved in the outbox folder for you to read.',
    ),
  ).toBeVisible();
  await views(page, info, 'x5-outbox-targets', delivery);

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
  // Each line names its outbox and says nothing was sent (F11).
  await expect(
    did.getByText('Saved here, not sent', { exact: true }),
  ).toHaveCount(2);
  await expect(did.getByText('Slack outbox', { exact: true })).toBeVisible();
  await page.mouse.move(0, 0);
  await page.evaluate(() =>
    (document.activeElement as HTMLElement | null)?.blur(),
  );
  await views(page, info, 'x5-run-outbox', selected);
  // One tap reads what would have gone out.
  await did
    .getByRole('button', { name: 'Open the Slack outbox message', exact: true })
    .click();
  // Titled in words; the file keeps its name for the download (F11).
  const viewer = page.getByRole('dialog', {
    name: 'Slack outbox',
    exact: true,
  });
  // A message reads as a reply does, its source one toggle away, with one download.
  await expect(
    viewer.getByRole('heading', { name: 'Order replies', exact: true }),
  ).toBeVisible();
  await expect(viewer.getByText(/to you · 4 Dec 2026, 09:02/)).toBeVisible();
  await expect(
    viewer.getByText(/Order 1042: thanks, it ships Friday\./),
  ).toBeVisible();
  await expect(
    viewer.getByRole('button', { name: 'Download Slack outbox.md' }),
  ).toBeVisible();
  await expect(viewer.getByRole('button', { name: /Download/ })).toHaveCount(1);
  await expect(viewer.getByRole('link', { name: /Download/ })).toHaveCount(0);
  await views(page, info, 'x5-outbox-file', viewer);
  const source = viewer.getByRole('button', { name: 'Show as text' });
  await source.click();
  await expect(source).toHaveAttribute('aria-pressed', 'true');
  await expect(viewer.getByText(/^# Order replies/)).toBeVisible();
  await views(page, info, 'x5-outbox-file-source', viewer);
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
    sheet.getByText('Saved here, not sent', { exact: true }).first(),
  ).toBeVisible();
  await views(page, info, 'x5-run-outbox-phone', sheet);
  await sheet
    .getByRole('button', {
      name: 'Open the Telegram outbox message',
      exact: true,
    })
    .click();
  const phoneViewer = page.getByRole('dialog', {
    name: 'Telegram outbox',
    exact: true,
  });
  await expect(
    phoneViewer.getByText(/Order 1043: the blue one is back next week\./),
  ).toBeVisible();
  await views(page, info, 'x5-outbox-file-phone', phoneViewer);
});
