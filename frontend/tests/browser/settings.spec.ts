import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
  writeEvidence,
} from './evidence';
import { onPhoneWidth, openHomeTab, phoneSettingLink } from './phone-helpers';
import { blockFixtureServiceWorkers, composer } from './unified-helpers';
import { installDesktopFolderBridge } from './surface-helpers';
import type { Locator, Page } from '@playwright/test';
import { createHash } from 'node:crypto';

async function seed(page: Page, state: 'populated' | 'empty' | 'changed') {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated Phase 4 runner');
  const response = await page.request.post(`/__p4_fixture/catalog/${state}`, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok()).toBe(true);
}

async function expectFocusedHome(page: Page) {
  await expect(
    page.getByRole('heading', { name: 'Home', exact: true }),
  ).toBeVisible();
  // A phone has no sub-tabs (C1): Home opens on Overview's page.
  if (onPhoneWidth(page))
    await expect(page.locator('.home-view')).toHaveAttribute(
      'data-home-tab',
      'overview',
    );
  else
    await expect(
      page.getByRole('tab', { name: 'Overview', exact: true }),
    ).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('tab', { name: 'Designer' })).toHaveCount(0);
  await expect(page.getByRole('tab', { name: 'Developer' })).toHaveCount(0);
}

async function findDocumentRow(
  page: Page,
  target: { document_id: string; name: string },
  { removed = false } = {},
) {
  const search = page.getByRole('searchbox', {
    name: 'Search documents',
    exact: true,
  });
  await expect(search).toBeVisible();
  await search.fill(target.name);
  await search.press('Enter');
  // The row is the one whose own Remove button names the document (the
  // saved id is no longer shown, U59); a removed document has no Remove
  // button (S5), so its row is the one that names it.
  const remove = { name: `Remove ${target.name}`, exact: true };
  const row = page.getByRole('listitem').filter({
    has: removed
      ? page.getByText(target.name, { exact: true })
      : page.getByRole('button', remove),
  });
  await expect(row).toBeVisible();
  if (removed) await expect(row.getByRole('button', remove)).toHaveCount(0);
  return row;
}

/** On a phone a memory's detail is a full-width drawer over the toolbar. */
async function closeDetailOnPhone(page: Page, detail: Locator) {
  if ((page.viewportSize()?.width ?? 1280) >= 768) return;
  await detail
    .getByRole('button', { name: 'Close memory detail', exact: true })
    .click();
  await expect(detail).toHaveCount(0);
}

async function chooseFromMenu(scope: Locator, trigger: string, item: string) {
  await scope.getByRole('button', { name: trigger, exact: true }).click();
  await scope.page().getByRole('menuitem', { name: item, exact: true }).click();
}

async function openHomeThroughNavigation(page: Page) {
  // A phone moves between its places with the tab bar (D1); a conversation
  // hides it, and its header's ‹ goes back to a tab first.
  const tabHome = page
    .getByRole('navigation', { name: 'Main', exact: true })
    .getByRole('link', { name: 'Home', exact: true });
  const back = page.getByRole('button', { name: 'Back', exact: true });
  if (await back.isVisible()) {
    await back.click();
    await expect(tabHome).toBeVisible();
  }
  if (await tabHome.isVisible()) {
    await tabHome.click();
    await expect(page).toHaveURL(/\/app-v2\/?$/);
    await expect(
      page.getByRole('heading', { name: 'Home', exact: true }),
    ).toBeVisible();
    return;
  }
  const home = page
    .getByRole('navigation', { name: 'Workspace navigation', exact: true })
    .getByRole('link', { name: 'Home', exact: true });
  const openedCompactNavigation = !(await home.isVisible());
  if (openedCompactNavigation)
    await page
      .getByRole('button', { name: 'Toggle navigation', exact: true })
      .click();
  const navigated = page.waitForURL((url) =>
    /^\/app-v2\/?$/.test(url.pathname),
  );
  await home.focus();
  await home.press('Enter');
  await navigated;
  if (openedCompactNavigation) await expect(home).toHaveCount(0);
  else await expect(home).toHaveAttribute('aria-current', 'page');
  await expect(
    page.getByRole('heading', { name: 'Home', exact: true }),
  ).toBeVisible();
}

async function activateRoute(
  page: Page,
  trigger: Locator,
  route: { path: string; headingName: string },
) {
  const navigated = page.waitForURL((url) => url.pathname === route.path);
  await trigger.focus();
  await trigger.press('Enter');
  await navigated;
  await expect(
    page.getByRole('heading', { name: route.headingName, exact: true }),
  ).toBeVisible();
}

async function openSettingsRouteFromHome(
  page: Page,
  route: { linkName: string; path: string; headingName: string },
) {
  if ((page.viewportSize()?.width ?? 0) < 768) {
    // A phone's tab bar opens Settings on its list: a Row-Bot page is one
    // tap from it, the rest are in More settings (D1, D6). A page's name is
    // its header row (D7); Buddy's page also leads to Proactive.
    await activateRoute(
      page,
      page
        .getByRole('navigation', { name: 'Main', exact: true })
        .getByRole('link', { name: 'Settings', exact: true }),
      { path: '/app-v2/settings', headingName: 'Settings' },
    );
    await activateRoute(page, await phoneSettingLink(page, route.linkName), {
      ...route,
      headingName:
        route.headingName === 'Buddy' ? 'Buddy & Proactive' : route.headingName,
    });
    return;
  }
  const navigation = page.getByRole('navigation', {
    name: 'Workspace navigation',
    exact: true,
  });
  // Below the desktop breakpoint the sidebar is a drawer.
  if ((page.viewportSize()?.width ?? 0) >= 1024) {
    await expect(navigation).toBeVisible();
  } else {
    await page
      .getByRole('button', { name: 'Toggle navigation', exact: true })
      .click();
  }
  const settings = navigation.getByRole('link', {
    name: 'Settings',
    exact: true,
  });
  await activateRoute(page, settings, {
    path: '/app-v2/settings/models',
    headingName: 'Models',
  });

  if (route.path === '/app-v2/settings/models') return;

  if ((page.viewportSize()?.width ?? 0) < 900) {
    await page
      .getByRole('combobox', { name: 'Settings section' })
      .selectOption(route.path.split('/').at(-1)!);
    await expect(page).toHaveURL(new RegExp(`${route.path}$`));
    await expect(page.locator('.settings-pane-header h2')).toHaveText(
      route.headingName,
    );
    return;
  }

  const settingsNavigation = page.getByRole('navigation', {
    name: 'Settings sections',
  });
  await settingsNavigation
    .getByRole('searchbox', { name: 'Find a setting' })
    .fill(route.linkName);
  const routeLink = page
    .getByRole('navigation', { name: 'Settings sections' })
    .getByRole('link', {
      name: route.linkName,
      exact: true,
    });
  await activateRoute(page, routeLink, route);
}

/** Settings › Apps › Advanced (catalogs, chats and runtimes), from Home. */
async function openAppsAdvancedFromHome(page: Page) {
  await openSettingsRouteFromHome(page, {
    linkName: 'Apps',
    path: '/app-v2/settings/apps',
    headingName: 'Apps',
  });
  if (onPhoneWidth(page))
    await chooseFromMenu(
      page.locator('.settings-shell-header'),
      'More for Apps',
      'Advanced',
    );
  else await page.getByRole('link', { name: 'Advanced', exact: true }).click();
  await expect(page).toHaveURL(/\/app-v2\/settings\/apps\?view=advanced$/);
}

/** One of your apps or skills, opened from its card in the library. */
async function openInstalled(page: Page, name: string) {
  await page
    .getByRole('region', { name: /^Your (apps|skills)$/ })
    .getByRole('link', { name: new RegExp(`^${name}`) })
    .click();
  // Its page is named by its heading (an unfinished plan may open over it).
  await expect(page.getByRole('article', { name, exact: true })).toBeVisible();
}

/** Where an app's page keeps its ⋯: beside its name, which a phone shows in the header. */
const pageMenu = (page: Page, name: string) =>
  onPhoneWidth(page)
    ? page.locator('.settings-shell-header')
    : page.getByRole('article', { name, exact: true });

/** An installed item's own editor: its page's ⋯ › Advanced settings. */
async function openAdvancedSettings(page: Page, name: string) {
  await chooseFromMenu(
    pageMenu(page, name),
    `More for ${name}`,
    'Advanced settings',
  );
  await expect(page).toHaveURL(/[?&]edit=1$/);
}

/** Knowledge › Documents (C1), reached as a person does from Settings › Memory & documents. */
const KNOWLEDGE_DOCUMENTS = '/app-v2/?tab=knowledge&view=documents';

async function openDocumentsFromHome(page: Page) {
  await openSettingsRouteFromHome(page, {
    linkName: 'Memory & documents',
    path: '/app-v2/settings/knowledge',
    headingName: 'Memory & documents',
  });
  await page.getByRole('link', { name: 'Your memories and documents' }).click();
  await page
    .getByRole('radiogroup', { name: 'Knowledge view' })
    .getByRole('radio', { name: 'Documents' })
    .click();
  await expect(
    page.getByRole('region', { name: 'Document uploads', exact: true }),
  ).toBeVisible();
}

test.use({ serviceWorkers: 'allow' });

test('Owner-review Settings shell keeps every routed owner in one grouped responsive hierarchy', async ({
  context,
  page,
}, info) => {
  test.setTimeout(180_000);
  await blockFixtureServiceWorkers(context);
  await page.addInitScript(() => {
    localStorage.setItem(
      'row-bot.appearance.v1',
      JSON.stringify({
        version: 1,
        appearance: 'dark',
        accent: 'blue',
        density: 'compact',
        reduce_transparency: false,
      }),
    );
  });
  const leaves = [
    'preferences',
    'appearance',
    'buddy',
    'learning',
    'proactive',
    'models',
    'voice',
    'knowledge',
    'tracker',
    'tools',
    'skills',
    'apps',
    'system',
    'activity',
    'access',
    'updates',
    'storage',
    'data',
  ] as const;
  const labels: Record<string, string> = {
    knowledge: 'Memory & documents',
    access: 'Devices & remote access',
  };
  const label = (id: string) => labels[id] ?? id[0].toUpperCase() + id.slice(1);

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto('/app-v2/settings');
  await expect(page).toHaveURL(/\/app-v2\/settings\/models$/);
  const settingsNavigation = page.getByRole('navigation', {
    name: 'Settings sections',
  });
  const settingsHeading = page
    .getByRole('region', { name: 'Settings', exact: true })
    .locator('.settings-pane-header h2');
  // Six named groups, every page listed (no collapsed categories).
  await expect(settingsNavigation.getByRole('list')).toHaveCount(6);
  await expect(settingsNavigation.getByRole('link')).toHaveCount(leaves.length);
  for (const id of leaves) {
    await page.goto(`/app-v2/settings/${id}`);
    await expect(settingsHeading).toHaveText(label(id));
    await expect(settingsHeading).toBeVisible();
    await expect(
      settingsNavigation.getByRole('link', {
        name: label(id),
        exact: true,
      }),
    ).toHaveAttribute('aria-current', 'page');
    await assertNoOverflow(page);
    await screenshot(page, info, `settings-shell-${id}`);
    await accessibility(page, info, `settings-shell-${id}`);
  }

  // Legacy ids and moved pages land on their new page and row.
  // Accounts and channels are apps: their old links open the app, and one
  // not set up yet opens straight into its setup.
  await page.goto('/app-v2/settings/google');
  await expect(page).toHaveURL(
    /\/app-v2\/settings\/apps\/item\?id=builtin%3Aaccount%3Agoogle&edit=1$/,
  );
  await page.goto('/app-v2/settings/wiki');
  await expect(page).toHaveURL(/\/app-v2\/settings\/knowledge#wiki-vault$/);
  await page.goto('/app-v2/settings/utilities');
  await expect(page).toHaveURL(/\/app-v2\/settings\/tools#built-in-tools$/);
  await expect(
    page.getByRole('heading', { name: 'Built-in tools', exact: true }),
  ).toBeVisible();
  await page.goto('/app-v2/settings/models');
  await page.goto('/app-v2/settings/tracker');
  await page.goBack();
  await expect(page).toHaveURL(/\/app-v2\/settings\/models$/);
  await page.goForward();
  await expect(page).toHaveURL(/\/app-v2\/settings\/tracker$/);
  await page.reload();
  await expect(settingsHeading).toHaveText('Tracker');
  await expect(settingsHeading).toBeVisible();

  // A phone's page is one header row with its way back to the list, and
  // no second search (D6, D7).
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/app-v2/settings/models');
  await expect(settingsNavigation).toHaveCount(0);
  await expect(
    page.getByRole('searchbox', { name: 'Find a setting' }),
  ).toHaveCount(0);
  const back = page.getByRole('link', { name: 'Back to Settings' });
  expect((await back.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  await back.click();
  await expect(page).toHaveURL(/\/app-v2\/settings$/);
  await (await phoneSettingLink(page, 'Memory & documents')).click();
  await expect(page).toHaveURL(/\/app-v2\/settings\/knowledge$/);
  const phoneHeading = page.getByRole('heading', { level: 1 });
  await expect(phoneHeading).toHaveText('Memory & documents');
  await expect(phoneHeading).toBeFocused();
  await assertNoOverflow(page);
  await screenshot(page, info, 'settings-shell-narrow-knowledge');
  await accessibility(page, info, 'settings-shell-narrow-knowledge');

  await page.goto('/app-v2/tasks');
  await expect(page).toHaveURL(/\/app-v2\/?\?tab=workflows$/);
  // A phone's Workflows is its own tab (D1).
  await expect(
    page
      .getByRole('navigation', { name: 'Main' })
      .getByRole('link', { name: 'Workflows', exact: true }),
  ).toHaveAttribute('aria-current', 'page');
});

test('Owner-review phone Settings reach representative owners from one list of pages', async ({
  context,
  page,
}, info) => {
  test.setTimeout(90_000);
  await blockFixtureServiceWorkers(context);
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
  // A phone opens Settings on its list of pages, and each page goes back
  // to it (D6).
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/app-v2/settings');
  const settings = page.getByRole('region', {
    name: 'Settings',
    exact: true,
  });
  // Its name is the header row (D7); Preferences is in More settings, and
  // goes back there.
  const heading = settings.getByRole('heading', { level: 1 });
  for (const [id, label] of [
    ['models', 'Models'],
    ['knowledge', 'Memory & documents'],
    ['apps', 'Apps'],
    ['preferences', 'Preferences'],
  ] as const) {
    const link = await phoneSettingLink(page, label);
    expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await link.click();
    await expect(page).toHaveURL(new RegExp(`/app-v2/settings/${id}$`));
    await expect(heading).toHaveText(label);
    await assertNoOverflow(page);
    await screenshot(page, info, `settings-shell-phone-${id}`);
    await accessibility(page, info, `settings-shell-phone-${id}`);
    const more = id === 'preferences';
    await page
      .getByRole('link', {
        name: more ? 'Back to More settings' : 'Back to Settings',
      })
      .click();
    if (more)
      await page.getByRole('link', { name: 'Back to Settings' }).click();
    await expect(page).toHaveURL(/\/app-v2\/settings$/);
  }
});

test('Devices on a phone keep “This device” and its last-seen line readable beside Sign out (W11)', async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 375, height: 812 });
  // The fixture signs this browser in without a device record: list one, as
  // the real server does for a paired browser.
  const now = new Date().toISOString();
  await page.route('**/api/access/devices', (route) =>
    route.fulfill({
      json: {
        devices: [
          {
            id: 'device-w11',
            display_name: 'RUT Playwright',
            created_at: now,
            last_seen_at: now,
            revoked_at: null,
            user_agent: null,
            paired_from: null,
            access_route: null,
            last_address: '127.0.0.1',
            current: true,
            sessions: [],
          },
        ],
      },
    }),
  );
  await page.goto('/app-v2/settings/access');
  const devices = page.getByRole('list', { name: 'Your devices' });
  const row = devices.getByRole('listitem').first();
  await expect(row.getByText('This device')).toBeVisible();
  await expect(row.getByRole('button', { name: /^Sign out / })).toBeVisible();
  // Nothing in the row is cut short: the badge keeps its words, the meta wraps.
  const clipped = await row.evaluate((item) =>
    [
      ...item.querySelectorAll<HTMLElement>(
        '.status-indicator-label, .entity-row-title',
      ),
    ]
      .filter((element) => element.scrollWidth > element.clientWidth + 1)
      .map((element) => element.textContent),
  );
  expect(clipped).toEqual([]);
  await assertNoOverflow(page);
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await row.scrollIntoViewIfNeeded();
    await screenshot(page, testInfo, `devices-phone-${scheme}`);
  }
  await page.emulateMedia({ colorScheme: null });
});

