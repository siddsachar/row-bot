import type { Page, Request, Response, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
  writeEvidence,
} from './evidence';
import { blockFixtureServiceWorkers } from './unified-helpers';

// Navigation order: General · Models · Knowledge · Capabilities ·
// Connections · Agents · System.
const settingsRoutes = [
  ['preferences', 'Preferences'],
  ['appearance', 'Appearance'],
  ['buddy', 'Buddy'],
  ['learning', 'Learning'],
  ['proactive', 'Proactive'],
  ['models', 'Models'],
  ['voice', 'Voice'],
  ['knowledge', 'Memory & documents'],
  ['tracker', 'Tracker'],
  ['tools', 'Tools'],
  ['skills', 'Skills'],
  ['apps', 'Apps'],
  ['system', 'System'],
  ['activity', 'Activity'],
  ['access', 'Devices & remote access'],
  ['updates', 'Updates'],
  ['storage', 'Storage'],
  ['data', 'Data'],
] as const;

const firefoxPhoneRoutes = new Set(['models', 'system', 'apps', 'preferences']);

// Legacy ids and moved pages redirect to their new page (and row).
// Google isn't set up in the fixture, so its app opens straight into its setup.
const GOOGLE_SETUP = 'apps/item?id=builtin%3Aaccount%3Agoogle&edit=1';
const aliases = [
  ['integrations', 'apps', 'Apps'],
  ['plugins', 'apps', 'Apps'],
  ['mcp', 'apps', 'Apps'],
  ['wiki', 'knowledge', 'Memory & documents'],
  ['memory', 'knowledge', 'Memory & documents'],
  ['documents', 'knowledge', 'Memory & documents'],
  // Providers merged into Models (5.3.3).
  ['cloud', 'models', 'Models'],
  ['providers', 'models', 'Models'],
  // Accounts and channels are apps: their old pages open the app.
  ['google', GOOGLE_SETUP, 'Apps'],
  ['gmail', GOOGLE_SETUP, 'Apps'],
  ['calendar', GOOGLE_SETUP, 'Apps'],
  ['accounts', 'apps', 'Apps'],
  ['channels', 'apps?category=communication', 'Apps'],
  ['migration', 'data', 'Data'],
  ['search', 'tools', 'Tools'],
  ['utilities', 'tools', 'Tools'],
] as const;

function settingsPath(id: string): string {
  return `/app-v2/settings/${id}`;
}

// In-app navigation: every page.goto opens a fixture session, and the gate
// shares 256 of them, so repeated redirect checks stay in one page load.
async function navigateInApp(page: Page, path: string): Promise<void> {
  await page.evaluate((target) => {
    history.pushState(history.state, '', target);
    dispatchEvent(new PopStateEvent('popstate', { state: history.state }));
  }, path);
}

async function useLightBlueCompact(page: Page): Promise<void> {
  await page.addInitScript(() => {
    localStorage.setItem(
      'row-bot.appearance.v1',
      JSON.stringify({
        version: 1,
        appearance: 'light',
        accent: 'blue',
        density: 'compact',
        reduce_transparency: false,
      }),
    );
  });
}

async function waitForSettings(page: Page, label: string): Promise<void> {
  // The shell comes first; an app page also has its own "Settings" group.
  await expect(
    page.getByRole('region', { name: 'Settings', exact: true }).first(),
  ).toBeVisible();
  // A phone names the page once, in its header row (C3, D7); Buddy's page
  // also leads to Proactive.
  const phone = page.viewportSize()!.width < 768;
  await expect(
    page.getByRole('heading', {
      name: !phone
        ? 'Settings'
        : label === 'Buddy'
          ? 'Buddy & Proactive'
          : label,
      exact: true,
      level: 1,
    }),
  ).toBeVisible();
  if (!phone)
    await expect(
      page.getByRole('heading', { name: label, exact: true, level: 2 }).first(),
    ).toBeVisible();
  await expect(
    page.getByRole('region', { name: label, exact: true }).first(),
  ).toBeVisible();
  await expect
    .poll(() =>
      page.locator('.settings-page-content [aria-busy="true"]').evaluateAll(
        (elements) =>
          elements.filter((element) => {
            const style = getComputedStyle(element);
            return style.display !== 'none' && style.visibility !== 'hidden';
          }).length,
      ),
    )
    .toBe(0);
}

/**
 * Opening any window, on any page, sends two writes that belong to the app,
 * not to the page it opens on: the session handshake, and once after the
 * first screen the Proactive app-open note (`{kind: 'app_open'}`: "you opened
 * Row-Bot" is a break where batched moments may show). Every other write is
 * a consequential request.
 */
