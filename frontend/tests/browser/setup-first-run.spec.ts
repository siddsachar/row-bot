import type { Page } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { existsSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { blockFixtureServiceWorkers, clickNewChat } from './unified-helpers';

// Phase 10 (decisions 9 and 10): until a default model exists, Row-Bot opens
// one question, "How should Row-Bot think?". The fixture makes the profile
// fresh (no model, setup not finished) and fakes everything Setup touches:
// the local runtime, the one-message test, key checks and provider catalogs.
// Nothing reaches a runtime, a provider or the network.

async function fixture(page: Page, path: string) {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated Phase 4 runner');
  const response = await page.request.post(path, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
}

async function openFresh(page: Page, runtime = 'not_installed') {
  await fixture(page, `/__p10_fixture/first-run/fresh?runtime=${runtime}`);
  await page.goto('/app-v2/');
  await expect(page).toHaveURL(/\/app-v2\/setup$/);
  await expect(
    page.getByRole('heading', { name: 'How should Row-Bot think?' }),
  ).toBeVisible();
}

async function expectHome(page: Page) {
  // A phone's Home has no capability tabs (C1); its docked ask box says Home.
  const phone = (page.viewportSize()?.width ?? 1280) < 768;
  await expect(
    phone
      ? page.getByRole('textbox', { name: 'Ask Row-Bot' })
      : page.getByRole('tablist', { name: 'Home capabilities' }),
  ).toBeVisible({ timeout: 15_000 });
  await expect(page).toHaveURL(/\/app-v2\/?$/);
}

/** Picking a model ends setup in the first chat, with its one suggestion (P2-2). */
async function expectFirstChat(page: Page) {
  await expect(page.locator('.chat-empty-first-message')).toHaveText(
    'What can you do for me?',
    { timeout: 15_000 },
  );
  await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?]+$/);
}

test.afterEach(async ({ page }) => {
  await fixture(page, '/__p10_fixture/first-run/restore');
});

/**
 * Review shots (desktop 1280x900 and phone 375x812, light and dark), only on
 * a machine where `.tmp/e1-screens.flag` names their folder.
 */
async function reviewShots(page: Page, name: string) {
  const flag = fileURLToPath(
    new URL('../../../.tmp/e1-screens.flag', import.meta.url),
  );
  const folder = existsSync(flag) ? readFileSync(flag, 'utf8').trim() : '';
  if (!folder) return;
  for (const [size, width, height] of [
    ['desktop', 1280, 900],
    ['phone', 375, 812],
  ] as const) {
    await page.setViewportSize({ width, height });
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await page.waitForTimeout(150);
      await page.screenshot({
        path: `${folder}/${name}-${size}-${scheme}.png`,
        animations: 'disabled',
      });
    }
  }
  await page.emulateMedia({ colorScheme: null });
}

test('a window that can only look says so before the choices, with the step that signs one in (P1-5)', async ({
  page,
}, testInfo) => {
  // The handshake a tab gets when it wasn't opened with the one-time sign-in.
  await blockFixtureServiceWorkers(page.context());
  await page.route('**/api/v1/handshake', async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), may_act: false },
    });
  });
  await openFresh(page);
  const note = page.getByRole('note').filter({
    hasText: 'This window can only look.',
  });
  await expect(note).toContainText(
    /To download a model or sign in, (open Row-Bot from the Start menu|open Row-Bot from Applications|run row-bot in a terminal)/,
  );
  const choices = page.getByRole('group', {
    name: 'How should Row-Bot think?',
  });
  const [noteBox, choicesBox] = [
    await note.boundingBox(),
    await choices.boundingBox(),
  ];
  expect(noteBox!.y).toBeLessThan(choicesBox!.y);
  await screenshot(page, testInfo, 'view-only-setup-note');
  await accessibility(page, testInfo, 'view-only-setup-note-axe');
  await assertNoOverflow(page);
  await reviewShots(page, 'view-only-setup-note');
});

