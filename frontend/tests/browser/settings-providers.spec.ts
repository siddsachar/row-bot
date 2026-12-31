import type { Locator, Page } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';

async function fixture(page: Page, name: string) {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser runner');
  const headers = { 'X-Fixture-Token': token, Origin: new URL(base).origin };
  expect(
    (await page.request.post(`/__p4_fixture/${name}`, { headers })).ok(),
  ).toBe(true);
}

/** A provider's sheet: from its tile when connected, else from Add a provider. */
async function openProvider(page: Page, name: string) {
  const connected = page.getByRole('region', { name: 'Connected' });
  await expect(connected.getByRole('list').first()).toBeVisible();
  const tile = connected.locator('.settings-provider-tile', { hasText: name });
  // A runtime on this computer is managed from Local, above Connected.
  const local = page.getByRole('link', { name: `Manage ${name}` });
  if (await local.count()) await local.first().click();
  else if (await tile.count()) await tile.first().click();
  else {
    await connected.getByRole('button', { name: 'Add a provider' }).click();
    const gallery = page.getByRole('dialog', { name: 'Add a provider' });
    for (const tab of await gallery.getByRole('tab').all()) {
      await tab.click();
      const option = gallery.getByRole('button', { name: new RegExp(name) });
      if (await option.count()) {
        await option.first().click();
        break;
      }
    }
  }
  const sheet = page.getByRole('dialog', { name });
  await expect(sheet).toBeVisible();
  return sheet;
}

test('Providers live on Models: a tile per connection, each with its sheet', async ({
  page,
}, info) => {
  await fixture(page, 'provider-credentials');
  // The old page's links land on Models' connections.
  await page.goto('/app-v2/settings/providers');
  await expect(page).toHaveURL(/\/settings\/models#connections$/);
  const connected = page.getByRole('region', { name: 'Connected' });
  const tile = connected.locator('.settings-provider-tile', {
    hasText: 'OpenAI API',
  });
  await expect(tile).toContainText('Connected');
  await expect(page.getByText(/connection readiness not checked/i)).toHaveCount(
    0,
  );
  await expect(page.getByText('Subscription checks')).toHaveCount(0);
  await assertNoOverflow(page);
  await screenshot(page, info, 'providers-connected');
  await accessibility(page, info, 'providers-connected');
  await tile.click();
  const sheet = page.getByRole('dialog', { name: 'OpenAI API' });
  await expect(sheet.locator('summary', { hasText: 'API key' })).toBeVisible();
  await expect(
    sheet.getByRole('button', { name: 'Refresh OpenAI API model list' }),
  ).toBeVisible();
  await expect(sheet.getByRole('search')).toBeVisible();
  await screenshot(page, info, 'providers-sheet');
  await accessibility(page, info, 'providers-sheet');
});

test('A key the provider refused says Check key on its tile and in its sheet', async ({
  page,
}, info) => {
  await fixture(page, 'provider-key-refused/on');
  try {
    for (const [width, height, size] of [
      [1280, 800, 'desktop'],
      [375, 812, 'phone'],
    ] as const) {
      await page.setViewportSize({ width, height });
      for (const colorScheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme });
        await page.goto('/app-v2/settings/models#connections');
        const tile = page
          .getByRole('region', { name: 'Connected' })
          .locator('.settings-provider-tile', { hasText: 'OpenAI API' });
        await expect(tile).toContainText('Check key');
        await assertNoOverflow(page);
        await screenshot(page, info, `key-refused-${size}-${colorScheme}`);
        await tile.click();
        const sheet = page.getByRole('dialog', { name: 'OpenAI API' });
        await expect(sheet).toContainText(
          'OpenAI API refused this key. Check it, or save a new one',
        );
        await screenshot(
          page,
          info,
          `key-refused-sheet-${size}-${colorScheme}`,
        );
        await accessibility(
          page,
          info,
          `key-refused-sheet-${size}-${colorScheme}`,
        );
        await sheet.getByRole('button', { name: 'Close OpenAI API' }).click();
        await expect(sheet).toBeHidden();
      }
    }
  } finally {
    await page.emulateMedia({ colorScheme: 'light' });
    await fixture(page, 'provider-key-refused/off');
  }
});