function observeConsequentialRequests(page: Page): {
  requests: { method: string; path: string }[];
  appOpenNotes: () => number;
  appearanceHandovers: () => number;
  serverAppearance: () => 'unknown' | 'none' | 'kept';
  stop: () => void;
} {
  const requests: { method: string; path: string }[] = [];
  let appOpenNotes = 0;
  let appearanceHandovers = 0;
  // What the server's handshake said it keeps: the handover is allowed only
  // while it keeps no appearance.
  let serverAppearance: 'unknown' | 'none' | 'kept' = 'unknown';
  const handshake = (response: Response) => {
    const url = new URL(response.url());
    if (
      response.request().method() !== 'POST' ||
      url.pathname !== '/api/v1/handshake' ||
      !response.ok()
    )
      return;
    void response
      .json()
      .then((body: { appearance?: unknown }) => {
        serverAppearance = body.appearance ? 'kept' : 'none';
      })
      .catch(() => undefined);
  };
  const observe = (request: Request) => {
    const url = new URL(request.url());
    const method = request.method();
    if (
      !url.pathname.startsWith('/api/v1/') ||
      ['GET', 'HEAD', 'OPTIONS'].includes(method) ||
      (method === 'POST' && url.pathname === '/api/v1/handshake')
    )
      return;
    if (
      method === 'POST' &&
      url.pathname === '/api/v1/proactive/boundaries' &&
      JSON.stringify(request.postDataJSON()) === '{"kind":"app_open"}'
    )
      appOpenNotes += 1;
    // The look this browser chose before the server kept one is handed to it
    // once at start (SB2): start-up, not the route. The test seeds exactly
    // that state (a local look, none on the server); the check below allows
    // it only when the handshake said the server keeps none.
    else if (method === 'PUT' && url.pathname === '/api/v1/appearance')
      appearanceHandovers += 1;
    else requests.push({ method, path: url.pathname });
  };
  page.on('response', handshake);
  page.on('request', observe);
  return {
    requests,
    appOpenNotes: () => appOpenNotes,
    appearanceHandovers: () => appearanceHandovers,
    serverAppearance: () => serverAppearance,
    stop: () => {
      page.off('request', observe);
      page.off('response', handshake);
    },
  };
}

async function expectCoarseTargets(page: Page, info: TestInfo): Promise<void> {
  const geometry = await page.locator('.settings-shell').evaluate((root) => {
    const seen = new Set<Element>();
    return [
      ...root.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), summary',
      ),
    ]
      .map((element) => {
        const target = element.matches(
          'input[type="checkbox"], input[type="radio"]',
        )
          ? (element.closest('label') ?? element)
          : element;
        if (seen.has(target)) return null;
        seen.add(target);
        const box = target.getBoundingClientRect();
        const style = getComputedStyle(target);
        if (
          box.width <= 0 ||
          box.height <= 0 ||
          style.display === 'none' ||
          style.visibility === 'hidden'
        )
          return null;
        return {
          tag: target.tagName.toLowerCase(),
          name:
            target.getAttribute('aria-label') ||
            target.textContent?.trim().replace(/\s+/g, ' ').slice(0, 100) ||
            target.getAttribute('name') ||
            '',
          width: Math.round(box.width * 10) / 10,
          height: Math.round(box.height * 10) / 10,
        };
      })
      .filter((item): item is NonNullable<typeof item> => item !== null);
  });
  await writeEvidence(info, 'settings-coarse-target-geometry', geometry);
  expect(
    geometry.filter((item) => item.width < 44 || item.height < 44),
    'Visible Settings controls must retain a 44px coarse-pointer target',
  ).toEqual([]);
}

test.use({ serviceWorkers: 'allow' });