test('no runtime yet: Setup opens, Ollama appears by itself, the pick becomes the default', async ({
  page,
  isMobile,
}, testInfo) => {
  await openFresh(page);
  await screenshot(page, testInfo, 'first-screen');
  await accessibility(page, testInfo, 'first-screen-axe');
  await assertNoOverflow(page);
  const choices = page.getByRole('group', {
    name: 'How should Row-Bot think?',
  });
  // Row-Bot runs models itself (E1): a missing Ollama is not named on the card.
  await expect(
    choices.getByRole('button', { name: /On this computer/ }),
  ).not.toContainText('Ollama');
  await choices.getByRole('button', { name: /On this computer/ }).click();
  // Ollama is one of the equal rows; its Set up shows its steps.
  await page.getByRole('button', { name: 'Set up Ollama' }).click();
  await expect(
    page.getByRole('heading', { name: 'Install Ollama' }),
  ).toBeVisible();
  // The steps follow the server's system (the fixture server runs where the
  // browser does): a command to copy on Linux, a download elsewhere.
  if (process.platform === 'linux')
    await expect(
      page.getByRole('button', {
        name: 'Copy curl -fsSL https://ollama.com/install.sh | sh',
      }),
    ).toBeVisible();
  else
    await expect(
      page.getByRole('link', { name: 'Download Ollama' }),
    ).toHaveAttribute('href', 'https://ollama.com/download');
  await screenshot(page, testInfo, 'not-installed');
  await assertNoOverflow(page);

  // Ollama is installed and started outside Row-Bot: Setup notices by itself.
  const origin = await page.evaluate(() => performance.timeOrigin);
  await fixture(
    page,
    '/__p10_fixture/first-run/runtime?runtime=running&models=fixture-local:8b,fixture-local:27b',
  );
  // Exact: "Ways to run models on this computer" is a list too.
  const models = page.getByRole('list', {
    name: 'Models on this computer',
    exact: true,
  });
  await expect(models.getByRole('button')).toHaveCount(2, { timeout: 10_000 });
  expect(await page.evaluate(() => performance.timeOrigin)).toBe(origin);
  await expect(choices).toContainText('Ollama is running · 2 models');
  await screenshot(page, testInfo, 'detected');
  await models.getByRole('button', { name: /fixture-local:27b/ }).click();
  await expectFirstChat(page);
  await screenshot(page, testInfo, 'first-chat');

  // The pick is the default: Setup no longer opens, and a new chat uses it.
  await page.goto('/app-v2/');
  await expectHome(page);
  await clickNewChat(page);
  if (!isMobile) {
    const pill = page.getByRole('button', { name: 'Model', exact: true });
    await expect(pill).toContainText('fixture-local:27b');
    await expect(
      pill.getByRole('img', { name: 'Runs on this computer' }),
    ).toBeVisible();
  }
});

test('an installed Row-Bot says once that updates download in the background', async ({
  page,
}, testInfo) => {
  // The fixture server is a source checkout, which never updates itself and
  // says nothing; an installed one answers mode "self" (D2).
  await openFresh(page);
  await expect(
    page.getByRole('link', { name: 'Settings › Updates' }),
  ).toHaveCount(0);
  await page.route('**/api/v1/system/updates', (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        revision: 'd'.repeat(64),
        channel: 'stable',
        current_version: '98.0.0',
        last_check: null,
        last_success: null,
        skipped_versions: [],
        available: null,
        dev_install: false,
        mode: 'self',
        auto_check: true,
        auto_download: true,
        engine: {
          phase: 'idle',
          version: null,
          step: null,
          message: null,
          error: null,
          retryable: false,
          apply_when: null,
          full_installer_url: null,
          downloaded: 0,
          total: 0,
        },
        previous_version: null,
        legacy_install: false,
        host: null,
        active_work: [],
        held_back: null,
        feed_url: null,
      },
    }),
  );
  await page.reload();
  const link = page.getByRole('link', { name: 'Settings › Updates' });
  await expect(link).toBeVisible();
  await expect(
    page.getByText('Row-Bot downloads updates in the background.'),
  ).toBeVisible();
  await screenshot(page, testInfo, 'background-updates');
  await assertNoOverflow(page);
  await link.click();
  await expect(page).toHaveURL(/\/app-v2\/settings\/updates$/);
  await expect(
    page.getByRole('switch', { name: 'Download updates automatically' }),
  ).toBeChecked();
});