test('Channels Plugins and Skills keep reviewed local settings through the real owners', async ({
  page,
}, info) => {
  test.setTimeout(180_000);
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  const setup = await page.request.post('/__p4_fixture/capability-settings', {
    headers,
  });
  expect(setup.ok()).toBe(true);

  // A channel is an app's built-in way to connect: its own settings, scoped to it.
  await page.goto(
    '/app-v2/settings/apps/item?id=builtin%3Achannel%3Ap4_control&edit=1',
  );
  const channels = page.getByRole('region', {
    name: 'Channels',
    exact: true,
  });
  // Non-destructive saves are reviewed by
  // the server and applied in one step (destructive actions still confirm).
  const channel = channels.getByRole('group', {
    name: 'Synthetic local channel channel',
    exact: true,
  });
  await expect(channel).toBeVisible();
  // Scoped to this one channel, its settings are open already.
  await expect(channel).toHaveJSProperty('open', true);
  // One Connect saves what was entered, then starts it once it can (audit #3).
  await channel.getByLabel(/^Local label/).fill('browser-local');
  await channel
    .getByRole('button', {
      name: 'Connect Synthetic local channel',
      exact: true,
    })
    .click();
  // The label is saved; the fixture's synthetic adapter can't start, and says so.
  await expect(
    channels.getByText(
      'The adapter reported that it did not start. Review its configuration.',
      { exact: true },
    ),
  ).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `channels-saved-${appearance}`);
    await accessibility(page, info, `channels-saved-${appearance}`);
  }

  // A package's saved configuration is its advanced settings, opened from its
  // page under Your apps.
  await page.goto('/app-v2/settings/apps');
  await openInstalled(page, 'Synthetic settings plugin');
  await openAdvancedSettings(page, 'Synthetic settings plugin');
  const plugins = page.getByRole('region', {
    name: 'Plugin Center',
    exact: true,
  });
  const region = plugins.getByRole('combobox', {
    name: /^Region(?: |$)/,
  });
  await expect(region).toBeEnabled();
  await region.selectOption({ label: 'isolated' });
  await plugins
    .getByRole('button', { name: 'Save configuration', exact: true })
    .click();
  await expect(plugins.getByText(/^Plugin change completed\./)).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `plugins-saved-${appearance}`);
    await accessibility(page, info, `plugins-saved-${appearance}`);
  }

  // A skill's availability is in its advanced settings, from its page under
  // Your skills.
  await page.goto('/app-v2/settings/skills');
  await openInstalled(page, 'Synthetic browser skill');
  await openAdvancedSettings(page, 'Synthetic browser skill');
  const skills = page.getByRole('region', {
    name: 'Skills settings',
    exact: true,
  });
  const available = skills.getByRole('switch', {
    name: 'Available in chats',
    exact: true,
  });
  await expect(available).toBeChecked();
  // The switch applies through the server, so its state changes after the
  // saved outcome rather than on the click itself.
  await expect(available).toBeEnabled();
  await available.click();
  await expect(
    skills.getByText('Skill change saved.', { exact: true }),
  ).toBeVisible();
  await expect(available).not.toBeChecked();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `skills-saved-${appearance}`);
    await accessibility(page, info, `skills-saved-${appearance}`);
  }

  const state = await page.request
    .get('/__p4_fixture/capability-settings', { headers })
    .then(async (response) => response.json());
  expect(state).toEqual({
    channel_label: 'browser-local',
    plugin_region: 'isolated',
    skill_available: false,
  });
  await writeEvidence(info, 'capability-settings-result.json', {
    channels_reviewed: true,
    plugin_configuration_reviewed: true,
    skill_preference_reviewed: true,
    provider_calls: 0,
    channel_deliveries: 0,
  });
});

test('Wiki uses an authorized vault and imports only the explicitly reviewed external version', async ({
  page,
}, info) => {
  test.skip(
    page.viewportSize()!.width < 768,
    'The vault is a folder on the computer, chosen there (C3); a phone says so.',
  );
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  // The vault is picked in the desktop window (B280): a stand-in bridge
  // "chooses" the fixture's synthetic vault folder.
  await installDesktopFolderBridge(page);
  await page.goto('/app-v2/');
  await openSettingsRouteFromHome(page, {
    linkName: 'Memory & documents',
    path: '/app-v2/settings/knowledge',
    headingName: 'Memory & documents',
  });
  const wiki = page.getByRole('region', {
    name: 'Markdown copy (Obsidian)',
    exact: true,
  });
  // Nothing is asked for yet: the folder row's status line says how the saved
  // folder stands (off here, or on after another of these tests).
  await expect(
    wiki.getByText(
      /^(Off\. Row-Bot writes nothing here|No edits waiting|\d+ (edit|needs? review))/,
    ),
  ).toBeVisible();
  await wiki.getByRole('button', { name: /^(Choose|Change)…$/ }).click();
  await expect(wiki.getByText(/Folder chosen/)).toBeVisible();
  const enabled = wiki.getByRole('switch', { name: 'Keep a Markdown copy' });
  if (!(await enabled.isChecked())) await enabled.check();
  // "Use selected vault" is reviewed by the server and applied in one step.
  await wiki
    .getByRole('button', { name: 'Use selected vault', exact: true })
    .click();
  await expect(wiki.getByText(/^Finished: /)).toBeVisible();
  const setup = await page.request.post('/__p4_fixture/wiki', { headers });
  expect(setup.ok()).toBe(true);
  const created = await setup.json();
  // Check sync sits in the folder's ⋯ menu.
  await wiki.getByRole('button', { name: 'More vault actions' }).click();
  await page.getByRole('menuitem', { name: /Check vault sync/ }).click();
  await expect(wiki.getByText(created.title, { exact: true })).toBeVisible();
  await expect(wiki.getByText('edited', { exact: true })).toBeVisible();
  // Inspect both versions before importing the external edit. Plain edits
  // import after the server review; only conflicts need a confirmation.
  await wiki
    .getByRole('button', { name: `Open ${created.title}`, exact: true })
    .click();
  await expect(
    wiki.getByLabel(`Database version: ${created.title}`),
  ).toContainText('saved database description');
  await expect(
    wiki.getByLabel(`Vault version: ${created.title}`),
  ).toContainText('externally edited vault description');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `wiki-versions-${appearance}`);
    await accessibility(page, info, `wiki-versions-${appearance}`);
  }
  await wiki
    .getByRole('button', {
      name: `Import edit: ${created.title}`,
      exact: true,
    })
    .click();
  await expect(wiki.getByText(/^Finished: 1 completed/)).toBeVisible();
  const state = await page.request
    .get('/__p4_fixture/wiki', { headers })
    .then(async (response) => response.json());
  expect(state).toEqual({
    entity_id: created.entity_id,
    description:
      'The externally edited vault description is reviewed before database import.',
  });
  await writeEvidence(info, 'wiki-result.json', {
    authorized_folder: true,
    passive_open: true,
    reviewed_import: true,
    path_disclosed: false,
  });
});

test('A chat file is kept in Knowledge from its tile, only searchable, and its page opens', async ({
  page,
}, info) => {
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  const setup = await page.request.post('/__p4_fixture/document-processing', {
    headers,
  });
  expect(setup.ok()).toBe(true);
  const { conversation_id } = await setup.json();
  await page.goto(`/app-v2/conversations/${conversation_id}`);
  const name = `Boiler manual ${info.project.name} ${info.repeatEachIndex}.${info.retry}.txt`;
  const chooser = page.waitForEvent('filechooser');
  await page.getByRole('button', { name: 'Add files and more' }).click();
  await page.getByRole('menuitem', { name: /^(Attach file|Files)$/ }).click();
  await (
    await chooser
  ).setFiles({
    name,
    mimeType: 'text/plain',
    buffer: Buffer.from(`The boiler resets with the red button. ${name}`),
  });
  const tile = page.locator('.attachment-tile').filter({
    has: page.getByRole('button', { name: `Preview ${name}`, exact: true }),
  });
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `keep-in-knowledge-at-rest-${appearance}`);
  }
  await tile.hover();
  const keep = tile.getByRole('button', {
    name: `Keep ${name} in Knowledge`,
    exact: true,
  });
  // A press meant for Keep never lands on Remove, which overhangs the corner.
  const [keepBox, removeBox] = await Promise.all([
    keep.boundingBox(),
    tile
      .getByRole('button', { name: `Remove ${name}`, exact: true })
      .boundingBox(),
  ]);
  expect(keepBox!.x + keepBox!.width).toBeLessThanOrEqual(removeBox!.x + 0.5);
  await keep.click();
  const dialog = page.getByRole('dialog', {
    name: `Keep ${name} in Knowledge?`,
    exact: true,
  });
  await expect(dialog).toContainText('About 3 reads with gpt-4o in the cloud.');
  await expect(dialog).toContainText(
    'Either way, its text goes to OpenAI to make it searchable.',
  );
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `keep-in-knowledge-${appearance}`);
    await accessibility(page, info, `keep-in-knowledge-${appearance}`);
  }
  // Looking, then Cancel, keeps nothing.
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(dialog).toHaveCount(0);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await tile.hover();
    await screenshot(page, info, `keep-in-knowledge-tile-${appearance}`);
  }
  await keep.click();
  const kept = page.waitForResponse(
    (response) =>
      response.url().endsWith('/documents/keep/commands') &&
      response.request().method() === 'POST',
  );
  await dialog
    .getByRole('button', { name: 'Only make it searchable', exact: true })
    .click();
  const receipt = await (await kept).json();
  expect(receipt).toMatchObject({
    status: 'completed',
    processing: 'admitted',
  });
  await expect(dialog.getByRole('status')).toContainText(
    'Row-Bot is making it searchable.',
  );
  const run = await page.request.post(
    `/__p4_fixture/document-processing/${receipt.batch_id}/run`,
    { headers },
  );
  // Its text was indexed, and the chat model was never called.
  expect(await run.json()).toMatchObject({ jobs: ['completed'], chats: 0 });
  await dialog
    .getByRole('link', { name: 'Open it in Knowledge', exact: true })
    .click();
  const documentPage = page.getByRole('region', { name, exact: true });
  await expect(documentPage).toContainText('Searchable');
  await expect(documentPage).not.toContainText('Read in full');
});

