import { test, expect, screenshot, writeEvidence } from './evidence';
import {
  openFixture,
  type FixtureWindow,
  stableConversationMarker,
  assertConversationMarker,
} from './fixture';
import { openPanel, readLayout } from './panel-helpers';
import { fixtureState, headerAction } from './unified-helpers';

test('an open panel and its instance survive a same-size browser refresh', async ({
  page,
}, testInfo) => {
  await openFixture(page);
  await openPanel(page, 'Activity preview');
  const before = await readLayout(page);
  await page.reload();
  await expect(
    page
      .locator('.sample-panel:visible')
      .getByRole('heading', { name: 'Activity preview', exact: true }),
  ).toBeVisible();
  const after = await readLayout(page);
  expect(after.panels).toEqual(before.panels);
  expect(after.activePanelId).toBe(before.activePanelId);
  expect(
    await page.evaluate(
      () =>
        (window as FixtureWindow).__ROW_BOT_FIXTURE__.transport.counters
          .commands,
    ),
  ).toBe(0);
  await screenshot(page, testInfo, 'panel-restored-after-refresh');
  await writeEvidence(testInfo, 'same-size-panel-persistence', {
    before,
    after,
  });
});

test('compact Back stays on the conversation after refresh while retaining the panel', async ({
  page,
}, testInfo) => {
  test.skip(
    testInfo.project.use.viewport!.width >= 1024,
    'Compact tab Back persistence applies below the desktop breakpoint.',
  );
  await openFixture(page);
  await openPanel(page, 'Activity preview');
  const before = await readLayout(page);
  await page
    .getByRole('button', { name: 'Back to conversation', exact: true })
    .click();
  await expect(page.getByTestId('conversation-workspace')).toBeVisible();
  await expect
    .poll(async () => (await readLayout(page)).activePanelId)
    .toBeNull();
  await page.reload();
  await expect(page.getByTestId('conversation-workspace')).toBeVisible();
  await expect(
    page.getByRole('region', { name: 'Compact panel', exact: true }),
  ).toHaveCount(0);
  const after = await readLayout(page);
  expect(after.activePanelId).toBeNull();
  expect(after.panels).toEqual(before.panels);
  await screenshot(page, testInfo, 'compact-back-persisted');
  await writeEvidence(testInfo, 'compact-back-persistence', { before, after });
});

test('version-zero layout migrates, clamps obsolete sizes and resets from the command palette', async ({
  page,
}, testInfo) => {
  const width = testInfo.project.use.viewport!.width;
  const size = width >= 1024 ? 'desktop' : width >= 768 ? 'tablet' : 'phone';
  await page.addInitScript((size) => {
    const key = `row-bot:layout:v1:local:${size}`;
    if (!localStorage.getItem(key))
      localStorage.setItem(
        key,
        JSON.stringify({
          version: 0,
          navigation: 278,
          side: 99999,
          bottom: 1,
          panels: [
            {
              instance_id: 'panel-7',
              descriptor: {
                panel_kind: 'fake.activity',
                title: 'Migrated activity',
              },
              placement: 'side',
              visibility: 'visible',
            },
          ],
          activePanelId: 'panel-7',
        }),
      );
  }, size);
  await page.goto('/app-v2/conversations/conversation-a?fixture=normal');
  await expect(
    page
      .locator('.sample-panel:visible')
      .getByRole('heading', { name: 'Migrated activity', exact: true }),
  ).toBeVisible();
  const migrated = await readLayout(page);
  expect(migrated.version).toBe(2);
  expect(migrated.navigation.size).toBe(278);
  expect(migrated.side.size).toBeGreaterThanOrEqual(320);
  expect(migrated.side.size).toBeLessThanOrEqual(720);
  expect(migrated.bottom.size).toBe(160);
  expect(migrated.panels[0].instance_id).toBe('panel-7');
  await screenshot(page, testInfo, 'version-zero-layout-migrated');
  // On a phone the restored panel covers the conversation and its header.
  const back = page.getByRole('button', {
    name: 'Back to conversation',
    exact: true,
  });
  if (await back.isVisible()) await back.click();
  await headerAction(page, 'Workspace commands');
  const commands = page.getByRole('dialog', {
    name: 'Workspace commands',
    exact: true,
  });
  await commands
    .getByRole('searchbox', { name: 'Find a workspace command', exact: true })
    .fill('Reset layout');
  expect((await readLayout(page)).panels).toHaveLength(1);
  // The reset runs at once, without a confirmation, and closes the palette.
  await commands
    .getByRole('option', { name: 'Reset layout', exact: true })
    .click();
  await expect(commands).toHaveCount(0);
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  await expect.poll(async () => (await readLayout(page)).panels.length).toBe(0);
  await expect(page.getByTestId('conversation-workspace')).toBeVisible();
  const reset = await readLayout(page);
  // The fresh-layout reference width (layout.test.tsx).
  expect(reset.navigation.size).toBe(300);
  expect(
    await page.evaluate(
      () =>
        (window as FixtureWindow).__ROW_BOT_FIXTURE__.transport.counters
          .commands,
    ),
  ).toBe(0);
  await writeEvidence(testInfo, 'migration-and-explicit-reset', {
    migrated,
    reset,
    producerCommands: 0,
  });
});