test('API key: recommended first, a key link, checked before it is saved', async ({
  page,
}, testInfo) => {
  await fixture(page, '/__p4_fixture/provider-credentials');
  await openFresh(page);
  await page.getByRole('button', { name: /With an API key/ }).click();
  const providers = page.getByRole('list', { name: 'Providers' });
  await expect(providers.getByRole('button')).toHaveText([
    /^OpenAI/,
    /^Anthropic/,
    /^Google Gemini/,
    /^OpenRouter/,
  ]);
  await expect(providers).toContainText('Pay per use');
  await expect(providers).toContainText('Credits');
  await expect(page.getByText('More providers')).toBeVisible();
  await providers.getByRole('button', { name: /^Anthropic/ }).click();
  await expect(page.getByRole('link', { name: 'Get a key' })).toHaveAttribute(
    'href',
    'https://console.anthropic.com/settings/keys',
  );
  const key = page.getByRole('textbox', { name: 'API key' });
  await expect(key).toHaveAccessibleDescription('Starts with sk-ant-');
  await expect(
    page.getByText(/Saving sends the key to .+ to check it/),
  ).toBeVisible();
  await key.fill('sk-ant-synthetic-refused');
  await page.getByRole('button', { name: 'Save key' }).click();
  await expect(page.getByRole('alert')).toContainText("didn't accept this key");
  // The refused key was never saved: it is still here to correct.
  await expect(key).toHaveValue('sk-ant-synthetic-refused');
  await screenshot(page, testInfo, 'key-refused');
  await assertNoOverflow(page);
  await key.fill('sk-ant-synthetic-fixture-good');
  await page.getByRole('button', { name: 'Save key' }).click();
  const models = page.getByRole('list', { name: 'Anthropic models' });
  await expect(models.getByRole('button').first()).toBeVisible({
    timeout: 20_000,
  });
  await screenshot(page, testInfo, 'key-models');
  await models.getByRole('button').first().click();
  await expectFirstChat(page);
});

test('a message typed before there was a model is still there after Use (U173)', async ({
  page,
}, testInfo) => {
  await openFresh(page, 'running&models=fixture-local:8b');
  await page.getByRole('button', { name: 'Set up later' }).click();
  await expectHome(page);
  await clickNewChat(page);
  const message = page.getByRole('textbox', { name: 'Message' });
  await message.fill('Hello, who are you?');
  const chat = page.url();
  await page.getByRole('button', { name: 'Set up a model' }).click();
  await expect(page).toHaveURL(/\/app-v2\/setup$/);
  await page.getByRole('button', { name: /On this computer/ }).click();
  await page
    .getByRole('list', { name: 'Models on this computer', exact: true })
    .getByRole('button')
    .first()
    .click();
  await expect(page).toHaveURL(chat, { timeout: 15_000 });
  await expect(message).toHaveValue('Hello, who are you?');
  // On the chosen model, without a reload.
  await expect(
    page.getByRole('button', { name: 'Send', exact: true }),
  ).toBeEnabled();
  await screenshot(page, testInfo, 'back-to-the-message');
});

test('custom endpoint and Set up later: nothing traps the person', async ({
  page,
  browserName,
}, testInfo) => {
  // WebKit reports the access-session check that page.goto cancels as a page
  // error, though the client handles it; Chromium and Firefox stay quiet.
  test.skip(
    browserName === 'webkit',
    'WebKit reports a fetch cancelled by navigation as a page error',
  );
  await openFresh(page);
  await page.getByRole('link', { name: 'Other (custom endpoint)' }).click();
  await expect(
    page.getByRole('dialog', { name: /Add custom endpoint/ }),
  ).toBeVisible();
  await screenshot(page, testInfo, 'custom-endpoint');
  await page.getByRole('button', { name: 'Cancel' }).click();
  // The old Providers link lands on Models, which holds the providers.
  await expect(page).toHaveURL(/\/app-v2\/settings\/models/);
  // A deep link is never redirected; the plain address still opens Setup.
  await page.goto('/app-v2/settings/models');
  await expect(page).toHaveURL(/\/app-v2\/settings\/models$/);
  await page.goto('/app-v2/');
  await expect(page).toHaveURL(/\/app-v2\/setup$/);
  await page.getByRole('button', { name: 'Set up later' }).click();
  await expectHome(page);
  const card = page.getByRole('region', { name: 'Continue setup' });
  await expect(card).toContainText('Choose how Row-Bot thinks');
  await expect(
    card.getByRole('link', { name: 'Choose a model' }),
  ).toHaveAttribute('href', '/app-v2/setup');
  await screenshot(page, testInfo, 'set-up-later');
});