test('Document processing reviews the selected conversation and runs the admitted canonical worker', async ({
  page,
}, info) => {
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  const setup = await page.request.post('/__p4_fixture/document-processing', {
    headers,
  });
  expect(setup.ok(), await setup.text()).toBe(true);
  const { conversation_id, pending_knowledge_embeddings, person_saved } =
    await setup.json();
  expect(Number.isSafeInteger(pending_knowledge_embeddings)).toBe(true);
  expect(pending_knowledge_embeddings).toBeGreaterThanOrEqual(0);
  const opened = page.waitForResponse((response) =>
    response.url().endsWith(`/conversations/${conversation_id}/open`),
  );
  await page.goto(`/app-v2/conversations/${conversation_id}`);
  expect((await opened).ok()).toBe(true);
  await expect(
    page.getByRole('heading', {
      name: 'Synthetic processing conversation',
      exact: true,
    }),
  ).toBeVisible();
  await openHomeThroughNavigation(page);
  await openDocumentsFromHome(page);
  const upload = page.getByRole('region', {
    name: 'Document uploads',
    exact: true,
  });
  // A file of its own for each attempt: the same bytes again are a duplicate.
  const label = `${info.project.name} ${info.repeatEachIndex}.${info.retry}`;
  await upload.getByLabel('Choose documents', { exact: true }).setInputFiles({
    name: `Reviewed ${label}.txt`,
    mimeType: 'text/plain',
    buffer: Buffer.from(
      `Synthetic reviewed source bytes for the canonical document processing pipeline: ${label}.`,
    ),
  });
  // Uploads are reviewed by the server and staged paused in one step; "Add
  // and read" then opens the new batch's processing review (F26).
  const uploaded = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v1/documents/uploads/commands') &&
      response.request().method() === 'POST',
  );
  await upload
    .getByRole('button', { name: 'Add and read', exact: true })
    .click();
  const uploadResponse = await uploaded;
  expect(uploadResponse.ok()).toBe(true);
  const { batch_id } = await uploadResponse.json();
  const fileName = `Reviewed ${label}.txt`;
  const processing = page.getByRole('region', {
    name: 'Document processing',
    exact: true,
  });
  // Lines read in words (the batch by its file); the exact id stays in its
  // title.
  await expect(processing.locator(`p[title="${batch_id}"]`)).toHaveText(
    `Documents: ${fileName}`,
  );
  // Where the content goes shows before anything starts.
  await expect(
    processing.getByText(/Reading them sends their content to OpenAI\./),
  ).toBeVisible();
  // Selecting a batch never starts provider work on its own.
  expect(
    await (
      await page.request.get('/__p4_fixture/document-processing', { headers })
    ).json(),
  ).toEqual({ embeddings: 0, source_embeddings: 0, chats: 0, starts: 0 });
  await openHomeThroughNavigation(page);
  await openDocumentsFromHome(page);
  // Settings processes on its own: the chat opened last plays no part.
  await expect(processing.getByText(/^Conversation:/)).toHaveCount(0);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `document-processing-selected-${appearance}`);
    await accessibility(
      page,
      info,
      `document-processing-selected-${appearance}`,
    );
  }
  const admitted = page.waitForResponse(
    (response) =>
      response
        .url()
        .endsWith(
          '/conversations/settings_documents/documents/processing/commands',
        ) && response.request().method() === 'POST',
  );
  await processing
    .getByRole('button', { name: 'Start reading', exact: true })
    .click();
  const admissionResponse = await admitted;
  expect(admissionResponse.ok()).toBe(true);
  expect((await admissionResponse.json()).processing).toBe('admitted');
  // The reviewed providers stay disclosed with the admitted command.
  await expect(
    processing.getByText(/^Chat model: .* · OpenAI · /),
  ).toBeVisible();
  await expect(processing.getByRole('status')).toContainText(
    'Processing started.',
  );
  await processing
    .getByRole('button', {
      name: 'Check processing',
      exact: true,
    })
    .click();
  await expect(processing.getByRole('status')).toContainText(
    'Processing started.',
  );
  const run = await page.request.post(
    `/__p4_fixture/document-processing/${batch_id}/run`,
    { headers },
  );
  expect(run.ok()).toBe(true);
  const result = await run.json();
  expect(result).toMatchObject({
    status: 'completed',
    jobs: ['completed'],
    source_embeddings: 1,
    chats: 3,
    starts: 1,
  });
  expect(result.embedding_inputs).toHaveLength(result.embeddings);
  expect(
    result.embedding_inputs.filter((value: string) =>
      value.startsWith('Synthetic reviewed source bytes'),
    ),
  ).toHaveLength(1);
  expect(
    result.embedding_inputs.filter((value: string) =>
      value.startsWith(`media | Reviewed ${label}`),
    ),
  ).toHaveLength(1);
  // The canonical worker embeds the source body and media metadata, saves and
  // embeds the newly extracted knowledge, then drains the pending projections
  // captured before admission. The person entity is new unless an earlier run
  // or spec in this server saved it: then it is one of those pending already.
  expect(result.embeddings).toBe(
    pending_knowledge_embeddings + 2 + (person_saved ? 0 : 1),
  );
  // Every saved memory is in the index afterwards.
  expect(result.not_searchable).toEqual([]);
  // The queue reads the finished batch (it polls while one runs).
  await page
    .getByRole('button', { name: 'Refresh queue', exact: true })
    .click();
  // A finished upload folds away under Finished (C1); its row states the
  // batch status in words beside its actions.
  await page.getByText(/^Finished · \d+$/).click();
  await expect(
    page
      .locator('.document-batch-row')
      .filter({
        has: page.getByRole('button', {
          name: `Show files in ${fileName}`,
          exact: true,
        }),
      })
      .getByText('Completed', { exact: true }),
  ).toBeVisible();
  // Nothing is left to start or to check: the panel is gone (U87).
  await expect(processing).toHaveCount(0);
  expect(
    await (
      await page.request.get('/__p4_fixture/document-processing', { headers })
    ).json(),
  ).toEqual({
    embeddings: result.embeddings,
    source_embeddings: 1,
    chats: 3,
    starts: 1,
  });
  await writeEvidence(info, 'document-processing-result.json', {
    result,
    original_receipt_no_repeat: true,
    retained_conversation_review: true,
  });
});

test('A citation opens the document at the words it names', async ({
  page,
}, info) => {
  const seeded = await page.request.post('/__p4_fixture/document-cited', {
    headers: {
      'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
      Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
    },
  });
  expect(seeded.ok()).toBe(true);
  const { document_id, name } = await seeded.json();
  await page.goto(
    `/app-v2/?tab=knowledge&view=documents&doc=${document_id}&page=2`,
  );
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
  const cited = page.getByRole('region', { name: 'Page 2', exact: true });
  await expect(cited).toContainText('The rent is 1,200 a month');
  await expect(cited).not.toContainText('Repairs');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `document-cited-page-${appearance}`);
    await accessibility(page, info, `document-cited-page-${appearance}`);
  }
  // A page that can't be read just now is never said to be missing, and page 2's words don't stand under it.
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature:
        'Failed to load resource: the server responded with a status of 503 (Service Unavailable)',
      count: 1,
      owner: 'documents',
      fixture: 'passage read answered with a 503',
    }),
  });
  const reads = `**/api/v1/knowledge/documents/${document_id}/passage?*`;
  await page.route(reads, (route) =>
    route.fulfill({ status: 503, json: { code: 'dependency_unavailable' } }),
  );
  await page.goto(
    `/app-v2/?tab=knowledge&view=documents&doc=${document_id}&page=1`,
  );
  const unread = page.getByRole('region', { name: 'Page 1', exact: true });
  await expect(unread.getByRole('alert')).toHaveText(
    "Row-Bot couldn't read page 1 right now.",
  );
  await expect(unread).not.toContainText('The rent is');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `document-cited-unread-${appearance}`);
    await accessibility(page, info, `document-cited-unread-${appearance}`);
  }
  await page.unroute(reads);
  await unread.getByRole('button', { name: 'Try again' }).click();
  await expect(unread.locator('.document-page-passage')).toBeVisible();
});

test('A chat is pointed at a document from + and @, and its chip lets go', async ({
  page,
}, info) => {
  test.setTimeout(120_000);
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  const processing = await page.request.post(
    '/__p4_fixture/document-processing',
    { headers },
  );
  expect(processing.ok()).toBe(true);
  const { conversation_id } = await processing.json();
  const seed = async () => {
    const seeded = await page.request.post('/__p4_fixture/document-removal', {
      headers,
    });
    expect(seeded.ok()).toBe(true);
    return seeded.json();
  };
  const target = await seed();
  const other = await seed();
  await page.goto(`/app-v2/conversations/${conversation_id}`);
  // A phone's + has a row for it; elsewhere it is one of the resources.
  const phoneRow = page.getByRole('menuitem', {
    name: /^Ask about a document/,
  });
  const addResource = page.getByRole('menuitem', {
    name: 'Add resource…',
    exact: true,
  });
  const dialog = page.getByRole('dialog', { name: 'Add resource' });
  const openPicker = async () => {
    await page.getByRole('button', { name: 'Add files and more' }).click();
    await expect(phoneRow.or(addResource)).toBeVisible();
    if (await phoneRow.isVisible()) await phoneRow.click();
    else {
      await addResource.click();
      await dialog
        .getByRole('radio', { name: 'Document', exact: true })
        .click();
    }
  };
  await openPicker();
  await dialog.getByLabel('Find a document').fill(target.name);
  const choice = dialog.getByRole('checkbox', {
    name: target.name,
    exact: true,
  });
  await choice.check();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `chat-document-pick-${appearance}`);
    await accessibility(page, info, `chat-document-pick-${appearance}`);
  }
  await dialog.getByRole('button', { name: 'Add 1', exact: true }).click();
  await expect(dialog).toHaveCount(0);
  const letGo = page.getByRole('button', {
    name: `Stop asking about ${target.name}`,
    exact: true,
  });
  await expect(letGo).toBeVisible();
  // Saved on the chat: it is there after a reload.
  await page.reload();
  await expect(letGo).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `chat-document-chip-${appearance}`);
    await accessibility(page, info, `chat-document-chip-${appearance}`);
  }
  await letGo.click();
  await expect(letGo).toHaveCount(0);
  // "@" and part of its name.
  const box = composer(page);
  await box.fill(`@${target.name.split(' ')[0]}`);
  const option = page
    .getByRole('listbox', { name: 'Mentions' })
    .getByRole('option', { name: new RegExp(target.name) });
  await expect(option).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `chat-document-mention-${appearance}`);
  }
  await option.click();
  await expect(letGo).toBeVisible();
  await expect(box).toHaveValue('');
  // At its limit (one here, instead of 20) the picker says so and takes no more ticks, and "@" says the same.
  await page.route(
    `**/api/v1/conversations/${conversation_id}/documents`,
    async (route) => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        json: { ...(await response.json()), limit: 1 },
      });
    },
  );
  await page.reload();
  await expect(letGo).toBeVisible();
  await openPicker();
  const words = 'A chat can be about up to 1 documents.';
  await expect(dialog.getByText(words)).toBeVisible();
  await expect(
    dialog.getByRole('checkbox', { name: other.name, exact: true }),
  ).toBeDisabled();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `chat-document-limit-${appearance}`);
    await accessibility(page, info, `chat-document-limit-${appearance}`);
  }
  await page.keyboard.press('Escape');
  await expect(dialog).toHaveCount(0);
  // The focus comes back just after the dialog has gone: typing before that lost it again, and the list with it.
  await expect(
    page.getByRole('button', { name: 'Add files and more' }),
  ).toBeFocused();
  await box.fill(`@${other.name.split(' ')[0]}`);
  await page
    .getByRole('listbox', { name: 'Mentions' })
    .getByRole('option', { name: new RegExp(other.name) })
    .click();
  await expect(page.getByText(words)).toBeVisible();
  await screenshot(page, info, 'chat-document-limit-mention');
});