test('Settings groups list every page, and search finds pages and rows', async ({
  browserName,
  context,
  page,
}, info) => {
  test.skip(
    browserName !== 'chromium' || info.project.use.viewport!.width !== 1440,
    'One Chromium desktop pass checks the sidebar and compact picker.',
  );
  await blockFixtureServiceWorkers(context);
  await useLightBlueCompact(page);
  await page.goto(settingsPath('knowledge'));
  await waitForSettings(page, 'Memory & documents');
  const navigation = page.getByRole('navigation', {
    name: 'Settings sections',
    exact: true,
  });
  await expect(
    navigation
      .getByRole('list', { name: 'Knowledge', exact: true })
      .getByRole('link'),
  ).toHaveText(['Memory & documents', 'Tracker']);
  await expect(
    navigation.getByRole('link', { name: 'Memory & documents', exact: true }),
  ).toHaveAttribute('aria-current', 'page');
  await expect(
    navigation.getByRole('link', { name: 'Models', exact: true }),
  ).toBeVisible();
  await assertNoOverflow(page);
  await screenshot(page, info, 'settings-category-deep-link-wide');

  // "/" focuses search; a page result navigates, a row result jumps to it.
  await page
    .getByRole('heading', { name: 'Memory & documents', exact: true, level: 2 })
    .click();
  await page.keyboard.press('/');
  const search = navigation.getByRole('searchbox', { name: 'Find a setting' });
  await expect(search).toBeFocused();
  await search.fill('gmail');
  const google = navigation
    .getByRole('list', { name: 'Matching settings', exact: true })
    .getByRole('link', { name: 'Google account', exact: true });
  await expect(google).toBeVisible();
  await google.focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(
    ({ pathname, search }) => pathname + search === settingsPath(GOOGLE_SETUP),
  );
  await expect(
    page.getByRole('heading', { name: 'Connect Google', exact: true }),
  ).toBeVisible();
  await search.fill('dream');
  await navigation
    .getByRole('list', { name: 'Matching settings', exact: true })
    .getByRole('link', { name: 'Dream Cycle', exact: true })
    .click();
  await expect(page).toHaveURL(
    new RegExp(`${settingsPath('knowledge')}#dream-cycle$`),
  );
  await waitForSettings(page, 'Memory & documents');
  await expect(
    page.locator('[data-setting-anchor="dream-cycle"]'),
  ).toBeInViewport();
  await assertNoOverflow(page);
  await screenshot(page, info, 'settings-category-search-wide');

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(settingsPath('models'));
  await waitForSettings(page, 'Models');
  // A phone's page is one header row with its way back to the list and no
  // second search (D6, D7); the keyboard reaches the list's rows.
  await expect(navigation).toHaveCount(0);
  await expect(
    page.getByRole('searchbox', { name: 'Find a setting' }),
  ).toHaveCount(0);
  await page.getByRole('link', { name: 'Back to Settings' }).focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/app-v2\/settings$/);
  await page
    .getByRole('list', { name: 'Row-Bot' })
    .getByRole('link', { name: 'Voice', exact: true })
    .focus();
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(new RegExp(`${settingsPath('voice')}$`));
  await waitForSettings(page, 'Voice');
  await assertNoOverflow(page);
  await screenshot(page, info, 'settings-picker-keyboard-narrow');
});

test('Settings shell preserves the exact owner order aliases history and reload', async ({
  browserName,
  context,
  page,
}, info) => {
  test.skip(
    ![1440, 390].includes(info.project.use.viewport!.width),
    'The dedicated Settings lane covers the required desktop and phone sizes.',
  );
  await blockFixtureServiceWorkers(context);
  await useLightBlueCompact(page);
  await page.goto('/app-v2/settings');
  // A desktop opens on Models beside the list; a phone on the list (D6).
  if (info.project.use.viewport!.width >= 768) {
    await expect(page).toHaveURL(new RegExp(`${settingsPath('models')}$`));
    await waitForSettings(page, 'Models');
  } else await expect(page).toHaveURL(/\/app-v2\/settings$/);

  const expectedLabels = settingsRoutes.map(([, label]) => label);
  const navigation = page.getByRole('navigation', {
    name: 'Settings sections',
    exact: true,
  });
  if (info.project.use.viewport!.width < 768) {
    // A phone: This phone, Row-Bot's six pages, and More settings with the
    // rest in the computer's groups and order (C3, D6).
    await expect(
      page.getByRole('list', { name: 'Row-Bot' }).getByRole('link'),
    ).toHaveText([
      'Models',
      'Voice',
      'Memory & documents',
      'Apps',
      'Activity',
      'Buddy & Proactive',
    ]);
    await page.getByRole('link', { name: 'More settings' }).click();
    const rowBot = new Set([
      'Models',
      'Voice',
      'Memory & documents',
      'Apps',
      'Activity',
      'Buddy',
      'Proactive',
    ]);
    await expect(page.locator('.phone-settings').getByRole('link')).toHaveText(
      expectedLabels.filter((label) => !rowBot.has(label)),
    );
  } else {
    await expect(navigation).toBeVisible();
    await expect(navigation.getByRole('heading')).toHaveCount(0);
    const groups = navigation.getByRole('list');
    await expect(groups).toHaveCount(6);
    expect(
      await groups.evaluateAll((lists) =>
        lists.map((list) => list.getAttribute('aria-label')),
      ),
    ).toEqual([
      'General',
      'Models',
      'Knowledge',
      'Capabilities',
      'Connections',
      'System',
    ]);
    await expect(navigation.getByRole('link')).toHaveText(expectedLabels);
  }

  // The first alias is a fresh deep link; the rest redirect in the app.
  for (const [index, [alias, destination, label]] of aliases.entries()) {
    if (index === 0) await page.goto(settingsPath(alias));
    else await navigateInApp(page, settingsPath(alias));
    // Where it ends up: an address it only passes through may be gone before it is read.
    await expect(page).toHaveURL(
      ({ pathname, search }) => pathname + search === settingsPath(destination),
    );
    // On a phone an app's own settings page names itself in the header row.
    await waitForSettings(
      page,
      destination === GOOGLE_SETUP && page.viewportSize()!.width < 768
        ? 'Advanced settings'
        : label,
    );
    if (destination === GOOGLE_SETUP)
      await expect(
        page.getByRole('heading', { name: 'Connect Google', exact: true }),
      ).toBeVisible();
  }
  // Goals belong to one conversation: the old page opens a conversation.
  await navigateInApp(page, settingsPath('goals'));
  await expect
    .poll(() => new URL(page.url()).pathname)
    .not.toContain('/settings');
  // Agent profiles are the sidebar's Agents dialog: old links open it (B260).
  for (const old of ['profiles', 'agent-profiles']) {
    await navigateInApp(page, settingsPath(old));
    const agents = page.getByRole('dialog', { name: 'Agents', exact: true });
    await expect(agents).toBeVisible();
    await expect
      .poll(() => new URL(page.url()).pathname)
      .not.toContain('/settings');
    await page.keyboard.press('Escape');
    await expect(agents).toHaveCount(0);
  }

  await page.goto(settingsPath('buddy'));
  await page.goto(settingsPath('models'));
  await page.goto(settingsPath('tracker'));
  await page.goBack();
  await expect(page).toHaveURL(new RegExp(`${settingsPath('models')}$`));
  await waitForSettings(page, 'Models');
  await page.goForward();
  await expect(page).toHaveURL(new RegExp(`${settingsPath('tracker')}$`));
  await waitForSettings(page, 'Tracker');
  await page.reload();
  await expect(page).toHaveURL(new RegExp(`${settingsPath('tracker')}$`));
  await waitForSettings(page, 'Tracker');
  await assertNoOverflow(page);
  await accessibility(page, info, 'settings-shell-navigation-axe');
  await screenshot(page, info, 'settings-shell-navigation');
  await writeEvidence(info, 'settings-route-contract', {
    order: settingsRoutes.map(([id]) => id),
    aliases: Object.fromEntries(
      aliases.map(([alias, destination]) => [alias, destination]),
    ),
    history: ['buddy', 'models', 'tracker', 'back:models', 'forward:tracker'],
    reload: 'tracker',
    browser: browserName,
  });
});