test('A provider sheet refreshes its own catalog and reports the outcome', async ({
  page,
}) => {
  await page.goto('/app-v2/settings/models');
  const sheet = await openProvider(page, 'Ollama Local');
  const requested = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname ===
        '/api/v1/settings/providers/live/ollama/refresh' &&
      response.request().method() === 'POST',
  );
  await sheet
    .getByRole('button', { name: 'Refresh Ollama Local model list' })
    .click();
  await expect(sheet.locator('.settings-provider-notice')).toContainText(
    'Refreshing Ollama Local...',
  );
  expect((await requested).ok()).toBe(true);
  await expect(sheet.locator('.settings-provider-notice')).not.toContainText(
    'Refreshing Ollama Local...',
    { timeout: 20_000 },
  );
});

test('A provider’s API key is replaced in its sheet', async ({ page }) => {
  await fixture(page, 'provider-credentials');
  await page.goto('/app-v2/settings/models');
  const sheet = await openProvider(page, 'OpenAI API');
  await sheet.locator('summary', { hasText: 'API key' }).click();
  await expect(
    sheet.getByRole('heading', { name: 'OpenAI API key' }),
  ).toBeVisible();
  await sheet.getByLabel('API key').fill('synthetic-browser-replacement');
  const applied = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname ===
        '/api/v1/settings/providers/commands' &&
      response.request().method() === 'POST',
  );
  await sheet.getByRole('button', { name: 'Replace key' }).click();
  expect((await applied).ok()).toBe(true);
  // Saved: the sheet stays, re-reading the provider's models to star.
  await expect(sheet.locator('.settings-provider-notice')).toContainText(
    /OpenAI API/,
  );
});

test('A provider’s API key is removed after one question, asked above its sheet (U135)', async ({
  page,
}, info) => {
  await fixture(page, 'provider-credentials');
  await page.goto('/app-v2/settings/models');
  const sheet = await openProvider(page, 'OpenAI API');
  await sheet.locator('summary', { hasText: 'API key' }).click();
  await sheet.getByRole('button', { name: 'Remove key' }).click();
  const question = page.getByRole('dialog', {
    name: 'Remove the OpenAI API key?',
  });
  await expect(question.getByRole('button', { name: 'Cancel' })).toBeFocused();
  const layer = (dialog: Locator) =>
    dialog.evaluate((node) => Number(getComputedStyle(node).zIndex));
  // Not in reach of the screen reader’s tree while the question is open.
  const under = page.locator('.settings-provider-sheet');
  expect(await layer(question)).toBeGreaterThan(await layer(under));
  await screenshot(page, info, 'remove-key-question');
  await question.getByRole('button', { name: 'Remove', exact: true }).click();
  await expect(sheet).toContainText('API key removed.');
  await expect(sheet.getByRole('button', { name: 'Remove key' })).toHaveCount(
    0,
  );
});

test('A keyed custom endpoint opens its credential dialog after Save', async ({
  page,
}, info) => {
  await fixture(page, 'provider-credentials');
  await page.goto('/app-v2/settings/models');
  await page
    .getByRole('region', { name: 'Connected' })
    .getByRole('button', { name: 'Add a provider' })
    .click();
  const gallery = page.getByRole('dialog', { name: 'Add a provider' });
  await gallery.getByRole('tab', { name: 'Your server' }).click();
  await gallery
    .getByRole('button', { name: /OpenAI-compatible server/ })
    .click();
  const endpoint = page.getByRole('dialog', { name: 'Add custom endpoint' });
  await endpoint
    .getByLabel('Name', { exact: true })
    .fill('Browser keyed endpoint');
  await endpoint.getByText('Advanced', { exact: true }).click();
  await endpoint
    .getByLabel('Endpoint id')
    .fill(`browser-keyed-${info.project.name}`);
  await endpoint.getByLabel('Server address').fill('http://127.0.0.1:9/v1');
  await endpoint.getByLabel('API key required').check();
  const created = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname ===
        '/api/v1/settings/providers/commands' &&
      response.request().method() === 'POST',
  );
  await endpoint.getByRole('button', { name: 'Save' }).click();
  expect((await created).ok()).toBe(true);
  await expect(
    page.getByRole('dialog', { name: 'Custom endpoint API key' }),
  ).toBeVisible();
  await expect(
    page.getByRole('heading', { name: 'Browser keyed endpoint API key' }),
  ).toBeVisible();
});