test('Document upload retains selected files and stages exact streamed bytes paused without processing', async ({
  page,
}, info) => {
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  await page.goto(KNOWLEDGE_DOCUMENTS);
  const upload = page.getByRole('region', {
    name: 'Document uploads',
    exact: true,
  });
  const files = [
    {
      name: `Synthetic ${info.project.name}.txt`,
      mimeType: 'text/plain',
      buffer: Buffer.from('Synthetic UTF-8 café document'),
    },
    {
      name: `Synthetic bounded ${info.project.name}.md`,
      mimeType: 'text/markdown',
      buffer: Buffer.alloc(2 * 1024 * 1024 + 17, 65),
    },
  ];
  await upload
    .getByLabel('Choose documents', { exact: true })
    .setInputFiles(files);
  // The selection is retained by its owner across navigation, each file with
  // its size as attachments show it (B328).
  await openHomeThroughNavigation(page);
  await openDocumentsFromHome(page);
  const selected = upload.getByRole('list', {
    name: 'Selected documents',
    exact: true,
  });
  await expect(
    selected.getByText(`${files[0].name} · 30 B`, { exact: true }),
  ).toBeVisible();
  await expect(
    selected.getByText(`${files[1].name} · 2.0 MB`, { exact: true }),
  ).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `document-upload-selected-${appearance}`);
    await accessibility(page, info, `document-upload-selected-${appearance}`);
  }
  const completed = page.waitForResponse(
    (response) =>
      response.url().endsWith('/api/v1/documents/uploads/commands') &&
      response.request().method() === 'POST',
  );
  // "Add only" stages the files paused; nothing is processed.
  await upload.getByRole('button', { name: 'Add only', exact: true }).click();
  const response = await completed;
  expect(response.ok()).toBe(true);
  const receipt = await response.json();
  expect(receipt.status).toBe('completed');
  await expect(upload.getByRole('status')).toContainText(
    '2 documents added. They wait until you start reading them.',
  );
  const stored = await page.request.get(
    `/__p4_fixture/document-upload/${receipt.batch_id}`,
    { headers },
  );
  expect(stored.ok()).toBe(true);
  const state = await stored.json();
  expect(state.paused).toBe(true);
  expect(state.files).toEqual(
    files.map((file) => ({
      name: file.name,
      size_bytes: file.buffer.length,
      sha256: createHash('sha256').update(file.buffer).digest('hex'),
      record_matches: true,
      status: 'queued',
    })),
  );
  // The new upload reads as its files, never as its id.
  await expect(
    page.getByRole('button', {
      name: `Show files in ${files[0].name} and 1 more`,
      exact: true,
    }),
  ).toBeVisible();
});

test('Document queue reviews pause resume cancellation and clearing while preserving source bytes', async ({
  page,
}, info) => {
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  const response = await page.request.post('/__p4_fixture/document-queue', {
    headers,
  });
  expect(response.ok()).toBe(true);
  // The fixture's batch holds one file, so the row reads as its name.
  expect(await response.json()).toHaveProperty('batch_id');
  const saved = async () => {
    const response = await page.request.get('/__p4_fixture/document-queue', {
      headers,
    });
    expect(response.ok()).toBe(true);
    return response.json();
  };
  await page.goto(KNOWLEDGE_DOCUMENTS);
  const queue = page.getByRole('region', {
    name: 'Document ingestion queue',
    exact: true,
  });
  const batch = queue
    .locator('div')
    .filter({
      has: page.getByRole('button', {
        name: 'Show files in Synthetic queue.txt',
        exact: true,
      }),
    })
    .first();
  const status = queue.getByRole('status');
  // Pause and resume are reviewed by the server and applied in one step.
  await batch.getByRole('button', { name: 'Pause', exact: true }).click();
  await expect(status).toHaveText('Paused.');
  expect((await saved()).paused).toBe(true);
  await queue
    .getByRole('button', { name: 'Refresh queue', exact: true })
    .click();
  await batch.getByRole('button', { name: 'Resume', exact: true }).click();
  await expect(status).toHaveText('Resumed.');
  expect((await saved()).paused).toBe(false);
  await queue
    .getByRole('button', { name: 'Refresh queue', exact: true })
    .click();
  // Cancellation still requires an explicit confirmation, retained across
  // navigation, before anything changes.
  await batch
    .getByRole('button', { name: 'Cancel remaining', exact: true })
    .click();
  const confirmation = queue.getByRole('group', {
    name: 'Confirm document queue action',
    exact: true,
  });
  await expect(confirmation).toContainText('Cancel the rest of this batch?');
  expect((await saved()).status).not.toBe('cancelled');
  await openHomeThroughNavigation(page);
  await openDocumentsFromHome(page);
  await expect(confirmation).toContainText('Cancel the rest of this batch?');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `document-queue-review-${appearance}`);
    await accessibility(page, info, `document-queue-review-${appearance}`);
  }
  await confirmation
    .getByRole('button', { name: 'Cancel the rest', exact: true })
    .click();
  await expect(status).toHaveText('Cancelled.');
  expect((await saved()).status).toBe('cancelled');
  await queue
    .getByRole('button', { name: 'Refresh queue', exact: true })
    .click();
  // A finished upload waits under Finished (C1), where it can be cleared.
  await expect(queue.getByText('Nothing being added')).toHaveCount(0);
  await queue.getByText(/^Finished · \d+$/).click();
  await queue.getByLabel('Select Synthetic queue.txt', { exact: true }).check();
  await queue
    .getByRole('button', { name: 'Clear selected finished', exact: true })
    .click();
  await confirmation
    .getByRole('button', { name: 'Confirm clear selected', exact: true })
    .click();
  // The queue says nothing once it is empty, so when this was its only upload
  // the sentence leaves with it: the upload itself is gone either way.
  await expect(queue.getByText('Synthetic queue.txt')).toHaveCount(0);
  expect(await saved()).toEqual({
    status: null,
    paused: null,
    source_retained: true,
  });
});

test('Managed runtimes install the reviewed exact archive with one Install and keep their state across routes', async ({
  page,
}, info) => {
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  const setup = await page.request.post('/__p4_fixture/runtime-installation', {
    headers,
  });
  expect(setup.ok()).toBe(true);
  const saved = async () => {
    const response = await page.request.get(
      '/__p4_fixture/runtime-installation',
      { headers },
    );
    expect(response.ok()).toBe(true);
    return response.json();
  };
  await page.goto('/app-v2/settings/apps?view=advanced');
  // Runtimes are one status row under Apps › Advanced › On this computer.
  const runtime = page.getByRole('group', {
    name: 'Node.js runtime',
    exact: true,
  });
  await expect(
    runtime.getByText('Not installed', { exact: true }),
  ).toBeVisible();
  expect((await saved()).calls).toEqual([]);
  // One Install: the server reviews the metadata resolution and then the
  // pinned archive, and the row follows it until it is installed.
  await runtime
    .getByRole('button', { name: 'Install Node.js', exact: true })
    .click();
  await expect(
    runtime.getByText('Installed v1.2.3', { exact: true }),
  ).toBeVisible();
  expect(await saved()).toEqual({
    calls: ['resolve', 'download'],
    installed: true,
    synthetic_bytes: true,
  });
  await openHomeThroughNavigation(page);
  await openAppsAdvancedFromHome(page);
  // The installed state is read again, not repeated, after navigation.
  await expect(
    runtime.getByText('Installed v1.2.3', { exact: true }),
  ).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(
      page,
      info,
      `runtime-installation-installed-${appearance}`,
    );
    await accessibility(
      page,
      info,
      `runtime-installation-installed-${appearance}`,
    );
  }
  await page
    .getByRole('button', { name: 'More runtime actions', exact: true })
    .click();
  await page
    .getByRole('menuitem', { name: 'Check again', exact: true })
    .click();
  expect((await saved()).calls).toEqual(['resolve', 'download']);
});

/** Home › Knowledge as a list (the graph needs WebGL), then one memory. */
async function openKnowledgeMemory(page: Page, subject: string) {
  await page.getByRole('radio', { name: 'List', exact: true }).click();
  await page
    .getByRole('table', { name: 'Knowledge entities', exact: true })
    .getByRole('button', { name: subject, exact: true })
    .click();
  const inspector = page.getByRole('dialog', { name: subject, exact: true });
  await expect(inspector).toBeVisible();
  return inspector;
}

// B264: memories are browsed and edited in Knowledge; Settings keeps
// the settings and leads there.
test('Knowledge adds memory, searches the library, retains editor drafts, and confirms lifecycle changes', async ({
  page,
}, info) => {
  test.skip(
    page.viewportSize()!.width < 768,
    'A phone lists memories to open, edit and delete (B4, D12 A); the inspector, relations, filters and bulk actions are on the computer.',
  );
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  expect(
    (
      await page.request.post('/__p4_fixture/knowledge/populated', { headers })
    ).ok(),
  ).toBe(true);
  await page.goto('/app-v2/settings/knowledge');
  await expect(page.getByRole('searchbox')).toHaveCount(0);
  await page.getByRole('link', { name: 'Your memories and documents' }).click();
  // `/?tab=knowledge` under the /app-v2 base: with or without its slash.
  await expect(page).toHaveURL(/\/app-v2\/?\?tab=knowledge$/);
  // Phase 13: + Add › Memory opens a blank editor (closing it keeps nothing).
  await page.getByRole('button', { name: 'Add', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Memory', exact: true }).click();
  const adding = page.getByRole('dialog', { name: 'Add memory', exact: true });
  await expect(adding.getByRole('textbox', { name: 'Subject' })).toHaveValue(
    '',
  );
  await page.keyboard.press('Escape');
  await expect(adding).toHaveCount(0);
  // Search reads the whole saved library, not only the memories in the map.
  const searched = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.pathname.endsWith('/knowledge/entities') &&
      url.searchParams.get('query') === 'Phase 4 knowledge 002'
    );
  });
  await page
    .getByRole('combobox', {
      name: 'Search memories and documents',
      exact: true,
    })
    .fill('Phase 4 knowledge 002');
  expect((await searched).ok()).toBe(true);
  await page
    .getByRole('listbox', { name: 'Matches', exact: true })
    .getByRole('option', { name: /^Phase 4 knowledge 002/ })
    .click();
  let inspector = page.getByRole('dialog', {
    name: 'Phase 4 knowledge 002',
    exact: true,
  });
  await inspector
    .getByRole('button', { name: 'Edit memory', exact: true })
    .click();
  const dialog = page.getByRole('dialog', { name: 'Edit memory' });
  const editor = dialog;
  await expect(dialog).toBeVisible();
  await editor
    .getByRole('textbox', { name: 'Description', exact: true })
    .fill('Synthetic retained modal draft');
  // Close without saving: the owner retains the unsaved draft.
  await dialog.getByRole('button', { name: 'Close knowledge editor' }).click();
  await expect(dialog).toHaveCount(0);
  await openSettingsRouteFromHome(page, {
    linkName: 'Memory & documents',
    path: '/app-v2/settings/knowledge',
    headingName: 'Memory & documents',
  });
  await page.getByRole('link', { name: 'Your memories and documents' }).click();
  inspector = await openKnowledgeMemory(page, 'Phase 4 knowledge 002');
  await inspector
    .getByRole('button', { name: 'Edit memory', exact: true })
    .click();
  await expect(dialog).toBeVisible();
  await expect(
    editor.getByRole('textbox', { name: 'Description', exact: true }),
  ).toHaveValue('Synthetic retained modal draft');
  // Saving is reviewed by the server and applied in one step.
  await editor.getByRole('button', { name: 'Save', exact: true }).click();
  // Saved: the window closes and a notice says so.
  await expect(dialog).toHaveCount(0);
  await expect(
    page.getByText('Phase 4 knowledge 002 saved.', { exact: true }),
  ).toBeVisible();
  // The memory's detail shows what was saved.
  await expect(
    inspector.getByText('Synthetic retained modal draft', { exact: true }),
  ).toBeVisible();
  // Archive and restore are reviewed by the server and applied in one step.
  await inspector
    .getByRole('button', { name: 'Archive memory', exact: true })
    .click();
  await expect(
    page.getByText('Phase 4 knowledge 002 archived.', { exact: true }),
  ).toBeVisible();
  await closeDetailOnPhone(page, inspector);
  await page.getByRole('button', { name: 'Filters', exact: true }).click();
  await page
    .getByRole('dialog', { name: 'Memory filters', exact: true })
    .getByRole('combobox', { name: 'Status', exact: true })
    .selectOption('archived');
  await page.keyboard.press('Escape');
  const list = page.getByRole('table', {
    name: 'Knowledge entities',
    exact: true,
  });
  const archived = list.getByRole('button', {
    name: 'Phase 4 knowledge 002',
    exact: true,
  });
  await expect(archived).toBeVisible();
  // Closed on a phone above: open its detail again.
  if (!(await inspector.isVisible())) await archived.click();
  await inspector
    .getByRole('button', { name: 'Restore memory', exact: true })
    .click();
  await expect(
    page.getByText('Phase 4 knowledge 002 restored.', { exact: true }),
  ).toBeVisible();
  await expect(
    list.getByRole('button', { name: 'Phase 4 knowledge 002', exact: true }),
  ).toHaveCount(0);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `knowledge-editor-${appearance}`);
    await accessibility(page, info, `knowledge-editor-${appearance}`);
  }
});