test.describe('browser lifecycle', () => {
  // Routing intercepts all WebKit requests internally, including unload keepalive.
  // Actual browser lifecycle checks use the host's strict CSP and observation.
  test.use({ nativeNetwork: true });

  test('persisted page suspension resumes one observer without disposing the workspace', async ({
    page,
  }, testInfo) => {
    await openFixture(page);
    if (testInfo.project.use.viewport!.width < 1024)
      await page
        .getByRole('button', { name: 'Toggle navigation', exact: true })
        .click();
    await page
      .getByRole('button', { name: 'A place for your ideas', exact: true })
      .click();
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (window as FixtureWindow).__ROW_BOT_FIXTURE__.transport.counters
              .streams,
        ),
      )
      .toBe(1);
    await stableConversationMarker(page);
    await page.evaluate(() =>
      window.dispatchEvent(
        new PageTransitionEvent('pagehide', { persisted: true }),
      ),
    );
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (window as FixtureWindow).__ROW_BOT_FIXTURE__.transport.counters
              .streams,
        ),
      )
      .toBe(0);
    await page.evaluate(() =>
      window.dispatchEvent(
        new PageTransitionEvent('pageshow', { persisted: true }),
      ),
    );
    await expect
      .poll(() =>
        page.evaluate(
          () =>
            (window as FixtureWindow).__ROW_BOT_FIXTURE__.transport.counters
              .streams,
        ),
      )
      .toBe(1);
    const result = await page.evaluate(() => {
      const { controller, transport } = (window as FixtureWindow)
        .__ROW_BOT_FIXTURE__;
      return {
        status: controller.getSnapshot().status,
        selected: controller.getSnapshot().selectedConversationId,
        counters: transport.counters,
      };
    });
    expect(result.status).toBe('ready');
    expect(result.selected).toBe('conversation-a');
    expect(result.counters.active).toBe(1);
    expect(result.counters.commands).toBe(0);
    await assertConversationMarker(page);
    await writeEvidence(testInfo, 'persisted-pagehide-pageshow', {
      ...result,
      method:
        'Explicit persisted PageTransitionEvents exercise the page lifecycle contract; actual browser BFCache eligibility is recorded separately.',
    });
  });

  test('actual browser Back returns to a usable real workspace', async ({
    page,
  }, testInfo) => {
    let acceptedSubscriptions = 0;
    page.on('response', (response) => {
      const path = new URL(response.url()).pathname;
      if (
        response.request().method() === 'POST' &&
        path.startsWith('/api/v1/conversations/') &&
        path.endsWith('/subscriptions') &&
        response.status() === 200
      )
        acceptedSubscriptions += 1;
    });
    // Other specs in the same fixture run add calls; Back must add none.
    const baseline = await fixtureState(page);
    await page.addInitScript(() => {
      Object.assign(window, { __QA_PAGE_SHOW__: [] as boolean[] });
      window.addEventListener('pageshow', (event) => {
        (
          window as Window & typeof globalThis & { __QA_PAGE_SHOW__: boolean[] }
        ).__QA_PAGE_SHOW__.push(event.persisted);
      });
    });
    await page.goto('/app-v2/');
    await expect(
      page.getByRole('heading', { name: 'Home', exact: true }),
    ).toBeVisible();
    const compact = testInfo.project.use.viewport!.width < 1024;
    if (compact)
      await page
        .getByRole('button', { name: 'Toggle navigation', exact: true })
        .click();
    const initialSubscription = page.waitForResponse(
      (response) =>
        response.request().method() === 'POST' &&
        new URL(response.url()).pathname ===
          '/api/v1/conversations/p1-browser-a/subscriptions' &&
        response.status() === 200,
    );
    // Earlier specs on this fixture add chats, which can push it past the
    // sidebar's preview: open the whole list when it isn't among the rows.
    const nav = page.getByRole('navigation', {
      name: 'Workspace navigation',
      exact: true,
    });
    const row = nav.getByRole('button', {
      name: 'Phase 1 conversation A',
      exact: true,
    });
    const showAll = nav.getByRole('button', { name: 'Show all', exact: true });
    await expect(row.or(showAll).first()).toBeVisible();
    if (!(await row.isVisible())) await showAll.click();
    // The whole list comes a page at a time, as it is scrolled.
    await nav.hover();
    await expect(async () => {
      if (!(await row.isVisible())) await page.mouse.wheel(0, 5_000);
      await expect(row).toBeVisible({ timeout: 1_000 });
    }).toPass({ timeout: 20_000 });
    await row.click();
    await expect(
      page.getByRole('heading', {
        name: 'Phase 1 conversation A',
        exact: true,
      }),
    ).toBeVisible();
    await expect.poll(() => acceptedSubscriptions).toBe(1);
    await initialSubscription;
    await page.goto('/readyz');
    await page.goBack();
    await expect(page.getByTestId('conversation-workspace')).toBeVisible();
    await expect(page.locator('.connection-status')).toHaveText('Connected');
    const pageShows = await page.evaluate(
      () =>
        (window as Window & typeof globalThis & { __QA_PAGE_SHOW__: boolean[] })
          .__QA_PAGE_SHOW__,
    );
    if (pageShows.includes(true)) {
      await expect(
        page.getByRole('heading', {
          name: 'Phase 1 conversation A',
          exact: true,
        }),
      ).toBeVisible();
    }
    if (compact)
      await page
        .getByRole('button', { name: 'Toggle navigation', exact: true })
        .click();
    const other = nav.getByRole('button', {
      name: 'Phase 1 conversation B',
      exact: true,
    });
    await expect(other.or(showAll).first()).toBeVisible();
    if (!(await other.isVisible())) await showAll.click();
    await expect(other).toBeVisible();
    const state = await fixtureState(page);
    expect(state.calls).toEqual(baseline.calls);
    expect(state.external_calls).toBe(baseline.external_calls);
    await writeEvidence(testInfo, 'actual-browser-back', {
      pageShows,
      bfcacheUsed: pageShows.includes(true),
      state,
      acceptedSubscriptions,
    });
  });
});