for (const [id, label] of settingsRoutes) {
  test(`${label} Settings deep parity route is passive accessible and overflow-safe`, async ({
    browserName,
    context,
    page,
  }, info) => {
    test.skip(
      ![1440, 390].includes(info.project.use.viewport!.width),
      'The dedicated Settings lane covers the required desktop and phone sizes.',
    );
    test.skip(
      browserName === 'firefox' && !firefoxPhoneRoutes.has(id),
      'Firefox phone smoke is scoped to the shell, Models, System, MCP, and Preferences.',
    );
    await blockFixtureServiceWorkers(context);
    await useLightBlueCompact(page);
    const observation = observeConsequentialRequests(page);
    try {
      await page.goto(settingsPath(id));
      await waitForSettings(page, label);
      await expect(page.locator('html')).toHaveAttribute('data-theme', 'light');
      await expect(page.locator('html')).toHaveAttribute('data-accent', 'blue');
      await expect(page.locator('html')).toHaveAttribute(
        'data-density',
        'compact',
      );
      await assertNoOverflow(page);
      const phone = info.project.use.viewport!.width === 390;
      // A phone has no Close (the tab bar), and its page goes back to the
      // list of pages instead (D6).
      // Back to its list: More settings for the pages outside Row-Bot (C3).
      const back = [
        'models',
        'voice',
        'knowledge',
        'apps',
        'activity',
        'buddy',
      ].includes(id)
        ? 'Back to Settings'
        : id === 'proactive'
          ? 'Back to Buddy & Proactive'
          : 'Back to More settings';
      const exit = page.getByRole('link', {
        name: phone ? back : 'Close settings',
        exact: true,
      });
      await exit.focus();
      await page.keyboard.press('Tab');
      expect(
        await page.locator('.settings-shell').evaluate((root) => {
          const active = document.activeElement;
          return !!active && active !== document.body && root.contains(active);
        }),
        `${label} must retain keyboard focus inside the Settings shell`,
      ).toBe(true);
      if (phone) {
        // One header on phones (B119): Settings carries the way back and
        // the commands instead of a second bar above it.
        await expect(page.locator('.compact-controls')).toHaveCount(0);
        await expect(
          page
            .locator('.settings-shell-header')
            .getByRole('link', { name: back }),
        ).toBeVisible();
        await expectCoarseTargets(page, info);
      }
      await accessibility(page, info, `settings-${id}-axe`);
      await screenshot(page, info, `settings-${id}-light-blue-compact`);
    } finally {
      observation.stop();
      await writeEvidence(info, `settings-${id}-request-boundary`, {
        consequential_requests: observation.requests,
        app_open_notes: observation.appOpenNotes(),
        appearance_handovers: observation.appearanceHandovers(),
        server_appearance: observation.serverAppearance(),
        allowed_render_requests:
          'GET/HEAD/OPTIONS, the session handshake, one app-open note and one appearance handover',
      });
    }
    expect(
      observation.requests,
      `${label} must not issue a consequential API request while rendering`,
    ).toEqual([]);
    expect(
      observation.appOpenNotes(),
      'A window notes that it opened once',
    ).toBeLessThanOrEqual(1);
    expect(
      observation.appearanceHandovers(),
      'A local look is handed over once, and only to a server that keeps none',
    ).toBeLessThanOrEqual(observation.serverAppearance() === 'none' ? 1 : 0);
  });
}