test('Knowledge relations retain reviewed targets and save directed edges removal and replacement', async ({
  page,
}, info) => {
  test.skip(
    page.viewportSize()!.width < 768,
    'A phone lists memories to open, edit and delete (B4, D12 A); the inspector, relations, filters and bulk actions are on the computer.',
  );
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  expect(
    (
      await page.request.post('/__p4_fixture/knowledge/populated', { headers })
    ).ok(),
  ).toBe(true);
  await page.goto('/app-v2/?tab=knowledge');
  let inspector = await openKnowledgeMemory(page, 'Phase 4 knowledge 000');
  await inspector
    .getByRole('button', { name: 'Merge or replace', exact: true })
    .click();
  const relations = page.getByRole('region', {
    name: 'Knowledge relations',
    exact: true,
  });
  await relations
    .getByLabel('Find target knowledge', { exact: true })
    .fill('Phase 4 knowledge 001');
  await relations
    .getByRole('button', { name: 'Search targets', exact: true })
    .click();
  await relations
    .getByRole('button', { name: 'Phase 4 knowledge 001 · Fact', exact: true })
    .click();
  const dialog = page.getByRole('dialog', { name: 'Edit memory' });
  await dialog.getByRole('button', { name: 'Close knowledge editor' }).click();
  await expect(dialog).toHaveCount(0);
  await openHomeThroughNavigation(page);
  await openHomeTab(page, 'Knowledge');
  inspector = await openKnowledgeMemory(page, 'Phase 4 knowledge 000');
  await inspector
    .getByRole('button', { name: 'Edit memory', exact: true })
    .click();
  await expect(relations).toBeVisible();
  await expect(
    relations.getByText(/^Selected: Phase 4 knowledge 001/),
  ).toBeVisible();
  const commit = async (action: Locator, outcome: string) => {
    const result = page.waitForResponse(
      (response) =>
        response.url().endsWith('/knowledge/relations/commands') &&
        response.request().method() === 'POST',
    );
    await action.click();
    const response = await result;
    expect(response.ok()).toBe(true);
    expect((await response.json()).outcome).toBe(outcome);
    await relations
      .getByRole('button', { name: 'Reload relations', exact: true })
      .click();
  };
  await commit(
    relations.getByRole('button', { name: 'Add relation', exact: true }),
    'saved',
  );
  await expect(
    relations.getByText('Outgoing · knows · Phase 4 knowledge 001', {
      exact: true,
    }),
  ).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `knowledge-relations-${appearance}`);
    await accessibility(page, info, `knowledge-relations-${appearance}`);
  }
  await relations
    .getByRole('button', { name: 'Remove knows relation', exact: true })
    .click();
  await commit(
    relations
      .getByRole('group', { name: 'Confirm relation removal', exact: true })
      .getByRole('button', { name: 'Confirm relation removal', exact: true }),
    'removed',
  );
  await expect(
    relations.getByText('1 saved relations. 1 shown on this page.', {
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    relations.getByText('Outgoing · supports · Phase 4 knowledge 001', {
      exact: true,
    }),
  ).toBeVisible();
  await commit(
    relations.getByRole('button', {
      name: 'Supersede with selected entry',
      exact: true,
    }),
    'superseded',
  );
  const editor = page.getByRole('region', {
    name: 'Knowledge editor',
    exact: true,
  });
  await editor.getByRole('button', { name: 'Load again', exact: true }).click();
  await expect(
    editor.getByText('Status: Superseded.', { exact: true }),
  ).toBeVisible();
});

test('Buddy keeps appearance edits through navigation and serves bundled media with reduced motion', async ({
  page,
}, info) => {
  test.skip(
    page.viewportSize()!.width < 768,
    "A phone has no sidebar or drawer (D1), where Buddy's avatar lives.",
  );
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  const seeded = await page.request.post('/__p4_fixture/buddy', { headers });
  expect(seeded.ok()).toBe(true);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto('/app-v2/conversations/p1-browser-a');
  await expect(
    page.getByRole('heading', { name: 'Phase 1 conversation A', exact: true }),
  ).toBeVisible();
  const navigation = page.getByRole('navigation', {
    name: 'Workspace navigation',
    exact: true,
  });
  if (!(await navigation.isVisible()))
    await page
      .getByRole('button', { name: 'Toggle navigation', exact: true })
      .click();
  // Buddy's avatar opens its peek; Settings is there on every device.
  await navigation
    .getByLabel('Buddy companion', { exact: true })
    .getByRole('button', { name: /^Open / })
    .click();
  await activateRoute(
    page,
    page.getByRole('dialog').getByRole('button', {
      name: 'Settings',
      exact: true,
    }),
    { path: '/app-v2/settings/buddy', headingName: 'Buddy' },
  );
  await expect(page.getByRole('dialog')).toHaveCount(0);
  const preferences = page.getByRole('region', {
    name: 'Buddy preferences',
    exact: true,
  });
  // Name and compact size live in the Advanced disclosure (B258).
  const advanced = preferences.locator('.settings-advanced details');
  const openAdvanced = async () => {
    if (!(await advanced.evaluate((node) => (node as HTMLDetailsElement).open)))
      await advanced.locator('summary').click();
  };
  await openAdvanced();
  await preferences
    .getByLabel('Buddy name', { exact: true })
    .fill('Synthetic companion');
  const bubbles = preferences.getByRole('radiogroup', {
    name: 'Bubbles',
    exact: true,
  });
  await bubbles.getByRole('radio', { name: 'Chatty', exact: true }).click();
  // Phase 13 (decision 19): each change saves when it is made; the floating
  // notice confirms it with Undo (B258).
  await expect(
    page
      .locator('.toast')
      .filter({ hasText: 'Bubbles saved' })
      .getByRole('button', { name: 'Undo', exact: true }),
  ).toBeVisible();
  // The generation flow opens from the last look tile.
  await preferences.getByRole('button', { name: /New look/ }).click();
  const describe = page.getByLabel('Describe your Buddy', { exact: true });
  // The pack's description seeds the empty field once it loads; replace it
  // after that, or typing races the seed.
  await expect(describe).not.toHaveValue('');
  await describe.fill('Retained synthetic description');
  await page.keyboard.press('Escape');
  await openHomeThroughNavigation(page);
  await expectFocusedHome(page);
  await openSettingsRouteFromHome(page, {
    linkName: 'Buddy',
    path: '/app-v2/settings/buddy',
    headingName: 'Buddy',
  });
  await openAdvanced();
  await expect(
    preferences.getByLabel('Buddy name', { exact: true }),
  ).toHaveValue('Synthetic companion');
  await preferences.getByRole('button', { name: /New look/ }).click();
  await expect(
    page.getByLabel('Describe your Buddy', { exact: true }),
  ).toHaveValue('Retained synthetic description');
  // Its Close button: a notice raised meanwhile (the name's autosave) takes
  // Escape first.
  await page
    .getByRole('dialog', { name: 'New look', exact: true })
    .getByRole('button', { name: 'Close dialog', exact: true })
    .click();
  await expect(
    preferences.getByRole('button', {
      name: 'Save Buddy preferences',
      exact: true,
    }),
  ).toHaveCount(0);
  await expect(
    bubbles.getByRole('radio', { name: 'Chatty', exact: true }),
  ).toHaveAttribute('aria-checked', 'true');
  await expect(
    page.locator('.buddy-avatar[src^="blob:"]').first(),
  ).toBeVisible();
  await expect(page.locator('video.buddy-avatar')).toHaveCount(0);
  const looks = preferences.getByRole('group', {
    name: 'Buddy looks',
    exact: true,
  });
  // Every built-in look shows its picture: twenty since fourteen joined the
  // first six (ed7f34c48).
  await expect(looks.locator('img[src^="blob:"]')).toHaveCount(20);
  await expect
    .poll(() =>
      looks
        .locator('img')
        .evaluateAll((images) =>
          images.every((image) => (image as HTMLImageElement).naturalWidth > 0),
        ),
    )
    .toBe(true);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({
      colorScheme: appearance,
      reducedMotion: 'reduce',
    });
    await assertNoOverflow(page);
    await screenshot(page, info, `buddy-preferences-${appearance}`);
    await accessibility(page, info, `buddy-preferences-${appearance}`);
  }
  await preferences.getByRole('button', { name: /New look/ }).click();
  await page.getByLabel('Describe your Buddy', { exact: true }).fill('');
  await page.keyboard.press('Escape');
  await page.reload();
  await expect(
    preferences.getByLabel('Buddy name', { exact: true }),
  ).toHaveValue('Synthetic companion');
  await expect(
    bubbles.getByRole('radio', { name: 'Chatty', exact: true }),
  ).toHaveAttribute('aria-checked', 'true');
});

test('Buddy draws its bundled look from this server and holds still for reduced motion', async ({
  page,
}, info) => {
  test.skip(
    page.viewportSize()!.width < 768,
    "A phone has no sidebar or drawer (D1), where Buddy's avatar lives.",
  );
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  expect(
    (await page.request.post('/__p4_fixture/buddy', { headers })).ok(),
  ).toBe(true);
  await page.emulateMedia({ reducedMotion: 'no-preference' });
  const bundledArt = page.waitForResponse((response) =>
    new URL(response.url()).pathname.endsWith('/buddy/packs/glyph/media/art'),
  );
  await page.goto('/app-v2/conversations/p1-browser-a');
  await expect(
    page.getByRole('heading', { name: 'Phase 1 conversation A', exact: true }),
  ).toBeVisible();
  const navigation = page.getByRole('navigation', {
    name: 'Workspace navigation',
    exact: true,
  });
  if (!(await navigation.isVisible()))
    await page
      .getByRole('button', { name: 'Toggle navigation', exact: true })
      .click();
  await expect(navigation).toBeVisible();
  // The art comes from this server, asked for with the page's own session.
  const art = await bundledArt;
  expect(new URL(art.url()).origin).toBe(
    new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  );
  expect(art.ok()).toBe(true);
  expect(art.headers()['content-type']).toContain('image/png');
  const requestHeaders = await art.request().allHeaders();
  expect(requestHeaders['x-client-session']).toBeTruthy();
  expect(requestHeaders['x-csrf-token']).toBeTruthy();
  const buddy = navigation.locator('.buddy-avatar-frame').first();
  await expect(buddy).toHaveAttribute('data-media', 'living');
  const living = buddy.locator('.living-buddy');
  await expect(living).toHaveAttribute('data-reduced-motion', 'false');
  await expect(navigation.locator('video')).toHaveCount(0);
  await screenshot(page, info, 'buddy-bundled-living');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await expect(living).toHaveAttribute('data-reduced-motion', 'true');
  await writeEvidence(info, 'buddy-motion-safety', {
    runtime: await living.getAttribute('data-runtime'),
    policy:
      'Buddy draws itself from its bundled art and rig (no video); reduced motion stops its movement.',
  });
  await assertNoOverflow(page);
  await accessibility(page, info, 'buddy-reduced-motion');
});

test.beforeEach(async ({ context, page }) => {
  await blockFixtureServiceWorkers(context);
  await page.addInitScript(() => {
    if (window !== window.top) return;
    localStorage.setItem(
      'row-bot.appearance.v1',
      JSON.stringify({ version: 1, appearance: 'system', accent: 'blue' }),
    );
  });
});

test('Models catalog applies a default and retains it across navigation', async ({
  page,
}, info) => {
  await seed(page, 'populated');
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL!;
  const headers = { 'X-Fixture-Token': token, Origin: new URL(base).origin };
  expect(
    (
      await page.request.post('/__p4_fixture/provider-credentials', { headers })
    ).ok(),
  ).toBe(true);
  await page.goto('/app-v2/settings/models');
  const models = page.locator('[aria-label="Models settings"]');
  // The default is a searchable picker (U12): its button names the model.
  const defaultPicker = models.getByRole('button', {
    name: 'Main model',
    exact: true,
  });
  await expect(defaultPicker).toBeVisible();
  await models
    .getByRole('button', { name: /^Open / })
    .first()
    .click();
  await models.getByRole('button', { name: 'Show more models' }).click();
  const rows = models.locator(
    '.settings-model-catalog .settings-model-row-list > li',
  );
  const makeMain = (label: string) =>
    rows
      .filter({ hasText: label })
      .getByRole('button', { name: 'Make ' + label + ' the main model' });
  // Specs share one server: use models the U10 spec (103, 104) never stars,
  // and not the one an earlier run already made the main model.
  await expect(makeMain('Saved example 102')).toBeVisible();
  const label = (await makeMain('Saved example 102').isEnabled())
    ? 'Saved example 102'
    : 'Saved example 101';
  const row = rows.filter({ hasText: label });
  await expect(row).toBeVisible();
  const add = row.getByRole('button', {
    name: 'Add ' + label + ' to your models',
  });
  const remove = row.getByRole('button', {
    name: 'Remove ' + label + ' from your models',
  });
  // An earlier project's run in this server may have added it already.
  await expect(add.or(remove)).toBeVisible();
  if (await add.isVisible()) await add.click();
  await expect(remove).toBeVisible();
  await row
    .getByRole('button', { name: 'Make ' + label + ' the main model' })
    .click();
  await expect(defaultPicker).toContainText(label);
  await page.goto('/app-v2/settings/tracker');
  await page.goBack();
  await expect(defaultPicker).toContainText(label);
  await assertNoOverflow(page);
  await screenshot(page, info, 'models-default-retained');
  await accessibility(page, info, 'models-default-retained');
});

