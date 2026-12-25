import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { openHomeTab } from './phone-helpers';
import {
  blockFixtureServiceWorkers,
  composer,
  newConversation,
} from './unified-helpers';

test.use({ serviceWorkers: 'allow' });
test.beforeEach(async ({ context, page }) => {
  await blockFixtureServiceWorkers(context);
  await page.addInitScript(() => {
    localStorage.setItem(
      'row-bot.appearance.v1',
      JSON.stringify({ version: 1, appearance: 'system' }),
    );
  });
});

const viewports = [
  { name: 'wide', width: 1440, height: 900 },
  { name: 'laptop', width: 1280, height: 720 },
  { name: 'tablet', width: 820, height: 1180 },
  { name: 'phone', width: 390, height: 844 },
  { name: 'small-phone', width: 360, height: 800 },
] as const;

test('conversation and Home keep their primary actions readable at every target size and theme', async ({
  page,
}, info) => {
  await newConversation(page);
  await expect(
    page.getByRole('heading', { name: 'What would you like to work on?' }),
  ).toBeVisible();
  const notice = page.getByRole('button', { name: 'Dismiss', exact: true });
  if (await notice.isVisible()) await notice.click();
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const theme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await expect(composer(page)).toBeVisible();
      await assertNoOverflow(page);
      await screenshot(page, info, `conversation-${viewport.name}-${theme}`);
    }
  }
  await page.setViewportSize(viewports[0]);
  await page.goto('/app-v2/');
  await expect(page.getByRole('tab', { name: 'Workflows' })).toBeVisible();
  for (const viewport of [viewports[0], viewports[3]]) {
    await page.setViewportSize(viewport);
    for (const theme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      for (const tab of [
        'Overview',
        'Workflows',
        'Knowledge',
        'Monitor',
        'Insights',
      ]) {
        // A phone has no sub-tabs (C1): each page opens from its address.
        await openHomeTab(page, tab);
        await page.locator('.home-view').evaluate((element) => {
          element.scrollTop = 0;
        });
        // A knowledge graph is pictured once its layout has settled.
        await expect(
          page.locator('.knowledge-network-shell[data-layout="settling"]'),
        ).toHaveCount(0);
        await assertNoOverflow(page);
        await screenshot(
          page,
          info,
          `home-${tab.toLowerCase()}-${viewport.name}-${theme}`,
        );
      }
    }
  }
});

test('workflow editor and Settings reflow at narrow and zoom-equivalent widths', async ({
  page,
}, info) => {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser fixture');
  const seed = await page.request.post('/__p4_fixture/tasks/empty', {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(seed.ok(), await seed.text()).toBe(true);
  await page.setViewportSize({ width: 900, height: 900 });
  await page.goto('/app-v2/?tab=workflows');
  await page.getByRole('button', { name: 'New workflow', exact: true }).click();
  const editor = page.getByRole('form', { name: 'Create task', exact: true });
  await expect(editor).toBeVisible();
  // Creation opens in the full-page editor, as editing does (B253).
  const view = page.getByRole('region', { name: 'Workflow editor' });
  const heading = view.getByRole('heading', { level: 1, name: 'New workflow' });
  await expect(heading).toBeVisible();
  // A phone edits workflows on the computer (C2, D11 A).
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole('region', { name: 'The workflow editor' }),
  ).toContainText('Open this on your computer');
  await assertNoOverflow(page);
  await screenshot(page, info, 'workflow-editor-phone');
  // 200% zoom of a 1440px window is phone width too: the same notice.
  await page.setViewportSize({ width: 720, height: 900 });
  await expect(
    page.getByRole('region', { name: 'The workflow editor' }),
  ).toContainText('Open this on your computer');
  await assertNoOverflow(page);
  await screenshot(page, info, 'workflow-editor-200-percent-reflow');
  await page.goto('/app-v2/settings/models');
  await expect(
    page.getByRole('heading', { name: 'Models' }).last(),
  ).toBeVisible();
  await assertNoOverflow(page);
  await screenshot(page, info, 'settings-models-200-percent-reflow');
  await page.setViewportSize({ width: 1152, height: 900 });
  await page.emulateMedia({ forcedColors: 'active', reducedMotion: 'reduce' });
  await assertNoOverflow(page);
  await screenshot(
    page,
    info,
    'settings-models-high-contrast-125-percent-reflow',
  );
});

test('all Settings leaves remain routed and reflow at desktop and phone sizes', async ({
  page,
}, info) => {
  test.setTimeout(180_000);
  const leaves = [
    'preferences',
    'appearance',
    'buddy',
    'models',
    'voice',
    'knowledge',
    'documents',
    'tracker',
    'tools',
    'skills',
    'apps',
    'system',
    'access',
    'updates',
    'data',
  ];
  const headings: Record<string, string> = {
    // A phone's header row says Buddy & Proactive (C3).
    buddy: 'Buddy(?: & Proactive)?',
    knowledge: 'Memory & documents',
    access: 'Devices & remote access',
  };
  for (const viewport of [viewports[0], viewports[3]]) {
    await page.setViewportSize(viewport);
    for (const theme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      for (const leaf of leaves) {
        await page.goto(`/app-v2/settings/${leaf}`);
        await expect(
          page
            .getByRole('heading', {
              name: new RegExp(`^${headings[leaf] ?? leaf}$`, 'i'),
            })
            .last(),
        ).toBeVisible();
        await assertNoOverflow(page);
        await screenshot(
          page,
          info,
          `settings-${leaf}-${viewport.name}-${theme}`,
        );
      }
    }
  }
});

test('Setup Center remains readable and reachable across themes and viewports', async ({
  page,
}, info) => {
  for (const viewport of viewports) {
    await page.setViewportSize(viewport);
    for (const theme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await page.goto('/app-v2/setup');
      await expect(
        page.getByRole('heading', { name: 'Setup Center', exact: true }),
      ).toBeVisible();
      await assertNoOverflow(page);
      await accessibility(page, info, `setup-${viewport.name}-${theme}`);
      await screenshot(page, info, `setup-${viewport.name}-${theme}`);
    }
  }
});
