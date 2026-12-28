import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { asPairedPhone, onPhone, PHONES, smallControls } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';

// A memory that lost what it said to one new fact before 5.6 (U50) says that
// an earlier version says more; the person picks what to add back, and Undo
// takes it out again. In the panel on a computer and in the sheet on a phone.

async function ida(page: Page, state: 'seeded' | 'removed') {
  const response = await page.request.post(`/__earlier_fixture/${state}`, {
    headers: fixtureHeaders(),
  });
  expect(response.ok(), await response.text()).toBe(true);
}

test.afterEach(async ({ page }) => {
  await ida(page, 'removed');
});

async function addsBack(
  page: Page,
  info: TestInfo,
  device: 'desktop' | 'phone',
  appearance: 'light' | 'dark',
) {
  await ida(page, 'seeded');
  await page.emulateMedia({ colorScheme: appearance });
  await page.goto('/app-v2/?tab=knowledge');
  if (device === 'desktop')
    await page.getByRole('radio', { name: 'List' }).click();
  await page.getByRole('button', { name: /^Ida Fenwick/ }).click();
  const memory = page.getByRole('dialog', { name: 'Ida Fenwick' });
  await expect(
    memory.getByText(/An earlier version from .* says more\./),
  ).toBeVisible();
  await screenshot(page, info, `line-${device}-${appearance}`);

  await memory.getByRole('button', { name: 'See it' }).click();
  await expect(
    memory.getByText(/It may include things you removed yourself/),
  ).toBeVisible();
  await expect(
    memory.getByRole('button', { name: 'Add to this memory' }),
  ).toBeDisabled();
  await memory
    .getByRole('checkbox', { name: 'Is allergic to penicillin.' })
    .check();
  await memory.getByRole('checkbox', { name: /^Plays the viola/ }).check();
  await assertNoOverflow(page);
  await screenshot(page, info, `picked-${device}-${appearance}`);
  await accessibility(page, info, `earlier-version-${device}-${appearance}`);
  if (device === 'phone') {
    // A sentence's whole row is its tap area, not the box alone.
    const rows = await memory
      .locator('.earlier-version label')
      .evaluateAll((labels) =>
        labels.map((label) => label.getBoundingClientRect().height),
      );
    expect(Math.min(...rows)).toBeGreaterThanOrEqual(44);
    const small = await smallControls(page);
    expect(small.filter((control) => !control.startsWith(': '))).toEqual([]);
  }

  await memory.getByRole('button', { name: 'Add 2 sentences' }).click();
  const added =
    'Works in London now. Is allergic to penicillin. Plays the viola in a small orchestra on Tuesday evenings.';
  await expect(memory.getByText(added)).toBeVisible();
  await expect(memory.getByText('Added 2 sentences back.')).toBeVisible();
  await expect(memory.getByRole('checkbox')).toHaveCount(2);
  await screenshot(page, info, `added-${device}-${appearance}`);

  await memory.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(memory.getByText(added)).toHaveCount(0);
  await expect(
    memory.getByRole('checkbox', { name: 'Is allergic to penicillin.' }),
  ).toBeVisible();
}

for (const appearance of ['light', 'dark'] as const)
  test(`what an earlier version said is added back and undone (${appearance})`, async ({
    page,
  }, info) => {
    await addsBack(page, info, 'desktop', appearance);
  });

test.describe('on a phone', () => {
  onPhone(PHONES[1]);
  for (const appearance of ['light', 'dark'] as const)
    test(`what an earlier version said is added back and undone (${appearance})`, async ({
      page,
    }, info) => {
      await asPairedPhone(page);
      await addsBack(page, info, 'phone', appearance);
    });
});