test('Models catalog recovers an expired page cursor only when requested', async ({
  page,
}, info) => {
  await seed(page, 'populated');
  // Its own OpenAI key: a sheet lists models only for a connected provider,
  // and run alone this spec has no earlier one to lean on.
  expect(
    (
      await page.request.post('/__p4_fixture/provider-credentials', {
        headers: {
          'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
          Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
        },
      })
    ).ok(),
  ).toBe(true);
  // A link to one provider opens its sheet, which lists its models.
  await page.goto('/app-v2/settings/models?provider=openai');
  const models = page.getByRole('dialog');
  await expect(
    models.locator('.settings-model-catalog .settings-model-row-list > li'),
  ).toHaveCount(80);
  await seed(page, 'changed');
  if (info.project.use.browserName !== 'firefox')
    info.annotations.push({
      type: 'expected-console-error',
      description: JSON.stringify({
        signature:
          'Failed to load resource: the server responded with a status of 410 (Gone)',
        count: 1,
        owner: 'saved catalog cursor validation',
        fixture: 'changed saved catalog after page one',
      }),
    });
  await models.getByRole('button', { name: 'Show more models' }).click();
  await expect(
    models.getByRole('button', { name: 'Reload catalog results' }),
  ).toBeVisible();
  await expect(
    models.getByRole('button', { name: 'Show more models' }),
  ).toBeDisabled();
  await models.getByRole('button', { name: 'Reload catalog results' }).click();
  await expect(
    models.locator('.settings-model-catalog .settings-model-row-list > li'),
  ).toHaveCount(80);
  await models.getByRole('button', { name: 'Show more models' }).click();
  await expect(
    models.locator('.settings-model-catalog .settings-model-row-list > li'),
  ).toHaveCount(105);
  await seed(page, 'empty');
  // Another job and back reads the provider's list again.
  await models.getByRole('button', { name: 'Vision', exact: true }).click();
  await models.getByRole('button', { name: 'Chat', exact: true }).click();
  // Emptied, the catalog keeps only models a job uses or you starred (B226).
  await expect(models.getByText(/^Showing \d of \d models$/)).toBeVisible();
  const kept = await models
    .locator('.settings-model-catalog .settings-model-row-list > li')
    .all();
  for (const row of kept)
    await expect(
      row
        .getByText('Default', { exact: true })
        .or(row.getByText(/^In your models · /))
        .first(),
    ).toBeVisible();
  // One provider's sheet with nothing kept says how to load its list (C1).
  if (!kept.length)
    await expect(
      models.getByText('No models listed yet. Refresh the list to load them.'),
    ).toBeVisible();
  await assertNoOverflow(page);
  await screenshot(page, info, 'saved-models-empty');
  await accessibility(page, info, 'saved-models-empty');
});

/** The fixture's saved MCP connection, listed under Settings › Apps. */
const SYNTHETIC_MCP = 'Synthetic lifecycle';

/**
 * Setting a connection up is one plan on its page: after its consent the
 * plan tests the server, then pauses on what its tools may do.
 */
async function continueSetup(page: Page) {
  await page
    .getByRole('button', { name: 'Continue setup', exact: true })
    .click();
  await page
    .getByRole('dialog', { name: 'Continue setup', exact: true })
    .getByRole('button', { name: 'Continue setup', exact: true })
    .click();
  const access = page.getByRole('dialog', {
    name: `Here's what ${SYNTHETIC_MCP} can do`,
    exact: true,
  });
  await expect(access).toBeVisible();
  return access;
}

/** Turn off: a reviewed plan that stops the connection, keeping settings. */
async function turnOff(page: Page) {
  await chooseFromMenu(
    pageMenu(page, SYNTHETIC_MCP),
    `More for ${SYNTHETIC_MCP}`,
    'Turn off',
  );
  await page
    .getByRole('dialog', { name: `Turn off ${SYNTHETIC_MCP}`, exact: true })
    .getByRole('button', { name: 'Turn off', exact: true })
    .click();
  await expect(page.getByText('Off', { exact: true })).toBeVisible();
  // The plan has finished once it says so, including stopping the session.
  await expect(page.getByText('Turned off.', { exact: true })).toBeVisible();
}

/**
 * Whether the live session is present, as the diagnostics in its advanced
 * settings say; then back to its page.
 */
async function expectSession(page: Page, present: boolean) {
  await openAdvancedSettings(page, SYNTHETIC_MCP);
  await page.locator('summary', { hasText: 'Diagnostics' }).click();
  const diagnostics = page.getByRole('region', {
    name: 'MCP diagnostics',
    exact: true,
  });
  // Its own line: other servers a run connected earlier (an app found in a
  // chat) are listed here too.
  const own = diagnostics
    .locator('p')
    .filter({ hasText: `${SYNTHETIC_MCP}: ` });
  await expect(own).toHaveCount(1);
  if (present) await expect(own).toContainText('connection present');
  else await expect(own).not.toContainText('connection present');
  await page
    .getByRole(onPhoneWidth(page) ? 'button' : 'link', {
      name: 'Back',
      exact: true,
    })
    .click();
  await expect(
    page.getByRole('article', { name: SYNTHETIC_MCP, exact: true }),
  ).toBeVisible();
}

test('MCP saved permissions preserve mandatory approval and apply explicit reviewed access changes', async ({
  page,
}, info) => {
  const seeded = await page.request.post('/__p4_fixture/mcp-policy', {
    headers: {
      'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
      Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
    },
  });
  expect(seeded.ok()).toBe(true);
  // Narrowed: the global "Use MCP servers" switch and the resource and prompt
  // access switches are gone; access is a preset with per-action choices.
  await page.goto('/app-v2/settings/apps');
  await openInstalled(page, SYNTHETIC_MCP);
  const summary = page.getByText(/^\d+ of 2 actions on · /);
  // read_record is on and asks; delete_record is off.
  await expect(summary).toHaveText('1 of 2 actions on · Custom');
  const change = async () => {
    await page.getByRole('button', { name: 'Choose', exact: true }).click();
    const sheet = page.getByRole('dialog', {
      name: `Change what ${SYNTHETIC_MCP} can do`,
      exact: true,
    });
    await expect(sheet).toBeVisible();
    await sheet.locator('summary', { hasText: 'Customise' }).click();
    return sheet;
  };
  let sheet = await change();
  // Both saved tools are approval-locked: neither can run without asking.
  for (const tool of ['Read record', 'Delete record']) {
    const choice = sheet.getByRole('combobox', {
      name: `What ${tool} may do`,
      exact: true,
    });
    await expect(
      choice.getByRole('option', { name: 'Use without asking', exact: true }),
    ).toHaveCount(0);
  }
  await sheet
    .getByRole('combobox', { name: 'What Delete record may do', exact: true })
    .selectOption({ label: 'Needs approval' });
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `mcp-permissions-${appearance}`);
    await accessibility(page, info, `mcp-permissions-${appearance}`);
  }
  // Saving is its own reviewed plan; the page reads the saved access again.
  await sheet.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(sheet).toBeHidden();
  await expect(summary).toHaveText('2 of 2 actions on · Ask before changes');
  await page.reload();
  await expect(summary).toHaveText('2 of 2 actions on · Ask before changes');
  // A preset applies to every tool it allows: Read only turns both off.
  sheet = await change();
  await sheet.getByRole('radio', { name: /^Read only/ }).check();
  await sheet.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(sheet).toBeHidden();
  await expect(summary).toHaveText('0 of 2 actions on · Read only');
});

test('MCP tested tools retain their review and accept the saved catalog without retesting', async ({
  page,
}, info) => {
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  expect(
    (await page.request.post('/__p4_fixture/mcp-catalog', { headers })).ok(),
  ).toBe(true);
  const calls = async () =>
    (
      await (
        await page.request.get('/__p4_fixture/mcp-catalog', { headers })
      ).json()
    ).calls;
  await page.goto('/app-v2/settings/apps');
  await openInstalled(page, SYNTHETIC_MCP);
  let access = await continueSetup(page);
  const reviewTools = async () => {
    await expect(
      access.locator('summary', { hasText: 'Always needs approval' }),
    ).toBeVisible();
    await access.locator('summary', { hasText: 'Customise' }).click();
    await expect(
      access.getByRole('combobox', { name: /^What .+ may do$/ }),
    ).toHaveCount(3);
    // Deleting asks first whatever is chosen: no choice runs it unasked.
    const destructive = access.getByRole('combobox', {
      name: 'What Delete record may do',
      exact: true,
    });
    await expect(
      destructive.getByRole('option', { name: 'Needs approval', exact: true }),
    ).toHaveCount(1);
    await expect(
      destructive.getByRole('option', {
        name: 'Use without asking',
        exact: true,
      }),
    ).toHaveCount(0);
  };
  await reviewTools();
  expect(await calls()).toEqual(['connect', 'list_tools']);
  // The paused plan keeps its tested tools across visits; nothing is tested
  // again.
  await page.goto('/app-v2/');
  await openSettingsRouteFromHome(page, {
    linkName: 'Apps',
    path: '/app-v2/settings/apps',
    headingName: 'Apps',
  });
  await openInstalled(page, SYNTHETIC_MCP);
  access = page.getByRole('dialog', {
    name: `Here's what ${SYNTHETIC_MCP} can do`,
    exact: true,
  });
  await expect(access).toBeVisible();
  await reviewTools();
  expect(await calls()).toEqual(['connect', 'list_tools']);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `mcp-tested-catalog-${appearance}`);
    await accessibility(page, info, `mcp-tested-catalog-${appearance}`);
  }
  // Allow accepts the tools that were tested, then connects with them.
  await access.getByRole('button', { name: 'Allow', exact: true }).click();
  await expect(access).toBeHidden();
  await expect(
    page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText('3 of 3 actions on · Ask before changes', { exact: true }),
  ).toBeVisible();
  expect(await calls()).toEqual([
    'connect',
    'list_tools',
    'connect',
    'list_tools',
  ]);
  // The next test reseeds this connection: turning it off stops the session.
  await turnOff(page);
});

test('MCP connection setup survives navigation and turns the owned fake session on, off and on again', async ({
  page,
}, info) => {
  const seed = await page.request.post('/__p4_fixture/mcp-runtime', {
    headers: {
      'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
      Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
    },
  });
  expect(seed.ok()).toBe(true);
  await page.goto('/app-v2/settings/apps');
  await openInstalled(page, SYNTHETIC_MCP);
  // Test, Connect and Disconnect are steps of reviewed plans now: setup tests
  // and connects, Turn off disconnects and Turn on connects again.
  const access = await continueSetup(page);
  await access.getByRole('button', { name: 'Allow', exact: true }).click();
  const ready = page
    .getByTestId('conversation-pane')
    .getByText('Ready', { exact: true });
  await expect(ready).toBeVisible();
  await expectSession(page, true);
  // The connection's state is read again, not repeated, after navigation.
  await openHomeThroughNavigation(page);
  await openSettingsRouteFromHome(page, {
    linkName: 'Apps',
    path: '/app-v2/settings/apps',
    headingName: 'Apps',
  });
  await openInstalled(page, SYNTHETIC_MCP);
  await expect(ready).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `mcp-connected-${appearance}`);
    await accessibility(page, info, `mcp-connected-${appearance}`);
  }
  await turnOff(page);
  await expectSession(page, false);
  const turnOn = page.getByRole('button', { name: 'Turn on', exact: true });
  await turnOn.click();
  await page
    .getByRole('dialog', { name: `Turn on ${SYNTHETIC_MCP}`, exact: true })
    .getByRole('button', { name: 'Turn on', exact: true })
    .click();
  await expect(ready).toBeVisible();
  await expect(turnOn).toHaveCount(0);
  await expectSession(page, true);
  // Later specs share this fixture: leave the session stopped.
  await turnOff(page);
});

test('A document from before 4.6.0 is removed from its row, and says where its vault copy stays', async ({
  page,
}, info) => {
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  const seeded = await page.request.post('/__p4_fixture/old-document', {
    headers,
  });
  expect(seeded.ok()).toBe(true);
  const target = await seeded.json();
  const both = async (name: string) => {
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await assertNoOverflow(page);
      await screenshot(page, info, `${name}-${appearance}`);
      await accessibility(page, info, `${name}-${appearance}`);
    }
  };
  await page.goto(KNOWLEDGE_DOCUMENTS);
  const row = await findDocumentRow(page, target);
  await expect(page.getByText('1 match', { exact: true })).toBeVisible();
  await expect(row).toContainText('Added before 4.6.0');
  await both('old-document-row');
  await page
    .getByRole('button', { name: 'Remove all documents…', exact: true })
    .click();
  const askAll = page.getByRole('alertdialog', {
    name: /^Remove (your only document|all \d+ documents)\?$/,
  });
  await expect(askAll).toContainText('from before version 4.6.0');
  await both('old-document-remove-all-ask');
  await askAll.getByRole('button', { name: 'Cancel', exact: true }).click();
  await row
    .getByRole('button', { name: `Remove ${target.name}`, exact: true })
    .click();
  const ask = page.getByRole('alertdialog', {
    name: `Remove ${target.name}?`,
    exact: true,
  });
  await expect(ask).toContainText('where it stays until you delete it');
  await both('old-document-ask');
  await ask.getByRole('button', { name: 'Remove', exact: true }).click();
  await expect(
    page.getByText(
      `Removed ${target.name} and 1 memory from it. Its wiki vault copy is in the vault's raw/.row-bot-retired folder until you delete it.`,
      { exact: true },
    ),
  ).toBeVisible();
  await screenshot(page, info, 'old-document-removed-dark');
  await expect(row).toHaveCount(0);
  const copies = await page.request.get(
    `/__p4_fixture/old-document/${encodeURIComponent(target.name)}`,
    { headers },
  );
  expect(await copies.json()).toEqual({ in_raw: false, set_aside: 1 });
});

