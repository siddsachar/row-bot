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
  await fixture(page, '/__l33_fixture/leftovers/clear');
  await fixture(page, '/__r11_fixture/document-copies/clear');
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

// Settings › Storage › What Row-Bot keeps (L3-3: S1): each area with its
// size, worked out in the background, and Free up showing what goes first.
test('each area shows its size, and Free up shows what goes before it deletes', async ({
  page,
}, info) => {
  await fixture(page, '/__l33_fixture/leftovers/old');
  await page.goto('/app-v2/settings/storage');
  const section = page.locator('[data-setting-anchor="storage-areas"]');
  const list = section.getByRole('list', { name: 'What Row-Bot keeps' });
  await expect(
    list.getByRole('status', { name: 'Working out the size' }),
  ).toHaveCount(0, { timeout: 15_000 });
  // Seven areas, and the duplicate received files while there are some. (Document copies show only while
  // there are some, which another spec's documents may leave.)
  await expect(
    list.getByRole('listitem').filter({ hasNotText: 'Document copies' }),
  ).toHaveCount(8);
  await section.scrollIntoViewIfNeeded();
  await shoot(page, info, 'storage-areas');

  const logs = list
    .getByRole('listitem')
    .filter({ hasText: 'Logs and caches' });
  await logs.getByRole('button', { name: 'Free up logs and caches…' }).click();
  const check = logs.getByRole('group', { name: 'Free up logs and caches' });
  await expect(check).toContainText(
    /Row-Bot deletes \d+ crash reports \(\d+ MB\)/,
  );
  await expect(check).toContainText('The newest 3 of each kind stay');
  await check.scrollIntoViewIfNeeded();
  await shoot(page, info, 'storage-free-up-check');

  await check.getByRole('button', { name: 'Free up', exact: true }).click();
  await expect(check).toContainText('Freed');
  await expect(check).toContainText(/Deleted \d+ crash reports \(\d+ MB\)\./);
  await shoot(page, info, 'storage-freed');

  // S2's one-time tidy: the inbox copy goes, the Received Files copy stays.
  const duplicates = list
    .getByRole('listitem')
    .filter({ hasText: 'Duplicate received files' });
  await duplicates
    .getByRole('button', { name: 'Free up duplicate received files…' })
    .click();
  const tidy = duplicates.getByRole('group', {
    name: 'Free up duplicate received files',
  });
  await expect(tidy).toContainText(
    'Row-Bot deletes 1 duplicate received file (3 MB)',
  );
  await expect(tidy).toContainText('Received Files stay');
  await tidy.scrollIntoViewIfNeeded();
  await shoot(page, info, 'storage-duplicates-check');
});

// Settings › Storage › Document copies (R11): processing copies are set aside
// for 30 days and each can be put back; what Row-Bot keeps of removed
// documents is listed with its own date and can be deleted sooner.
test('document processing copies are set aside for 30 days and can be put back', async ({
  page,
}, info) => {
  await fixture(page, '/__r11_fixture/document-copies/old');
  await page.goto('/app-v2/settings/storage');
  const list = page
    .locator('[data-setting-anchor="storage-areas"]')
    .getByRole('list', { name: 'What Row-Bot keeps' });
  const copies = list
    .getByRole('listitem')
    .filter({ hasText: 'Document copies' });
  // Its size, once summed: another spec's finished documents may add theirs.
  await expect(copies).toContainText(/\d+ MB/, { timeout: 15_000 });

  await copies
    .getByRole('button', { name: 'Free up document copies…' })
    .click();
  const check = copies.getByRole('group', {
    name: 'Free up document copies',
  });
  await expect(check).toContainText(
    /processing cop(y|ies) of (a )?finished documents?/,
  );
  const removed = check.getByRole('group', { name: 'Removed documents' });
  await expect(removed).toContainText(
    'Row-Bot keeps a copy for 30 days, then deletes it. For documents you removed before this update, the 30 days started with the update.',
  );
  const budget = removed
    .getByRole('listitem')
    .filter({ hasText: 'old-budget.xlsx · 4 MB' });
  await expect(budget).toContainText(/Will be deleted on \d+ \w+ \d{4}/);
  await check.scrollIntoViewIfNeeded();
  await shoot(page, info, 'storage-document-copies-check');

  await check.getByRole('button', { name: /^Set aside \d+ MB$/ }).click();
  await expect(check).toContainText(/Set aside until \d+ \w+ \d{4}/);
  await expect(check).toContainText(
    /Then (it’s|they’re) deleted; until then you can put (it|each one) back below\./,
  );
  const ours = check
    .getByRole('group', { name: 'Set aside' })
    .getByRole('listitem')
    .filter({ hasText: 'field-guide.pdf · processing copy · 6 MB' });
  await expect(ours).toHaveCount(1);
  await expect(ours).toContainText('Will be deleted on');
  await shoot(page, info, 'storage-document-copies-held');

  // Delete now asks first; Keep them deletes nothing.
  await check.getByRole('button', { name: 'Delete now' }).click();
  await expect(check).toContainText(/(It|They) can’t be put back after this\./);
  await shoot(page, info, 'storage-document-copies-delete-confirm');
  await check.getByRole('button', { name: /^Keep (it|them)$/ }).click();
  await expect(check).not.toContainText(/can’t be put back/);
  await expect(ours).toHaveCount(1);

  await ours.first().getByRole('button', { name: 'Put back' }).click();
  await expect(ours).toHaveCount(0);

  // A removed document's copy: asked about in its row, and only it goes.
  // An earlier search index with text that is nowhere else has no day, and
  // says so before it asks.
  const index = removed.getByRole('listitem').first();
  await expect(index).toContainText(
    'Earlier search index: has the text of 3 documents that are no longer in search',
  );
  await expect(index).toContainText('Stays until you delete it.');
  await index.getByRole('button', { name: 'Delete the copy now' }).click();
  await expect(index).toContainText(
    'It may be the only place that has this text.',
  );
  await index.scrollIntoViewIfNeeded();
  await shoot(page, info, 'storage-earlier-index-confirm');
  await index.getByRole('button', { name: 'Keep it' }).click();
  await expect(index).toHaveCount(1);

  await budget.getByRole('button', { name: 'Delete the copy now' }).click();
  await expect(budget).toContainText('You can’t get it back after this.');
  await budget.scrollIntoViewIfNeeded();
  await shoot(page, info, 'storage-removed-documents-confirm');
  await budget.getByRole('button', { name: 'Delete the copy' }).click();
  await expect(budget).toHaveCount(0);
  await expect(
    removed.getByRole('listitem').filter({ hasText: 'Lease for the shop' }),
  ).toHaveCount(1);
  // Its copy in the wiki vault was edited since: that one is the person's.
  await expect(check).toContainText(
    /You edited a copy in your wiki vault, so it stays there: raw\/\.row-bot-retired\/[a-f0-9]{32}\/old-budget-0123456789\.xlsx/,
  );
  await shoot(page, info, 'storage-removed-documents-edited');
});