test('Your own server is added from Add a provider, or from an old link', async ({
  page,
}) => {
  await page.goto('/app-v2/settings/models');
  await page
    .getByRole('region', { name: 'Connected' })
    .getByRole('button', { name: 'Add a provider' })
    .click();
  const gallery = page.getByRole('dialog', { name: 'Add a provider' });
  await gallery.getByRole('tab', { name: 'Your server' }).click();
  await gallery
    .getByRole('button', { name: /OpenAI-compatible server/ })
    .click();
  await expect(
    page.getByRole('dialog', { name: 'Add custom endpoint' }),
  ).toBeVisible();
  // First run and other pages link to the old page with ?add=custom-endpoint.
  await page.goto('/app-v2/settings/providers?add=custom-endpoint');
  await expect(page).toHaveURL(/\/settings\/models\?add=custom-endpoint/);
  await expect(
    page.getByRole('dialog', { name: 'Add custom endpoint' }),
  ).toBeVisible();
});

test.describe('ChatGPT sign-in page', () => {
  // Connect opens the provider's sign-in page in a new tab (V3). The fixture's
  // page is on a reserved name: expected here, and still aborted by the runner.
  test.use({ localSinks: ['https://example.invalid'] });

  test('ChatGPT sign-in runs from its sheet and connects by itself, with nothing to press', async ({
    page,
  }) => {
    await fixture(page, 'subscriptions');
    await page.goto('/app-v2/settings/models');
    // ChatGPT is one card with two ways in; the Codex one is first (C1).
    const sheet = await openProvider(page, 'ChatGPT');
    const codex = sheet.getByRole('region', {
      name: 'ChatGPT (Codex)',
      exact: true,
    });
    await codex.getByRole('button', { name: 'Connect', exact: true }).click();
    const dialog = page.getByRole('dialog', {
      name: 'ChatGPT / Codex',
    });
    const signIn = page
      .context()
      .waitForEvent('request', (request) =>
        request.url().startsWith('https://example.invalid/'),
      );
    await dialog.getByRole('button', { name: 'Connect' }).click();
    // The sheet opened the sign-in page; the page itself never loaded.
    expect((await signIn).url()).toBe('https://example.invalid/device');
    expect(await (await signIn).response()).toBeNull();
    // The code is shown large with a Copy button; the sign-in is checked by
    // itself, so there is no Check now and one status line at a time (U4, U7).
    await expect(dialog.getByText('SYNTHETIC', { exact: true })).toBeVisible();
    await expect(
      dialog.getByRole('button', { name: 'Copy device code' }),
    ).toBeVisible();
    await expect(dialog.getByRole('button', { name: 'Check now' })).toHaveCount(
      0,
    );
    await expect(dialog.getByText('Not signed in')).toHaveCount(0);
    // Connected, the dialog closes by itself and the sheet no longer offers Connect (#1707).
    await expect(dialog).toBeHidden({ timeout: 15_000 });
    await expect(
      codex.getByRole('button', { name: 'Connect', exact: true }),
    ).toHaveCount(0);
  });
});