test('Remove all documents shows only for Everything, which is where Settings opens Knowledge', async ({
  page,
}, info) => {
  const headers = {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
  };
  // Garden club, a project; the list is a stand-in, so no document stays.
  const seeded = await page.request.post('/__kb2_fixture/knowledge/seeded', {
    headers,
  });
  expect(seeded.ok(), await seeded.text()).toBe(true);
  const { project_id } = await seeded.json();
  await page.route('**/api/v1/knowledge/documents?*', (route) => {
    const project = new URL(route.request().url()).searchParams.get('project');
    const items = [
      { id: 'doc-1', name: 'Allotment handbook.pdf', project: project_id },
      { id: 'doc-2', name: 'Boiler manual.pdf', project: 'general' },
    ]
      .filter((item) => !project || item.project === project)
      .map(({ id, name }) => ({
        id,
        name,
        status: 'completed',
        stage: 'finalize',
        record_state: 'saved',
        index_current: null,
        index_total: null,
        extraction_current: null,
        extraction_total: null,
        updated_at: '2026-01-01T09:00:00+00:00',
        truncated: false,
        searchability: 'unknown',
        projects: [],
      }));
    return route.fulfill({
      json: {
        schema_version: 1,
        revision: 'a'.repeat(64),
        items,
        total: items.length,
        next_cursor: null,
        availability: 'available',
      },
    });
  });
  try {
    const removeAll = page.getByRole('button', {
      name: 'Remove all documents…',
      exact: true,
    });
    const phone = onPhoneWidth(page);
    const choose = async (name: string) => {
      if (phone) {
        await page.getByRole('button', { name: /^Scope: / }).click();
        // A project's row says how many memories it taught, too.
        const row = { name: new RegExp(`^${name}`) };
        await page
          .getByRole('menuitem', row)
          .or(page.getByRole('menuitemradio', row))
          .click();
        return;
      }
      const scope = page.getByRole('combobox', { name: 'Scope' });
      const label = await scope
        .getByRole('option', { name: new RegExp(`^${name}`) })
        .textContent();
      await scope.selectOption({ label: label! });
    };
    await page.goto(KNOWLEDGE_DOCUMENTS);
    await expect(removeAll).toBeVisible();
    for (const [scope, title, held, other] of [
      [
        'General, no project',
        'general memory',
        'Boiler manual.pdf',
        'Allotment handbook.pdf',
      ],
      [
        'Garden club',
        'Garden club',
        'Allotment handbook.pdf',
        'Boiler manual.pdf',
      ],
    ]) {
      await choose(scope);
      await expect(
        page.getByText(`Documents in ${title}`, { exact: true }),
      ).toBeVisible();
      await expect(page.getByText(held, { exact: true })).toBeVisible();
      await expect(page.getByText(other, { exact: true })).toHaveCount(0);
      await expect(removeAll).toHaveCount(0);
    }
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await assertNoOverflow(page);
      await screenshot(page, info, `documents-in-project-${appearance}`);
    }
    // With the project still chosen, to Settings and its link, without a reload.
    await page
      .getByRole('button', {
        name: phone ? 'More' : 'More Knowledge actions',
        exact: true,
      })
      .click();
    await page
      .getByRole('menuitem', { name: 'Memory & documents settings' })
      .click();
    await expect(page).toHaveURL(/\/settings\/knowledge/);
    await page.locator('.settings-danger-zone summary').click();
    await page
      .getByRole('link', { name: 'Open Documents', exact: true })
      .click();
    await expect(page).toHaveURL(/tab=knowledge&view=documents$/);
    for (const name of ['Allotment handbook.pdf', 'Boiler manual.pdf'])
      await expect(page.getByText(name, { exact: true })).toBeVisible();
    await expect(removeAll).toBeVisible();
    await removeAll.scrollIntoViewIfNeeded();
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await assertNoOverflow(page);
      await screenshot(page, info, `documents-everything-${appearance}`);
    }
  } finally {
    await page.request.post('/__kb2_fixture/knowledge/removed', { headers });
  }
});

test('A document is removed from its row, and one that stopped part way is finished there', async ({
  page,
}, info) => {
  const seeded = await page.request.post(
    '/__p4_fixture/document-removal?added=true',
    {
      headers: {
        'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
        Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
      },
    },
  );
  expect(seeded.ok()).toBe(true);
  const target = await seeded.json();
  await page.goto(KNOWLEDGE_DOCUMENTS);
  let row = await findDocumentRow(page, target);
  await expect(row).toContainText('Read in full');
  // Its own page (C2) opens from the row, in the address, and goes back.
  await row.getByRole('link', { name: target.name, exact: true }).click();
  await expect(page).toHaveURL(/[?&]doc=/);
  const documentPage = page.getByRole('region', {
    name: target.name,
    exact: true,
  });
  await expect(
    documentPage.getByRole('heading', { name: target.name, exact: true }),
  ).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `document-page-${appearance}`);
    await accessibility(page, info, `document-page-${appearance}`);
  }
  // One way back: the page's own on a computer, Home's bar on a phone.
  await page.getByRole('button', { name: 'Documents', exact: true }).click();
  await expect(page).not.toHaveURL(/[?&]doc=/);
  row = await findDocumentRow(page, target);
  // Removing every document says how many, and can still be called off.
  await page
    .getByRole('button', { name: 'Remove all documents…', exact: true })
    .click();
  const askAll = page.getByRole('alertdialog', {
    name: /^Remove (your only document|all \d+ documents)\?$/,
  });
  await expect(askAll).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `document-remove-all-ask-${appearance}`);
    await accessibility(page, info, `document-remove-all-ask-${appearance}`);
  }
  await askAll.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(askAll).toHaveCount(0);
  await row
    .getByRole('button', { name: `Remove ${target.name}`, exact: true })
    .click();
  const ask = page.getByRole('alertdialog', {
    name: `Remove ${target.name}?`,
    exact: true,
  });
  // For good, so the question names the memories that go and those that stay.
  await expect(
    ask.getByRole('list', { name: 'Memories to delete' }),
  ).toHaveText('Synthetic removed knowledge');
  await expect(
    ask.getByRole('list', { name: 'Memories that stay' }),
  ).toHaveText('Synthetic added knowledge');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `document-removal-ask-${appearance}`);
    await accessibility(page, info, `document-removal-ask-${appearance}`);
  }
  await ask.getByRole('button', { name: 'Remove', exact: true }).click();
  const unfinished = page
    .getByRole('alert')
    .filter({ hasText: `Removing ${target.name} didn't finish.` });
  await expect(unfinished).toBeVisible();
  // It waits where the documents are, also after leaving the page.
  await openHomeThroughNavigation(page);
  await expectFocusedHome(page);
  await openDocumentsFromHome(page);
  await expect(unfinished).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `document-removal-${appearance}`);
    await accessibility(page, info, `document-removal-${appearance}`);
  }
  await unfinished
    .getByRole('button', {
      name: `Finish removing: ${target.name}`,
      exact: true,
    })
    .click();
  await expect(
    page.getByText(
      `Removed ${target.name} and 1 memory from it. 1 memory stays: something else may be in it too.`,
      { exact: true },
    ),
  ).toBeVisible();
  await screenshot(page, info, 'document-removed-notice');
  await page
    .getByRole('button', { name: 'Show the memories that stay' })
    .click();
  const stayed = page.getByRole('dialog', { name: '1 memory stays' });
  await expect(
    stayed.getByRole('link', { name: 'Synthetic added knowledge' }),
  ).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `document-removed-stays-${appearance}`);
    await accessibility(page, info, `document-removed-stays-${appearance}`);
  }
  await page.keyboard.press('Escape');
  await expect(stayed).toHaveCount(0);
  await expect(unfinished).toHaveCount(0);
  // The open page says so at once: Removed, with nothing left to remove (S5).
  row = await findDocumentRow(page, target, { removed: true });
  await expect(row).toContainText('Removed');
  await expect(row).not.toContainText('Read in full');
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(row).toContainText('Removed');
    await assertNoOverflow(page);
    await screenshot(page, info, `document-removed-${appearance}`);
  }
  await page
    .getByLabel('Saved document status', { exact: true })
    .selectOption('completed');
  await expect(row).toHaveCount(0);
  await page
    .getByLabel('Saved document status', { exact: true })
    .selectOption('removed');
  await row.locator('summary').click();
  await expect(
    row.getByText('Removed from search. Its history is kept.', {
      exact: true,
    }),
  ).toBeVisible();
  const actual = await page.request.get(
    `/__p4_fixture/document-removal/${target.document_id}`,
    {
      headers: {
        'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
      },
    },
  );
  expect(actual.ok()).toBe(true);
  expect(await actual.json()).toEqual({
    status: 'complete',
    derived_count: 0,
    indexed: false,
    recovery_copies_retained: true,
    historical_job_retained: true,
  });
});

test('MCP settings retain reviewed private fields and save add edit rename import disabled', async ({
  page,
}, info) => {
  const editor = page.getByRole('region', {
    name: 'MCP configuration',
    exact: true,
  });
  const name = `Synthetic MCP ${info.project.name}`;
  const renamed = `${name} renamed`;
  // Apps › Advanced › Add a custom connection opens the custom MCP editor on
  // its Add a server dialog; Manual fills in the details.
  const addDialog = page.getByRole('dialog', {
    name: 'Add a server',
    exact: true,
  });
  const addCustom = page.getByRole('link', {
    name: 'Add a custom connection',
    exact: true,
  });
  await page.goto('/app-v2/settings/apps?view=advanced');
  await addCustom.click();
  await addDialog.getByRole('radio', { name: 'Manual', exact: true }).click();
  await addDialog.getByLabel('Server name', { exact: true }).fill(name);
  await addDialog
    .getByLabel('Command', { exact: true })
    .fill('synthetic-unused-command');
  // Arguments one per line; environment values are masked name/value rows.
  await addDialog
    .getByLabel('Arguments (one per line)', { exact: true })
    .fill('--synthetic-private');
  await addDialog
    .getByRole('button', { name: 'Add variable', exact: true })
    .click();
  await addDialog
    .getByLabel('Environment variables name 1', { exact: true })
    .fill('SYNTHETIC');
  const secretValue = addDialog.getByLabel('Environment variables value 1', {
    exact: true,
  });
  await secretValue.fill('private-test-value');
  await expect(secretValue).toHaveAttribute('type', 'password');
  // Closed (and across navigation), the unsaved draft, write-only fields
  // included, is kept by its owner; the editor opens it again.
  await page.keyboard.press('Escape');
  await expect(addDialog).toBeHidden();
  await openHomeThroughNavigation(page);
  await openAppsAdvancedFromHome(page);
  await addCustom.click();
  await expect(addDialog.getByLabel('Command', { exact: true })).toHaveValue(
    'synthetic-unused-command',
  );
  await expect(secretValue).toHaveValue('private-test-value');
  // Each save is reviewed by the server; a server is added turned off, and
  // adding opens its page in Apps.
  await addDialog.getByRole('button', { name: 'Add', exact: true }).click();
  await expect(addDialog).toBeHidden();
  await expect(page).toHaveURL(/\/app-v2\/settings\/apps\/item\?id=mcp%3A/);
  await expect(page.getByRole('heading', { name, exact: true })).toBeVisible();
  // Its page's Advanced settings edit only this server; the write-only
  // command and additional settings are never read back.
  await openAdvancedSettings(page, name);
  await expect(editor.getByText(/^Added\. It stays turned off/)).toBeVisible();
  await chooseFromMenu(editor, `More actions for ${name}`, 'Edit settings…');
  const editDialog = page.getByRole('dialog', {
    name: `Edit ${name}`,
    exact: true,
  });
  await expect(
    editDialog.getByLabel('New command', { exact: true }),
  ).toHaveValue('');
  await editDialog.getByText('More settings', { exact: true }).click();
  await expect(
    editDialog.getByLabel('Additional settings (JSON)', { exact: true }),
  ).toHaveValue('');
  await editDialog
    .getByLabel('Additional settings (JSON)', { exact: true })
    .fill('{"output_limit":500}');
  await editDialog.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(editDialog).toBeHidden();
  await expect(editor.getByText(/^Saved\. It stays turned off/)).toBeVisible();
  // Rename and import are in the custom editor, which lists every saved
  // server (closing its Add dialog keeps nothing).
  await page.goto('/app-v2/settings/apps/custom');
  await expect(addDialog).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(addDialog).toBeHidden();
  await chooseFromMenu(editor, `More actions for ${name}`, 'Rename…');
  const renameDialog = page.getByRole('dialog', {
    name: `Rename ${name}`,
    exact: true,
  });
  await renameDialog
    .getByLabel('New server name', { exact: true })
    .fill(renamed);
  await renameDialog
    .getByRole('button', { name: 'Rename', exact: true })
    .click();
  await expect(renameDialog).toBeHidden();
  await expect(
    editor.getByRole('button', { name: `${renamed} details`, exact: true }),
  ).toBeVisible();
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `mcp-settings-${appearance}`);
    await accessibility(page, info, `mcp-settings-${appearance}`);
  }
  // Paste JSON adds each server in a standard mcpServers block, turned off,
  // and opens the first one's page.
  await editor.getByRole('button', { name: 'Add server', exact: true }).click();
  await addDialog
    .getByRole('radio', { name: 'Paste JSON', exact: true })
    .click();
  await addDialog
    .getByLabel('Server configuration (JSON)', { exact: true })
    .fill(
      JSON.stringify({
        mcpServers: {
          [`Imported ${info.project.name}`]: {
            command: 'synthetic-imported-command',
          },
        },
      }),
    );
  await addDialog
    .getByRole('button', { name: 'Add from JSON', exact: true })
    .click();
  await expect(addDialog).toBeHidden();
  await expect(
    page.getByRole('heading', {
      name: `Imported ${info.project.name}`,
      exact: true,
    }),
  ).toBeVisible();
});