test('Preferences snapshot owner reviews cancels saves receipts and reloads one local setting', async ({
  browserName,
  context,
  page,
}, info) => {
  test.skip(
    browserName !== 'chromium' || info.project.use.viewport!.width !== 1440,
    'One Chromium desktop pass owns the representative snapshot mutation.',
  );
  await blockFixtureServiceWorkers(context);
  await useLightBlueCompact(page);
  await page.goto(settingsPath('preferences'));
  await waitForSettings(page, 'Preferences');

  const name = page.getByRole('textbox', { name: 'Name', exact: true });
  await expect(name).toBeVisible();
  const original = await name.inputValue();
  const replacement =
    original === 'Synthetic Settings Browser'
      ? 'Synthetic Settings Browser Reloaded'
      : 'Synthetic Settings Browser';
  const owner = page.locator('.settings-saved-control').filter({ has: name });
  const commandRequests: string[] = [];
  const recordCommand = (request: Request) => {
    const path = new URL(request.url()).pathname;
    if (
      request.method() === 'POST' &&
      (path === '/api/v1/settings/snapshot/review' ||
        path === '/api/v1/settings/snapshot/commands')
    )
      commandRequests.push(path);
  };
  page.on('request', recordCommand);
  try {
    // Decision 19: no Save or Revert. Escape is the non-mutating path: it
    // puts the saved value back without a review or a command.
    await name.fill(replacement);
    await expect(
      owner.getByRole('button', { name: 'Save', exact: true }),
    ).toHaveCount(0);
    await expect(owner.getByRole('button', { name: /^Revert/ })).toHaveCount(0);
    await name.press('Escape');
    await expect(name).toHaveValue(original);
    expect(commandRequests).toEqual([]);

    await name.fill(replacement);
    await assertNoOverflow(page);
    await accessibility(page, info, 'settings-snapshot-review-axe');
    await screenshot(page, info, 'settings-snapshot-review');

    // Save is reviewed by the server and committed in one step.
    const reviewed = page.waitForResponse(
      (response) =>
        response.request().method() === 'POST' &&
        new URL(response.url()).pathname === '/api/v1/settings/snapshot/review',
    );
    const saved = page.waitForResponse(
      (response) =>
        response.request().method() === 'POST' &&
        new URL(response.url()).pathname ===
          '/api/v1/settings/snapshot/commands',
    );
    // Enter (or leaving the field) saves: reviewed and committed in one step.
    await name.press('Enter');
    expect((await reviewed).ok()).toBe(true);
    const saveResponse = await saved;
    expect(saveResponse.ok()).toBe(true);
    const receipt = (await saveResponse.json()) as {
      command_id: string;
      status: string;
      snapshot?: { preferences?: { identity?: { name?: string } } };
    };
    expect(receipt.status).toBe('completed');
    expect(receipt.snapshot?.preferences?.identity?.name).toBe(replacement);
    // The save is confirmed by the floating notice, with Undo (B258).
    const savedNotice = page
      .locator('.toast')
      .filter({ hasText: 'Name saved' });
    await expect(savedNotice).toBeVisible();
    await expect(
      savedNotice.getByRole('button', { name: 'Undo', exact: true }),
    ).toBeVisible();
    expect(commandRequests).toEqual([
      '/api/v1/settings/snapshot/review',
      '/api/v1/settings/snapshot/commands',
    ]);

    // Read the durable receipt with the already authenticated synthetic
    // browser session. The proof remains local to this closure and is never
    // written to evidence.
    const requestHeaders = await saveResponse.request().allHeaders();
    const receiptResponse = await page.request.get(
      `/api/v1/settings/snapshot/commands/${receipt.command_id}`,
      {
        headers: {
          'X-Client-Session': requestHeaders['x-client-session'],
          'X-CSRF-Token': requestHeaders['x-csrf-token'],
        },
      },
    );
    expect(receiptResponse.ok()).toBe(true);
    const durableReceipt = (await receiptResponse.json()) as {
      command_id: string;
      status: string;
    };
    expect(durableReceipt).toMatchObject({
      command_id: receipt.command_id,
      status: 'completed',
    });

    await page.reload();
    await waitForSettings(page, 'Preferences');
    await expect(
      page.getByRole('textbox', { name: 'Name', exact: true }),
    ).toHaveValue(replacement);
    await writeEvidence(info, 'settings-snapshot-mutation-result', {
      page: 'preferences',
      field: 'identity.name',
      revert_without_request: true,
      command_count: commandRequests.length,
      receipt_status: durableReceipt.status,
      reload_persisted: true,
      secret_material_recorded: false,
    });
  } finally {
    page.off('request', recordCommand);
  }
});