test('A ChatGPT sign-in that can’t be read here says Not signed in in its dialog too (R1)', async ({
  page,
}, info) => {
  // 5.4.1 real-user test: a copied profile folder showed “Connected · Expires …” in Manage.
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL!;
  const headers = { 'X-Fixture-Token': token, Origin: new URL(base).origin };
  expect(
    (
      await page.request.post('/__r1_fixture/chatgpt-unreadable', { headers })
    ).ok(),
  ).toBe(true);
  for (const [size, viewport] of [
    ['desktop', { width: 1280, height: 900 }],
    ['phone', { width: 390, height: 844 }],
  ] as const) {
    await page.setViewportSize(viewport);
    await page.goto('/app-v2/settings/models');
    const sheet = await openProvider(page, 'ChatGPT');
    await sheet
      .getByRole('region', { name: 'ChatGPT (Codex)', exact: true })
      .getByRole('button', { name: /^(Connect|Sign in again)$/ })
      .click();
    const dialog = page.getByRole('dialog', {
      name: 'ChatGPT / Codex',
    });
    await expect(dialog.getByText('Not signed in')).toBeVisible();
    await expect(dialog.getByText(/^Signed in/)).toHaveCount(0);
    await expect(dialog.getByText(/Expires/)).toHaveCount(0);
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await assertNoOverflow(page);
      await screenshot(page, info, `r1-manage-${size}-${appearance}`);
    }
    await page.emulateMedia({ colorScheme: 'light' });
  }
});

test('xAI OAuth client options save and reset from the provider sheet', async ({
  page,
}) => {
  await fixture(page, 'subscription-options');
  await page.goto('/app-v2/settings/models');
  const sheet = await openProvider(page, 'xAI Grok');
  await sheet.getByRole('button', { name: 'Set up xAI sign-in' }).click();
  const dialog = page.getByRole('dialog', { name: 'Account options' });
  const override = dialog.getByLabel('OAuth client ID override');
  await override.fill('synthetic-browser-client');
  // Saves on Enter or when the field is left (decision 19).
  await override.press('Enter');
  await expect(dialog.getByText('OAuth client ID saved.')).toBeVisible();
  await dialog.getByRole('button', { name: 'Reset to default' }).click();
  await expect(
    dialog.getByText('Using the default OAuth client ID.'),
  ).toBeVisible();
});

