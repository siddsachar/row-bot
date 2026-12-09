import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { composer, newConversation } from './unified-helpers';

// Settings › Storage › Models and runtimes (L3-1: SB1, S8): where Row-Bot
// keeps what it downloads, and moving it, with the size and free space shown
// first. A synthetic 6 MB model in a scratch folder; nothing is downloaded.

async function fixture(page: Page, path: string) {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser runner');
  const response = await page.request.post(path, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
  return response.json();
}

test.afterEach(async ({ page }) => {
  await fixture(page, '/__l31_fixture/downloads/restore');
});

const phone = (info: TestInfo) =>
  (info.project.use.viewport?.width ?? 1440) < 700;

/** Light and dark, then an accessibility scan of what shows. */
async function shoot(page: Page, info: TestInfo, name: string) {
  const suffix = phone(info) ? '-phone' : '';
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}${suffix}-${appearance}`);
  }
  await accessibility(page, info, `${name}${suffix}`);
  await page.emulateMedia({ colorScheme: 'light' });
}

test('the models and runtimes say where they are, and move back after a check', async ({
  page,
}, info) => {
  await fixture(page, '/__l31_fixture/downloads/restore');
  await page.goto('/app-v2/settings/storage');
  const section = page.locator('[data-setting-anchor="downloads-location"]');
  await expect(
    section.getByRole('heading', { name: 'Models and runtimes' }),
  ).toBeVisible();
  await expect(section.getByText(/ free( on .+)?$/)).toBeVisible();
  await expect(
    section.getByRole('button', { name: 'Move back to the data folder' }),
  ).toHaveCount(0);
  await shoot(page, info, 'storage-location');

  await fixture(page, '/__l31_fixture/downloads/chosen');
  await page.reload();
  await expect(section.getByText(/l31-models/)).toBeVisible();
  await section
    .getByRole('button', { name: 'Move back to the data folder' })
    .click();
  const plan = section.getByRole('group', {
    name: 'Move the models and runtimes',
  });
  await expect(plan).toContainText('Move 6 MB to');
  await expect(plan).toContainText('You can cancel until then.');
  // A long path is shortened in the middle; the whole of it is its tooltip.
  const target = plan.locator('.downloads-location-path');
  await expect(target).toContainText('…');
  await expect(target).toHaveAttribute('title', /.{41,}/);
  await shoot(page, info, 'storage-move-check');

  await plan.getByRole('button', { name: 'Move', exact: true }).click();
  const moved = section.getByRole('status');
  await expect(moved).toContainText('Moved', { timeout: 15_000 });
  await expect(moved).toContainText('Row-Bot now keeps models and runtimes in');
  await expect(
    section.getByRole('button', { name: 'Move back to the data folder' }),
  ).toHaveCount(0);
  await shoot(page, info, 'storage-moved');
});

test('a command needing Python asks once to install it, and Storage shows and removes it', async ({
  page,
}, info) => {
  await newConversation(page);
  await composer(page).fill('l35 python fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page.getByRole('complementary', {
    name: 'Approval required: Install Python for your projects?',
  });
  await expect(card).toContainText(
    'Row-Bot downloads Python 3.13 (about 70 MB), checks it, and keeps it in its models folder.',
  );
  await expect(card).toContainText('This happens once.');
  await card.scrollIntoViewIfNeeded();
  await shoot(page, info, 'python-ask');

  await fixture(page, '/__l31_fixture/downloads/python');
  await page.goto('/app-v2/settings/storage');
  const section = page.locator('[data-setting-anchor="downloads-location"]');
  await expect(section.getByText('Python for your projects')).toBeVisible();
  await expect(section).toContainText(
    'Python 3.13.9 · 67 MB. Installed when a command',
  );
  await shoot(page, info, 'storage-python');

  await section
    .getByRole('button', { name: 'Remove Python for your projects' })
    .click();
  const ask = section.getByRole('group', {
    name: 'Remove Python for your projects',
  });
  await expect(ask).toContainText('Your projects stay.');
  await shoot(page, info, 'storage-python-remove');
  await ask.getByRole('button', { name: 'Remove', exact: true }).click();
  await expect(section.getByText('Python for your projects')).toHaveCount(0);
});