async function seedKnowledge(page: Page, state: 'populated' | 'empty') {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated Phase 4 runner');
  const response = await page.request.post(`/__p4_fixture/knowledge/${state}`, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
}

test.describe('Knowledge settings', () => {
  // The file-level hooks already block service workers and seed the same
  // system appearance; Knowledge also runs on the native network path.
  test.use({ nativeNetwork: true });

  // B264: the library's filters, search, record, activity and bulk deletion
  // live in Knowledge; Settings keeps the switch, the Markdown copy and
  // Delete all.
  test('Knowledge keeps the library flows and Settings keeps memory, the Markdown copy and Delete all', async ({
    page,
  }, info) => {
    test.skip(
      page.viewportSize()!.width < 768,
      'A phone lists memories to open, edit and delete (B4, D12 A); the inspector, relations, filters and bulk actions are on the computer.',
    );
    await seedKnowledge(page, 'populated');
    await page.goto('/app-v2/?tab=knowledge');
    const stats = page.getByLabel('Knowledge statistics', { exact: true });
    await expect(stats).toBeVisible();
    // Earlier specs in the shared fixture may add entries.
    const total = Number(
      /^([\d,]+) memor/
        .exec((await stats.textContent())!)![1]
        .replaceAll(',', ''),
    );
    expect(total).toBeGreaterThanOrEqual(105);

    // The review queue reads the whole library.
    await stats.getByRole('button', { name: /needs? review$/ }).click();
    await expect(
      page
        .getByRole('region', { name: 'Needs review', exact: true })
        .getByRole('group', { name: 'Phase 4 knowledge 000', exact: true }),
    ).toBeVisible();

    // Status and Kept as filters.
    await page.getByRole('radio', { name: 'Memories', exact: true }).click();
    await page.getByRole('radio', { name: 'List', exact: true }).click();
    const list = page.getByRole('table', {
      name: 'Knowledge entities',
      exact: true,
    });
    await page.getByRole('button', { name: 'Filters', exact: true }).click();
    const filters = page.getByRole('dialog', {
      name: 'Memory filters',
      exact: true,
    });
    await filters
      .getByRole('combobox', { name: 'Status', exact: true })
      .selectOption('archived');
    await expect(
      list.getByRole('button', { name: 'Phase 4 knowledge 001', exact: true }),
    ).toBeVisible();
    await expect(
      list.getByRole('button', { name: 'Phase 4 knowledge 002', exact: true }),
    ).toHaveCount(0);
    await filters
      .getByRole('combobox', { name: 'Status', exact: true })
      .selectOption('');
    await filters
      .getByRole('combobox', { name: 'Kept as', exact: true })
      .selectOption('core');
    await expect(
      list.getByRole('button', { name: 'Phase 4 knowledge 000', exact: true }),
    ).toBeVisible();
    await expect(
      list.getByRole('button', { name: 'Phase 4 knowledge 002', exact: true }),
    ).toHaveCount(0);
    await filters
      .getByRole('button', { name: 'Show everything', exact: true })
      .click();
    await page.keyboard.press('Escape');
    // Closed, the filters give focus back to their button: search after that.
    await expect(filters).toBeHidden();
    await expect(
      page.getByRole('button', { name: 'Filters', exact: true }),
    ).toBeFocused();

    // Search reads the whole library: these words sit past the part of the
    // description the map loads.
    await page
      .getByRole('combobox', {
        name: 'Search memories and documents',
        exact: true,
      })
      .fill('tail needle');
    await page
      .getByRole('listbox', { name: 'Matches', exact: true })
      .getByRole('option', { name: /^Phase 4 knowledge 104/ })
      .click();
    const inspector = page.getByRole('dialog', {
      name: 'Phase 4 knowledge 104',
      exact: true,
    });
    await expect(
      inspector.getByText('Long-term knowledge', { exact: true }),
    ).toBeVisible();
    await inspector.getByText('Details', { exact: true }).click();
    await expect(
      inspector.getByText('p4-entity-104', { exact: true }),
    ).toBeVisible();
    await expect(
      inspector.getByText('Synthetic browser evidence', { exact: true }),
    ).toBeVisible();
    const edit = inspector.getByRole('button', {
      name: 'Edit memory',
      exact: true,
    });
    await edit.click();
    const editor = page.getByRole('dialog', { name: 'Edit memory' });
    await expect(editor.getByRole('textbox', { name: 'Subject' })).toHaveValue(
      'Phase 4 knowledge 104',
    );
    await editor
      .getByRole('button', { name: 'Close knowledge editor' })
      .click();
    await expect(editor).toHaveCount(0);
    await expect(edit).toBeFocused();

    // Activity: what recall used and what changed.
    await closeDetailOnPhone(page, inspector);
    await page.getByRole('radio', { name: 'Activity', exact: true }).click();
    const recalls = page.getByRole('region', {
      name: 'Recall decisions',
      exact: true,
    });
    await expect(
      recalls.getByText('Memory used', { exact: true }),
    ).toBeVisible();
    await expect(
      recalls.getByText(/Phase 4 knowledge 000 \(0\.93\)/),
    ).toBeVisible();
    await expect(
      page
        .getByRole('region', { name: 'Memory changes', exact: true })
        .getByText('Waiting for your review', { exact: true }),
    ).toBeVisible();
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await expect(page.locator('html')).toHaveAttribute(
        'data-theme',
        appearance,
      );
      await assertNoOverflow(page);
      await screenshot(page, info, `knowledge-parity-${appearance}`);
      await accessibility(page, info, `knowledge-parity-${appearance}`);
    }

    // Bulk deletion stays destructive: the reviewed selection needs a confirm.
    await page.getByRole('radio', { name: 'Memories', exact: true }).click();
    await page.getByRole('radio', { name: 'List', exact: true }).click();
    const memoryColumn = list.getByRole('button', {
      name: 'Memory',
      exact: true,
    });
    await memoryColumn.click();
    await memoryColumn.click();
    await list
      .getByRole('checkbox', {
        name: 'Select Phase 4 knowledge 104',
        exact: true,
      })
      .click();
    const selection = page.getByRole('toolbar', {
      name: 'Selected memories',
      exact: true,
    });
    await expect(selection).toContainText('1 selected');
    await selection
      .getByRole('button', { name: 'Delete selected memories', exact: true })
      .click();
    await page
      .getByRole('alertdialog', { name: "Delete 'Phase 4 knowledge 104'?" })
      .getByRole('button', { name: 'Delete memory', exact: true })
      .click();
    await expect(
      page.getByText('Phase 4 knowledge 104 deleted.', { exact: true }),
    ).toBeVisible();

    // Settings › Memory & documents: settings only.
    await page.goto('/app-v2/settings/knowledge');
    await expect(page.getByRole('searchbox')).toHaveCount(0);
    const wiki = page.getByRole('region', {
      name: 'Markdown copy (Obsidian)',
      exact: true,
    });
    // A browser can't choose a folder: the page says where to.
    await expect(
      wiki.getByText('You choose it in the Row-Bot desktop app.'),
    ).toBeVisible();
    await expect(
      wiki.getByRole('button', { name: /^(Choose|Change)…$/ }),
    ).toHaveCount(0);
    await expect(
      wiki.getByRole('button', { name: 'More vault actions' }),
    ).toBeVisible();
    const memory = page.getByRole('switch', { name: 'Remember and recall' });
    const wasEnabled = await memory.isChecked();
    // The memory setting is reviewed by the server and applied in one step.
    await memory.click();
    await expect(memory).toBeChecked({ checked: !wasEnabled });
    await expect(
      page.getByText(wasEnabled ? 'Memory paused' : 'Memory on', {
        exact: true,
      }),
    ).toBeVisible();
    // Later specs share this fixture: put the setting back.
    await memory.click();
    await expect(memory).toBeChecked({ checked: wasEnabled });

    // Store-wide deletion lives in the collapsed Danger zone.
    const dangerZone = page.locator('.settings-danger-zone details');
    await expect(dangerZone).not.toHaveAttribute('open', '');
    await dangerZone.locator('summary').click();
    await expect(dangerZone).toHaveAttribute('open', '');
    const deleteAll = page.getByRole('button', {
      name: /Delete all memories/,
    });
    await expect(deleteAll).toBeEnabled();
    await deleteAll.click();
    await expect(
      page.getByRole('region', { name: 'Reviewed memory deletion' }),
    ).toContainText(`${total - 1} memories`);
    await page
      .getByRole('button', { name: 'Confirm permanent deletion' })
      .click();
    await expect(
      page.getByRole('button', { name: 'Delete all memories (0)' }),
    ).toBeDisabled();
  });
});

test('A ready update says Restart to update and restarts from Settings', async ({
  page,
  context,
}) => {
  test.skip(
    page.viewportSize()!.width < 768,
    'A phone has no sidebar or drawer (D1), where the indicator lives.',
  );
  await blockFixtureServiceWorkers(context);
  const engine = {
    phase: 'ready',
    version: '99.0.0',
    step: null,
    message: null as string | null,
    error: null,
    retryable: false,
    apply_when: null,
    full_installer_url: null,
    downloaded: 0,
    total: 0,
  };
  const snapshot = {
    schema_version: 1,
    revision: 'c'.repeat(64),
    channel: 'stable',
    current_version: '98.0.0',
    last_check: null,
    last_success: null,
    skipped_versions: [],
    available: {
      version: '99.0.0',
      channel: 'stable',
      published_at: '2026-10-11T12:00:00Z',
      notes: 'Synthetic release notes',
      html_url: 'https://github.com/example/row-bot/releases/tag/v99.0.0',
      asset_size: 1,
      verified_manifest: true,
    },
    dev_install: false,
    mode: 'self',
    auto_check: true,
    auto_download: true,
    engine,
    previous_version: null,
    legacy_install: false,
    host: null,
    active_work: [],
    held_back: null,
    feed_url: null,
  };
  const commands: Array<Record<string, unknown>> = [];
  await page.route('**/api/v1/monitor/attention', (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        problems: [],
        update: { version: '99.0.0', ready: true },
      },
    }),
  );
  // What the server reports: ready, then installing once Restart now is sent.
  let current: typeof snapshot = snapshot;
  await page.route('**/api/v1/system/updates', (route) =>
    route.fulfill({ json: current }),
  );
  await page.route('**/api/v1/system/updates/commands', async (route) => {
    const command = route.request().postDataJSON() as Record<string, unknown>;
    commands.push(command);
    current = {
      ...snapshot,
      engine: { ...engine, phase: 'applying', message: 'Restarting…' },
    };
    await route.fulfill({
      json: {
        schema_version: 1,
        command_id: command.command_id,
        status: 'completed',
        snapshot: current,
      },
    });
  });
  await page.goto('/app-v2/');
  // Below the desktop width the indicator is in the navigation drawer.
  if (page.viewportSize()!.width < 1024)
    await page.getByRole('button', { name: 'Toggle navigation' }).click();
  const pill = page.getByRole('link', {
    name: 'Restart to update to 99.0.0. Open Updates',
  });
  await expect(pill).toBeVisible();
  await pill.click();
  await expect(page).toHaveURL(/\/settings\/updates/);
  await expect(page.getByText('Version 99.0.0 is ready')).toBeVisible();
  await page
    .getByRole('button', { name: 'Restart now to install version 99.0.0' })
    .click();
  await expect(page.getByText('Installing version 99.0.0')).toBeVisible();
  expect(commands).toHaveLength(1);
  expect(commands[0]).toMatchObject({
    action: 'apply',
    version: '99.0.0',
    when: 'now',
    expected_revision: 'c'.repeat(64),
  });
});