/** The ChatGPT sheet's model list for the way in shown: its rows load and are counted (C1). */
async function routeModelsListed(sheet: Locator, tab: 'Codex' | 'Official') {
  await expect(sheet.getByRole('tab', { name: tab })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  const panel = sheet.getByRole('tabpanel');
  await expect(panel.getByRole('status')).toHaveText(
    /^Showing [1-9]\d* of [1-9]\d* models$/,
  );
  await expect(panel.getByRole('listitem').first()).toBeVisible();
  await expect(panel).not.toContainText('Try another provider');
  await panel.getByRole('listitem').first().scrollIntoViewIfNeeded();
}

// Specs share one server: the C1 tests take back the lists they saved, so a
// later spec's Models catalog doesn't open on ChatGPT's few models first.
test.afterEach(async ({ page }, info) => {
  if (!info.title.endsWith('(C1)')) return;
  const response = await page.request.post('/__c1_fixture/chatgpt-off', {
    headers: {
      'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
      Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
    },
  });
  expect(response.ok()).toBe(true);
});

test('ChatGPT is one card with two ways in, Codex first, and the official plan notice shows once (C1)', async ({
  page,
}, info) => {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!;
  const origin = new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin;
  expect(
    (
      await page.request.post('/__c1_fixture/chatgpt-both', {
        headers: { 'X-Fixture-Token': token, Origin: origin },
      })
    ).ok(),
  ).toBe(true);
  await page.goto('/app-v2/settings/models?provider=chatgpt_siwc');
  const notice = page.getByRole('dialog', {
    name: "You're using your ChatGPT plan",
  });
  await expect(notice).toBeVisible();
  await expect(
    notice.getByRole('link', { name: /Manage usage/ }),
  ).toHaveAttribute('href', 'https://chatgpt.com/settings/usage');
  // Opened over ChatGPT's sheet, the notice is the top layer: nothing covers its Got it.
  await expect(page.locator('.drawer-panel')).toBeVisible();
  const gotIt = notice.getByRole('button', { name: 'Got it' });
  const box = (await gotIt.boundingBox())!;
  expect(
    await page.evaluate(
      ([x, y]) => {
        // What is painted there: the modal leaves the layers behind it without pointer events.
        const probe = document.createElement('style');
        probe.textContent = '* { pointer-events: auto !important; }';
        document.head.append(probe);
        const top = document.elementFromPoint(x, y);
        probe.remove();
        return !!top?.closest('.dialog.chatgpt-plan-notice');
      },
      [box.x + box.width - 4, box.y + box.height / 2],
    ),
  ).toBe(true);
  await screenshot(page, info, 'c1-plan-notice-light');
  await notice.getByRole('button', { name: 'Got it' }).click();
  await expect(notice).toBeHidden();

  const sheet = page.getByRole('dialog', { name: 'ChatGPT' });
  await expect(sheet).toBeVisible();
  const rows = sheet.getByRole('region');
  await expect(rows.first()).toHaveAccessibleName('ChatGPT (Codex)');
  const codex = sheet.getByRole('region', { name: 'ChatGPT (Codex)' });
  const official = sheet.getByRole('region', { name: 'ChatGPT (official)' });
  await expect(codex).toContainText(
    'Works on every plan, including Free · chat and pictures',
  );
  await expect(codex).not.toContainText(/Continue with ChatGPT|ChatGPT plan/);
  await expect(official).toContainText(
    "OpenAI's official programme · chat · Go, Plus, Pro, Business",
  );
  await expect(official).toContainText('Pictures use your Codex sign-in');
  // Each signed-in way in lists its own models, Codex's first.
  await routeModelsListed(sheet, 'Codex');
  await assertNoOverflow(page);
  await screenshot(page, info, 'c1-chatgpt-card-codex-light');
  await page.emulateMedia({ colorScheme: 'dark' });
  await screenshot(page, info, 'c1-chatgpt-card-codex-dark');
  await sheet.getByRole('tab', { name: 'Official' }).click();
  await routeModelsListed(sheet, 'Official');
  await expect(sheet.getByRole('tabpanel')).toContainText('GPT-5.5');
  await screenshot(page, info, 'c1-chatgpt-card-official-dark');
  await page.emulateMedia({ colorScheme: 'light' });
  await screenshot(page, info, 'c1-chatgpt-card-official-light');

  // Read once: it doesn't come back.
  await page.reload();
  await expect(page.getByRole('dialog', { name: 'ChatGPT' })).toBeVisible();
  await expect(notice).toHaveCount(0);
});

test('Signed in to Codex only, the official way in offers Continue with ChatGPT and says what it sends (C1)', async ({
  page,
}, info) => {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!;
  const origin = new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin;
  expect(
    (
      await page.request.post('/__c1_fixture/chatgpt-both?official=0', {
        headers: { 'X-Fixture-Token': token, Origin: origin },
      })
    ).ok(),
  ).toBe(true);
  await page.goto('/app-v2/settings/models?provider=chatgpt_siwc');
  const sheet = page.getByRole('dialog', { name: 'ChatGPT' });
  const official = sheet.getByRole('region', { name: 'ChatGPT (official)' });
  const codex = sheet.getByRole('region', { name: 'ChatGPT (Codex)' });
  await expect(codex).toContainText('Signed in');
  await expect(
    codex.getByRole('button', { name: 'Continue with ChatGPT' }),
  ).toHaveCount(0);
  const proceed = official.getByRole('button', {
    name: 'Continue with ChatGPT',
  });
  await expect(proceed).toBeVisible();
  // Codex's models show; the official way in says how to see its own, never "0 of 0".
  await routeModelsListed(sheet, 'Codex');
  await assertNoOverflow(page);
  await screenshot(page, info, 'c1-official-signed-out-light');
  await page.emulateMedia({ colorScheme: 'dark' });
  await screenshot(page, info, 'c1-official-signed-out-dark');
  await sheet.getByRole('tab', { name: 'Official' }).click();
  const panel = sheet.getByRole('tabpanel');
  await expect(panel).toHaveText(
    'Sign in to ChatGPT (official) to see its models.',
  );
  await expect(panel.getByRole('status')).toHaveCount(0);
  await screenshot(page, info, 'c1-official-tab-signed-out-dark');
  await page.emulateMedia({ colorScheme: 'light' });
  await screenshot(page, info, 'c1-official-tab-signed-out-light');
});