test('Keyboard-only Settings traversal reaches navigation and local controls', async ({
  browserName,
  context,
  page,
}, info) => {
  test.skip(
    browserName !== 'chromium' || info.project.use.viewport!.width !== 1440,
    'One Chromium desktop pass owns the keyboard traversal.',
  );
  await blockFixtureServiceWorkers(context);
  await useLightBlueCompact(page);
  await page.goto(settingsPath('models'));
  await waitForSettings(page, 'Models');

  const close = page.getByRole('link', { name: 'Close settings', exact: true });
  await close.focus();
  await expect(close).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(
    page.getByRole('searchbox', { name: 'Find a setting' }),
  ).toBeFocused();
  // Every page link follows in navigation order.
  const nav = page.getByRole('navigation', {
    name: 'Settings sections',
    exact: true,
  });
  for (const name of [
    'Preferences',
    'Appearance',
    'Buddy',
    'Learning',
    'Proactive',
  ]) {
    await page.keyboard.press('Tab');
    await expect(nav.getByRole('link', { name, exact: true })).toBeFocused();
  }
  await page.keyboard.press('Tab');
  const models = nav.getByRole('link', { name: 'Models', exact: true });
  await expect(models).toBeFocused();
  await page.keyboard.press('Enter');
  await waitForSettings(page, 'Models');

  // The catalog's job chips work from the keyboard (B229).
  const chips = page.getByRole('group', { name: 'Model category' });
  const vision = chips.getByRole('button', { name: 'Vision', exact: true });
  await vision.focus();
  await expect(vision).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(vision).toHaveAttribute('aria-pressed', 'true');
  await expect(
    chips.getByRole('button', { name: 'Chat', exact: true }),
  ).toHaveAttribute('aria-pressed', 'false');

  await page.goto(settingsPath('appearance'));
  await waitForSettings(page, 'Appearance');
  // The last look card, then the colour theme (U37: no Appearance dropdown).
  const appearance = page.getByRole('button', { name: 'Dark', exact: true });
  await appearance.focus();
  await expect(appearance).toBeFocused();
  await page.keyboard.press('Tab');
  await expect(
    page
      .getByRole('radiogroup', { name: 'Colour theme', exact: true })
      .getByRole('radio', { checked: true }),
  ).toBeFocused();

  const restore = page.getByRole('button', {
    name: 'Reset layout',
    exact: true,
  });
  await restore.focus();
  await expect(restore).toBeFocused();
  await page.keyboard.press('Enter');
  await expect(page.getByText('Layout reset', { exact: true })).toBeVisible();
  await assertNoOverflow(page);
  await accessibility(page, info, 'settings-keyboard-axe');
  await screenshot(page, info, 'settings-keyboard-focus-restored');
});