// Settings › Voice › Advanced › Voice models (L3-3: S10): each downloaded
// voice model has a remove icon, which asks first. Placeholder Kokoro files;
// nothing loads or downloads them.
test('a downloaded voice model is removed from Voice settings after a confirm', async ({
  page,
}, info) => {
  test.setTimeout(120_000);
  await fixture(page, '/__v8_fixture/kokoro/installed');
  try {
    await page.goto('/app-v2/settings/voice');
    const kokoro = page
      .locator('.settings-row')
      .filter({ hasText: 'Speech output ·' });
    const remove = page.getByRole('button', {
      name: 'Remove the Kokoro voices',
    });
    // The page renders again once its settings are in, which can close
    // Advanced: open it until the voice models show.
    await expect(async () => {
      if (!(await remove.isVisible()))
        await page.getByText('Live voice, other speech models, costs').click();
      await expect(remove).toBeVisible({ timeout: 2_000 });
    }).toPass({ timeout: 20_000 });
    await remove.scrollIntoViewIfNeeded();
    await shoot(page, info, 'voice-models-remove');

    await remove.click();
    await expect(
      page.getByText("This deletes Row-Bot's copy of the Kokoro voices."),
    ).toBeVisible();
    await shoot(page, info, 'voice-models-remove-confirm');
    await page
      .getByRole('button', { name: 'Remove the Kokoro voices' })
      .last()
      .click();
    await expect(
      page.getByRole('button', { name: 'Remove the Kokoro voices' }),
    ).toHaveCount(0);
    // Removed, it leaves Advanced and Set up voice offers it again.
    await expect(kokoro).toHaveCount(0);
    await expect(
      page
        .getByRole('region', { name: 'Set up voice' })
        .getByRole('button', { name: 'Install Kokoro TTS' }),
    ).toBeVisible();
  } finally {
    await fixture(page, '/__v8_fixture/kokoro/fresh');
  }
});

test('a command needing Python asks once to install it, and Storage shows and removes it', async ({
  page,
}, info) => {
  // Python's download is a different size on each system: the card says this one's.
  const { python_download: size } = await fixture(
    page,
    '/__l31_fixture/downloads/restore',
  );
  expect(size).toMatch(/^about \d+ MB$/);
  const card = page.getByRole('complementary', {
    name: 'Approval required: Install Python for your projects?',
  });
  // Where Row-Bot already has uv, only Python; else uv too, which comes first.
  for (const [said, downloads] of [
    ['l35 python with uv fixture', ''],
    ['l35 python fixture', ' and uv, the tool that installs it (about 17 MB),'],
  ] as const) {
    await newConversation(page);
    await composer(page).fill(said);
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(card).toContainText(
      `Row-Bot downloads Python 3.13 (${size})${downloads} from GitHub, checks it, and keeps it in its models folder.`,
    );
  }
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