test('Leaving Tools takes its sections with it (B183)', async ({
  browserName,
  context,
  page,
}, info) => {
  test.skip(
    browserName !== 'chromium' || info.project.use.viewport!.width < 900,
    'The settings link column exists from 900px.',
  );
  await blockFixtureServiceWorkers(context);
  const duplicateKeys: string[] = [];
  page.on('console', (message) => {
    if (/same key/i.test(message.text())) duplicateKeys.push(message.text());
  });
  await page.goto(settingsPath('tools'));
  await waitForSettings(page, 'Tools');
  await expect(
    page.getByRole('heading', { name: 'Custom tools', exact: true }),
  ).toBeVisible();
  await page
    .getByRole('navigation', { name: 'Settings sections', exact: true })
    .getByRole('link', { name: 'Data', exact: true })
    .click();
  await waitForSettings(page, 'Data');
  await expect(
    page.getByRole('heading', { name: 'Back up and restore', exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole('heading', { name: 'Custom tools', exact: true }),
  ).toHaveCount(0);
  expect(duplicateKeys).toEqual([]);
});

test('links to Proactive sources, kinds and the wrap open Customise and land on the row (audit #7)', async ({
  page,
}, info) => {
  for (const [anchor, region] of [
    ['sources', 'Sources'],
    ['kinds', 'What to bring up'],
    ['wrap', 'What to bring up'],
  ] as const) {
    await page.goto(`/app-v2/settings/proactive#${anchor}`);
    await waitForSettings(page, 'Proactive');
    await expect(
      page.getByRole('region', { name: region, exact: true }),
    ).toBeInViewport();
  }
  await expect(
    page.getByRole('switch', { name: 'End-of-day wrap' }),
  ).toBeVisible();
  await screenshot(page, info, 'proactive-customise-open');
});

test('the Dream Cycle lives in Memory & documents, and its old address lands on a link to it (audit #9)', async ({
  page,
}, info) => {
  await page.goto('/app-v2/settings/preferences#dream-cycle');
  await waitForSettings(page, 'Preferences');
  const link = page.getByRole('link', {
    name: 'Open Dream Cycle in Memory & documents',
  });
  await expect(link).toBeInViewport();
  await screenshot(page, info, 'dream-cycle-old-address');
  await link.click();
  await expect(page).toHaveURL(/\/settings\/knowledge#dream-cycle$/);
  await waitForSettings(page, 'Memory & documents');
  const group = page.getByRole('region', {
    name: 'Overnight tidy-up',
    exact: true,
  });
  await expect(group).toBeInViewport();
  await expect(
    group.getByRole('switch', { name: /Dream Cycle/ }),
  ).toBeVisible();
  await screenshot(page, info, 'dream-cycle-in-memory');
});

test('hourly connection checks are switched in Privacy, and Monitor links there (audit #9)', async ({
  page,
}, info) => {
  // Phones have no Monitor (D5): Privacy is where a phone reaches the switch.
  if (info.project.name.includes('phone')) {
    await page.goto('/app-v2/settings/system#connection-checks');
  } else {
    await page.goto('/app-v2/?tab=monitor');
    // Details wait behind Show details while everything passes (U38), and
    // are open while a check needs attention.
    const show = page.getByRole('button', { name: 'Show details' });
    const link = page.getByRole('link', {
      name: 'Open Settings › System › Privacy',
    });
    await expect(show.or(link)).toBeVisible({ timeout: 15_000 });
    if (await show.isVisible()) await show.click();
    await expect(
      page.getByRole('switch', { name: 'Check connections every hour' }),
    ).toHaveCount(0);
    await link.scrollIntoViewIfNeeded();
    await screenshot(page, info, 'connection-checks-monitor');
    await link.click();
  }
  await expect(page).toHaveURL(/\/settings\/system#connection-checks$/);
  await waitForSettings(page, 'System');
  const hourly = page
    .getByRole('region', { name: 'Privacy', exact: true })
    .getByRole('switch', { name: 'Check connections every hour' });
  await expect(hourly).toBeInViewport();
  await expect(hourly).toBeChecked();
  await screenshot(page, info, 'connection-checks-privacy');
  await hourly.click();
  await expect(hourly).not.toBeChecked();
  await page.reload();
  await expect(hourly).not.toBeChecked();
  await hourly.click();
  await expect(hourly).toBeChecked();
});

test('Create skills while chatting lives in Skills, and its Learning address lands on a link to it (audit #9)', async ({
  page,
}, info) => {
  await page.goto(
    '/app-v2/settings/learning#identity.self_improvement_enabled',
  );
  await waitForSettings(page, 'Learning');
  const link = page.getByRole('link', {
    name: 'Open Create skills while chatting in Skills',
  });
  await expect(link).toBeInViewport();
  await screenshot(page, info, 'skill-offers-old-address');
  await link.click();
  await expect(page).toHaveURL(
    /\/settings\/skills#identity\.self_improvement_enabled$/,
  );
  await waitForSettings(page, 'Skills');
  const group = page.getByRole('region', {
    name: 'While chatting',
    exact: true,
  });
  await expect(group).toBeInViewport();
  await expect(
    group.getByRole('switch', { name: 'Create skills while chatting' }),
  ).toBeChecked();
  await screenshot(page, info, 'skill-offers-in-skills');
});

test('Memory says its saved settings are loading while they are slow, then shows them', async ({
  page,
}, info) => {
  // A slow snapshot never leaves Memory with only the wiki vault and no word.
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route('**/api/v1/settings/snapshot', async (route) => {
    await held;
    await route.continue();
  });
  await page.goto('/app-v2/settings/knowledge#dream-cycle');
  await expect(
    page
      .getByRole('heading', { name: 'Memory & documents', exact: true })
      .first(),
  ).toBeVisible();
  const loading = page.getByRole('status', {
    name: 'Loading saved Settings',
  });
  await expect(loading).toBeVisible();
  await screenshot(page, info, 'memory-settings-loading');
  await page.emulateMedia({ colorScheme: 'dark' });
  await screenshot(page, info, 'memory-settings-loading-dark');
  await page.emulateMedia({ colorScheme: 'light' });
  release();
  await expect(
    page.getByRole('region', { name: 'Overnight tidy-up', exact: true }),
  ).toBeVisible();
  await expect(loading).toHaveCount(0);
});

test('a long error in a Settings row leaves its description readable', async ({
  page,
}, info) => {
  // A failed download answers with what went wrong and what to do (staged: nothing is downloaded).
  await page.route('**/api/v1/settings/snapshot/commands', (route) =>
    route.fulfill({
      json: {
        command_id: route.request().postDataJSON().command_id,
        status: 'rejected',
        code: 'settings_action_failed',
        settings_revision: null,
        snapshot: null,
        action_result: {
          code: 'failed',
          message: "The speech model couldn't be downloaded.",
          remediation:
            'Check your connection and try again. Settings › System › Logs says why.',
        },
      },
    }),
  );
  await page.goto('/app-v2/settings/voice');
  await waitForSettings(page, 'Voice');
  const row = page
    .locator('.settings-row')
    .filter({ has: page.getByRole('button', { name: /^Install/ }) })
    .first();
  await row.getByRole('button', { name: /^Install/ }).click();
  await expect(row.getByRole('alert')).toContainText("couldn't be downloaded");
  for (const [width, height] of [
    [1211, 820],
    [390, 844],
  ] as const) {
    await page.setViewportSize({ width, height });
    // The page changes to its phone layout just after the resize.
    await expect
      .poll(async () => {
        const text = await row.locator('.settings-row-text').boundingBox();
        return text!.width;
      })
      .toBeGreaterThan(240);
    await assertNoOverflow(page);
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme });
      await row.scrollIntoViewIfNeeded();
      await screenshot(page, info, `row-error-${width}-${colorScheme}`);
    }
  }
});

test('the search model is a Models default, and an old Documents link lands on it (A1)', async ({
  page,
}, info) => {
  // Counts as a profile with saved memories and documents has them.
  await page.route('**/api/v1/settings/snapshot', async (route) => {
    const response = await route.fetch();
    const snapshot = await response.json();
    snapshot.knowledge.availability = 'available';
    snapshot.knowledge.entities = 312;
    snapshot.documents.indexed_documents = 4;
    await route.fulfill({ response, json: snapshot });
  });
  // Memory & documents keeps one row for search, which opens it in Models.
  await page.goto('/app-v2/settings/documents');
  const moved = page.getByRole('link', { name: 'Open in Models', exact: true });
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await moved.scrollIntoViewIfNeeded();
    await screenshot(page, info, `documents-search-model-moved-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
  await moved.click();
  await expect(page).toHaveURL(/\/app-v2\/settings\/models#search-model$/);
  // An old link to the row lands on it too.
  await page.goto('/app-v2/settings/documents#embedding');
  await expect(page).toHaveURL(/\/app-v2\/settings\/models#search-model$/);
  const row = page.locator('[data-setting-anchor="search-model"]');
  const model = row.getByLabel('Search model', { exact: true });
  await expect(model).toBeVisible();
  await expect(row).toContainText('Finds your memories and documents.');
  await expect(
    page.getByRole('radiogroup', { name: 'Search runs' }),
  ).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await row.scrollIntoViewIfNeeded();
    await screenshot(page, info, `models-search-model-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
  await assertNoOverflow(page);

  // Another model asks first, with what it rebuilds; Cancel keeps the saved one.
  const saved = await model.inputValue();
  const other = (
    await model
      .locator('option')
      .evaluateAll((options) =>
        options.map((option) => (option as HTMLOptionElement).value),
      )
  ).find((value) => value !== saved)!;
  await model.selectOption(other);
  const ask = page.getByRole('group', { name: 'Confirm Search model' });
  await expect(ask).toContainText(
    "Search for your 312 memories and 4 documents has to be rebuilt with the new model, on this computer. Until then they're found by their words.",
  );
  await screenshot(page, info, 'models-search-model-asks');
  await accessibility(page, info, 'models-search-model-asks');
  await ask.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(model).toHaveValue(saved);

  // Index health waits under Search index. The model isn't downloaded here, so the memory index offers
  // Download (a rebuild couldn't work without it); the document index offers Rebuild.
  await page.locator('[data-setting-anchor="search-index"] summary').click();
  await expect(
    page.getByRole('button', { name: 'download search model for memories' }),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Rebuild document index' }),
  ).toBeVisible();
});

test('the search model’s row says what stops search, and its fix opens the index (A2)', async ({
  page,
}, info) => {
  await page.route('**/api/v1/settings/snapshot', async (route) => {
    const response = await route.fetch();
    const snapshot = await response.json();
    snapshot.documents.local_runtime = { state: 'ready', detail: 'Loaded.' };
    await route.fulfill({ response, json: snapshot });
  });
  const line = 'Search model changed: rebuild 312 memories and 4 documents.';
  await page.route('**/api/v1/knowledge/search-health', (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        state: 'needs_rebuild',
        line,
        detail:
          'Built with a different search model. Rebuild to search by meaning with the current one.',
        percent: null,
        action: {
          kind: 'rebuild',
          label: 'Rebuild',
          href: '/settings/models#search-index',
        },
      },
    }),
  );
  await page.goto('/app-v2/settings/models#search-model');
  const row = page.locator('[data-setting-anchor="search-model"]');
  await expect(row).toContainText(line);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await row.scrollIntoViewIfNeeded();
    await screenshot(page, info, `models-search-health-${appearance}`);
  }
  await assertNoOverflow(page);
  await row.getByRole('link', { name: 'Rebuild', exact: true }).click();
  await expect(page).toHaveURL(/\/app-v2\/settings\/models#search-index$/);
  await expect(
    page.getByRole('button', { name: 'Rebuild memory index' }),
  ).toBeVisible();
});
