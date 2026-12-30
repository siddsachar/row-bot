import type { APIRequestContext, Page } from '@playwright/test';
import {
  test,
  expect,
  accessibility,
  assertNoOverflow,
  screenshot,
  writeEvidence,
} from './evidence';
import { openFixture, type FixtureWindow } from './fixture';
import {
  captureSurface,
  openSeedConversation,
  publicHandshake,
} from './surface-helpers';

type FixtureState = { calls: unknown[]; external_calls: number };

/**
 * The model calls this server has seen. A shard's specs share one server, and
 * an earlier spec's calls stay in the list, so a test compares against the
 * count before it starts (CI, 13 Dec).
 */
async function fixtureState(request: APIRequestContext): Promise<FixtureState> {
  const response = await request.get('/__p1_fixture/state', {
    headers: { 'x-fixture-token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN! },
  });
  expect(response.ok()).toBe(true);
  return (await response.json()) as FixtureState;
}

for (const appearance of ['light', 'dark'] as const) {
  test(`shell bootstrap, accessible hierarchy and blue ${appearance}`, async ({
    page,
  }, testInfo) => {
    await page.addInitScript((mode) => {
      localStorage.setItem(
        'row-bot.appearance.v1',
        JSON.stringify({
          version: 1,
          appearance: mode,
          accent: 'blue',
          density: 'comfortable',
          reduce_transparency: false,
        }),
      );
    }, appearance);
    await openFixture(page);
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    await expect(page.locator('html')).toHaveAttribute('data-accent', 'blue');
    // The shell's preferences entry point is the Settings link (appearance
    // included): in the sidebar or its collapsed rail on desktop, and in the
    // navigation drawer below the desktop width.
    const compact = testInfo.project.use.viewport!.width < 1024;
    const drawer = page.getByRole('dialog', { name: 'Conversations' });
    if (compact)
      await page
        .getByRole('button', { name: 'Toggle navigation', exact: true })
        .click();
    const settings = page.getByRole('link', { name: 'Settings', exact: true });
    await expect(settings).toBeVisible();
    // Settings opens on Models beside its list, or on the list on a phone (D6).
    await expect(settings).toHaveAttribute('href', /\/settings$/);
    if (compact) {
      await page.keyboard.press('Escape');
      await expect(drawer).toHaveCount(0);
    }
    const proof = await page.evaluate(() => {
      const fixture = (window as FixtureWindow).__ROW_BOT_FIXTURE__;
      return {
        status: fixture.controller.getSnapshot().status,
        commands: fixture.transport.counters.commands,
        stateContainsCsrf:
          'csrf_token' in (fixture.controller.getSnapshot().handshake ?? {}),
        persisted: { ...localStorage },
        session: { ...sessionStorage },
        mountedConversations: document.querySelectorAll(
          '[data-testid="conversation-workspace"]',
        ).length,
      };
    });
    expect(proof.commands).toBe(0);
    expect(proof.stateContainsCsrf).toBe(false);
    expect(proof.mountedConversations).toBe(1);
    expect(
      JSON.stringify({ persisted: proof.persisted, session: proof.session }),
    ).not.toMatch(/csrf|authorization|session_token|launch_secret/i);
    await writeEvidence(testInfo, 'bootstrap-and-storage', proof);
    await assertNoOverflow(page);
    await accessibility(page, testInfo, `shell-${appearance}-axe`);
    await screenshot(page, testInfo, `shell-blue-${appearance}`);
  });
}

test('forged pywebview or native global cannot enable native authority', async ({
  page,
}, testInfo) => {
  await page.addInitScript(() => {
    Object.assign(window, {
      pywebview: {
        api: {
          native_client_dispatch: () => {
            throw new Error('Forged bridge was invoked');
          },
        },
      },
      __ROW_BOT_NATIVE_CLIENT__: {
        dispatch: () => {
          throw new Error('Forged native endpoint was invoked');
        },
      },
      native_available: true,
    });
  });
  await openFixture(page);
  const result = await page.evaluate(async () => {
    const platform = (window as FixtureWindow).__ROW_BOT_FIXTURE__.platform;
    // Both wait for a bridge that never binds, then say so.
    const [discovery, managedWindow] = await Promise.all([
      platform.discover(),
      platform.managedWindow('/app-v2/'),
    ]);
    return { discovery, managedWindow };
  });
  // Taken for a desktop window, it never binds: nothing native runs, and it
  // says it is reconnecting instead of posing as either platform (B238).
  expect(result.discovery).toEqual({
    status: 'unavailable',
    reason: 'native_reconnecting',
  });
  expect(result.managedWindow).toEqual({
    status: 'unavailable',
    reason: 'native_reconnecting',
  });
  await writeEvidence(testInfo, 'forged-native-proof', result);
});

for (const scenario of [
  'incompatible',
  'unauthorized',
  'disconnected',
] as const) {
  test(`${scenario} bootstrap preserves a truthful safe recovery state`, async ({
    page,
  }, testInfo) => {
    await openFixture(page, scenario);
    const state = await page.evaluate(() => {
      const fixture = (window as FixtureWindow).__ROW_BOT_FIXTURE__;
      return {
        snapshot: fixture.controller.getSnapshot(),
        counters: fixture.transport.counters,
      };
    });
    expect(state.snapshot.error?.message).toBeTruthy();
    if (scenario === 'disconnected') {
      // A server that doesn't answer while this device is online mends itself:
      // the calm notice, not the error (R12).
      expect(state.snapshot.status).toBe('reconnecting');
      await expect(page.getByText('Reconnecting…')).toBeVisible();
    } else {
      expect(state.snapshot.status).toBe(scenario);
      await expect(
        page.getByText(state.snapshot.error!.message, { exact: true }),
      ).toBeVisible();
    }
    expect(state.counters.commands).toBe(0);
    expect(state.counters.active).toBe(0);
    if (scenario !== 'disconnected') {
      expect(state.snapshot.handshake).toBeNull();
      expect(state.snapshot.projection).toBeNull();
    }
    await assertNoOverflow(page);
    await accessibility(page, testInfo, `${scenario}-axe`);
    await screenshot(page, testInfo, `${scenario}-recovery`);
    await writeEvidence(testInfo, 'safe-state', state);
  });
}

test('real host bootstrap uses the accepted API and causes no provider work', async ({
  page,
  request,
}, testInfo) => {
  const callsBefore = (await fixtureState(request)).calls.length;
  await page.goto('/app-v2/');
  await expect(
    page.getByRole('heading', { name: 'Home', exact: true }),
  ).toBeVisible();
  const compact = testInfo.project.use.viewport!.width < 1024;
  if (compact)
    await page
      .getByRole('button', { name: 'Toggle navigation', exact: true })
      .click();
  await expect(
    page
      .getByRole('navigation', { name: 'Workspace navigation', exact: true })
      .getByRole('button', { name: 'Phase 1 conversation A', exact: true }),
  ).toBeVisible();
  await expect(
    page
      .getByRole('navigation', { name: 'Workspace navigation', exact: true })
      .getByRole('button', { name: 'Phase 1 conversation B', exact: true }),
  ).toBeVisible();
  if (compact) await page.keyboard.press('Escape');
  expect(await page.evaluate(() => '__ROW_BOT_FIXTURE__' in window)).toBe(
    false,
  );
  const state = await fixtureState(request);
  expect(state.calls.slice(callsBefore)).toEqual([]);
  expect(state.external_calls).toBe(0);
  await writeEvidence(testInfo, 'real-host-no-provider-calls', state);
  await assertNoOverflow(page);
  await accessibility(page, testInfo, 'real-host-axe');
  await screenshot(page, testInfo, 'real-host-shell');
});

test('real host on this computer stays connected when the browser goes offline (#568)', async ({
  page,
  context,
  request,
}, testInfo) => {
  const callsBefore = (await fixtureState(request)).calls.length;
  let realEventRequests = 0;
  let acceptedSubscriptions = 0;
  let acknowledgements = 0;
  let lastRead = Date.now();
  page.on('request', (request) => {
    const pathname = new URL(request.url()).pathname;
    if (pathname === '/api/v1/events') realEventRequests += 1;
    else if (pathname.startsWith('/api/')) lastRead = Date.now();
  });
  page.on('response', (response) => {
    if (response.status() !== 200) return;
    const pathname = new URL(response.url()).pathname;
    if (pathname === '/api/v1/conversations/p1-browser-a/subscriptions')
      acceptedSubscriptions += 1;
    if (/^\/api\/v1\/subscriptions\/[^/]+\/ack$/.test(pathname))
      acknowledgements += 1;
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
  await page
    .getByRole('button', { name: 'Phase 1 conversation A', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: 'Phase 1 conversation A', exact: true }),
  ).toBeVisible();
  await expect(page.locator('.connection-status')).toHaveText('Connected');
  await expect.poll(() => acceptedSubscriptions).toBe(1);
  await expect.poll(() => acknowledgements).toBe(1);
  await expect.poll(() => realEventRequests).toBe(1);
  expect(await page.evaluate(() => '__ROW_BOT_FIXTURE__' in window)).toBe(
    false,
  );
  // The page has opened: the reads after its first screen (Buddy's look,
  // Proactive) have gone, so the outage below catches only what it makes.
  await expect
    .poll(() => Date.now() - lastRead, { timeout: 15_000, intervals: [100] })
    .toBeGreaterThanOrEqual(1_000);
  // A read the page happens to make during the outage (the composer, the
  // queue) fails as any request would offline.
  testInfo.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature: 'Failed to load resource: net::ERR_INTERNET_DISCONNECTED',
      count: 4,
      upTo: true,
      owner: 'Real host offline recovery',
      fixture: 'context.setOffline(true) for the outage window',
    }),
  });
  // A Wi-Fi drop makes the browser report offline, but Row-Bot on this
  // computer is still there: the page keeps its session and its stream.
  const wentOffline = page.evaluate(
    () =>
      new Promise<void>((resolve) =>
        addEventListener('offline', () => setTimeout(resolve, 250), {
          once: true,
        }),
      ),
  );
  await context.setOffline(true);
  try {
    await wentOffline;
    await expect(page.locator('.connection-status')).toHaveText('Connected');
    await expect(
      page.getByRole('alert').getByText('Connection interrupted', {
        exact: true,
      }),
    ).toHaveCount(0);
    await screenshot(page, testInfo, 'real-host-offline');
  } finally {
    await context.setOffline(false);
  }
  await expect(page.locator('.connection-status')).toHaveText('Connected');
  // No new handshake or subscription: the same stream carried on.
  expect(acceptedSubscriptions).toBe(1);
  expect(realEventRequests).toBe(1);
  await expect(
    page.getByRole('heading', { name: 'Phase 1 conversation A', exact: true }),
  ).toBeVisible();
  if (compact)
    await page
      .getByRole('button', { name: 'Toggle navigation', exact: true })
      .click();
  await expect(
    page.getByRole('button', { name: 'Phase 1 conversation B', exact: true }),
  ).toBeVisible();
  if (compact) await page.keyboard.press('Escape');
  const state = await fixtureState(request);
  expect(state.calls.slice(callsBefore)).toEqual([]);
  expect(state.external_calls).toBe(0);
  await writeEvidence(testInfo, 'real-host-recovery-no-producer-work', {
    state,
    acceptedSubscriptions,
    acknowledgements,
    realEventRequests,
    method:
      'Real API subscription and acknowledgement responses plus initiated SSE requests before and after browser offline; idle SSE response reporting can wait for the first heartbeat.',
  });
  await screenshot(page, testInfo, 'real-host-recovered');
});

test('localhost desktop uses the unified shell with separate authority and presentation capabilities', async ({
  page,
}, testInfo) => {
  test.skip(
    testInfo.project.name !== 'chromium-desktop',
    'The desktop presentation window is 1440x900 Chromium.',
  );
  await openSeedConversation(page);
  const handshake = await publicHandshake(page);
  expect(handshake.authenticationKind).toBe('local_owner');
  expect(handshake.compatibility).toBe('current');
  expect(handshake.applicationCapabilities.length).toBeGreaterThan(0);
  expect(handshake.presentationCapabilities).toEqual(['panels', 'responsive']);
  expect(handshake.nativeProofRequired).toBe(true);
  expect(
    handshake.applicationCapabilities.some((capability) =>
      capability.startsWith('viewport.'),
    ),
  ).toBe(false);
  expect(
    handshake.presentationCapabilities.some((capability) =>
      capability.startsWith('native:'),
    ),
  ).toBe(false);
  await expect(
    page.getByRole('textbox', { name: 'Message', exact: true }),
  ).toBeVisible();
  await writeEvidence(testInfo, 'public-capability-separation', handshake);
  await captureSurface(page, testInfo, 'localhost-desktop-conversation');
});

test('authenticated browser presentation has no ambient native authority', async ({
  page,
}, testInfo) => {
  test.skip(
    testInfo.project.name !== 'chromium-desktop',
    'The desktop presentation window is 1440x900 Chromium.',
  );
  await page.addInitScript(() => {
    Object.assign(window, {
      pywebview: { api: { native_client_dispatch: () => 'forged' } },
      native_available: true,
    });
  });
  await openFixture(page);
  const result = await page.evaluate(async () => {
    const fixture = (window as FixtureWindow).__ROW_BOT_FIXTURE__;
    const snapshot = fixture.controller.getSnapshot();
    return {
      status: snapshot.status,
      authenticationKind: snapshot.handshake?.authentication_kind,
      // Both wait for a bridge that never binds, then say so.
      ...(await Promise.all([
        fixture.platform.discover(),
        fixture.platform.managedWindow('/app-v2/'),
      ]).then(([platform, managedWindow]) => ({ platform, managedWindow }))),
      commandCount: fixture.transport.counters.commands,
      ambientNativeGlobal: '__ROW_BOT_NATIVE_CLIENT__' in window,
    };
  });
  expect(result.status).toBe('ready');
  // A forged pywebview global makes it wait for a desktop bridge that never
  // comes: nothing native runs, and it says it is reconnecting (B238).
  expect(result.platform).toEqual({
    status: 'unavailable',
    reason: 'native_reconnecting',
  });
  expect(result.managedWindow).toEqual({
    status: 'unavailable',
    reason: 'native_reconnecting',
  });
  expect(result.commandCount).toBe(0);
  expect(result.ambientNativeGlobal).toBe(false);
  await writeEvidence(testInfo, 'remote-browser-presentation', {
    ...result,
    scope:
      'Deterministic browser presentation fixture. Paired-cookie issuance, exact-origin authentication and revocation are covered by the access/API subsystem tests because this loopback desktop runner is deliberately local-owner authenticated.',
  });
  await captureSurface(page, testInfo, 'remote-desktop-browser-surface');
});

test.describe('what a window loads before Home shows', () => {
  test.use({ serviceWorkers: 'block' });

  test('the code of other screens is not in it', async ({ page }) => {
    const html = await (await page.request.get('/app-v2/')).text();
    const script = html.match(/src="([^"]*\/assets\/index-[^"]+\.js)"/)?.[1];
    expect(script).toBeTruthy();
    const { byteLength } = await (await page.request.get(script!)).body();
    // 1.4 MB in December 2026; 2.2 MB with every screen's code.
    expect(byteLength).toBeLessThan(1_600_000);
  });

  test('the code that comes after it adds no stylesheet to the window', async ({
    page,
  }) => {
    const html = await (await page.request.get('/app-v2/')).text();
    const first = [
      ...html.matchAll(/<link rel="stylesheet"[^>]*href="([^"]+)"/g),
    ]
      .map((link) => link[1])
      .sort();
    // The settings screen's code, which brought a stylesheet of its own,
    // comes after the first screen.
    const later = page.waitForResponse((response) =>
      /\/assets\/SettingRoute-[^/]+\.js$/.test(response.url()),
    );
    await page.goto('/app-v2/');
    await expect(
      page.getByRole('heading', { name: 'Home', exact: true }),
    ).toBeVisible();
    const styles = await page.locator('style').count();
    await later;
    // A stylesheet added now lays the whole window out again.
    const shown = await page.evaluate(() =>
      [...document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]')]
        .map((link) => new URL(link.href).pathname)
        .sort(),
    );
    expect(shown).toEqual(first);
    expect(await page.locator('style').count()).toBe(styles);
  });

  test('a tab pressed before its code has come keeps Home until it has', async ({
    page,
  }, testInfo) => {
    test.skip(
      testInfo.project.use.viewport!.width < 1024,
      'A phone goes between these screens from its tab bar',
    );
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    await page.route('**/assets/KnowledgeHome-*.js', async (route) => {
      await held;
      await route.continue();
    });
    await page.goto('/app-v2/');
    await page.getByRole('tab', { name: 'Knowledge', exact: true }).click();
    await expect(page).toHaveURL(/tab=knowledge/);
    // Home stays as it was: no empty page, no spinner in its place.
    const panel = (name: string) => page.getByRole('tabpanel', { name });
    await expect(panel('Overview')).toBeVisible();
    await expect(page.getByText('Opening Home')).toHaveCount(0);
    release();
    await expect(panel('Knowledge')).toBeVisible();
  });
});

test('a page left while its code still comes never says that it couldn’t load', async ({
  page,
}) => {
  await page.addInitScript(() => {
    setInterval(() => {
      if (document.body?.innerText.includes('couldn’t load'))
        sessionStorage.setItem('said', 'yes');
    }, 20);
  });
  let leaving = false;
  const slowly = (ms: number) => new Promise((done) => setTimeout(done, ms));
  // Settings' code is still on its way, and so is the page opened instead of it.
  await page.route(
    /\/assets\/(SettingRoute|SettingsShell)-[^/]+\.js$/,
    async (route) => {
      if (!leaving) await slowly(3_000);
      // Cut off meanwhile: there is no one to answer.
      await route.continue().catch(() => undefined);
    },
  );
  await page.route('**/app-v2/', async (route) => {
    if (leaving && route.request().isNavigationRequest()) await slowly(1_000);
    await route.continue();
  });
  await page.goto('/app-v2/settings/models', { waitUntil: 'commit' });
  await expect(page.getByLabel('Opening view')).toBeVisible();
  leaving = true;
  await page.goto('/app-v2/');
  await expect(
    page.getByRole('heading', { name: 'Home', exact: true }),
  ).toBeVisible();
  expect(await page.evaluate(() => sessionStorage.getItem('said'))).toBeNull();
});

test.describe('one of the scripts Row-Bot starts with does not load', () => {
  test.use({ consoleJudged: false });
  // The app's own entry imports it, so nothing of the app has run.
  const START_SCRIPT = '**/assets/vendor-*.js';
  const failed = (page: Page) =>
    page.getByText('Your workspace didn’t open', { exact: true });

  /** Counts the times the page opened, by itself or not. */
  function countOpenings(page: Page): () => number {
    let opened = 0;
    page.on('request', (request) => {
      if (request.isNavigationRequest() && request.frame() === page.mainFrame())
        opened += 1;
    });
    return () => opened;
  }

  test('once: Row-Bot opens by itself, at the same place, and stays open', async ({
    page,
  }) => {
    const openings = countOpenings(page);
    await page.route(START_SCRIPT, (route) =>
      openings() === 1 ? route.abort() : route.continue(),
    );
    const place = '/app-v2/?tab=learning&view=model';
    await page.goto(place);
    await expect(
      page.getByRole('heading', { name: 'Learning', exact: true }),
    ).toBeVisible({ timeout: 15_000 });
    await expect(page).toHaveURL(place);
    expect(openings()).toBe(2);
    await expect(failed(page)).toHaveCount(0);

    // Open and working: a script that fails now is no reason to reload it.
    await page.evaluate(
      () =>
        new Promise<void>((resolve) => {
          const script = document.createElement('script');
          script.type = 'module';
          script.src = '/app-v2/assets/vendor-missing0.js';
          script.addEventListener('error', () => setTimeout(resolve, 1_000));
          document.head.append(script);
        }),
    );
    expect(openings()).toBe(2);
    await expect(
      page.getByRole('heading', { name: 'Learning', exact: true }),
    ).toBeVisible();
  });

  test('every time: it says so, and Try again opens it once it can', async ({
    page,
  }, testInfo) => {
    const openings = countOpenings(page);
    await page.route(START_SCRIPT, (route) => route.abort());
    await page.goto('/app-v2/');
    await expect(failed(page)).toBeVisible();
    expect(openings()).toBe(2);
    const again = page.getByRole('button', { name: 'Try again', exact: true });
    for (const [size, viewport] of [
      ['desktop', { width: 1440, height: 900 }],
      ['phone', { width: 390, height: 844 }],
    ] as const) {
      await page.setViewportSize(viewport);
      for (const scheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: scheme });
        const before = openings();
        await again.click();
        // One press opens the page once: it never goes on reloading.
        await expect.poll(openings).toBe(before + 1);
        await expect(page.locator('html')).toHaveAttribute(
          'data-theme',
          scheme,
        );
        await expect(failed(page)).toBeVisible();
        await captureSurface(page, testInfo, `start-failed-${size}-${scheme}`);
        expect(openings()).toBe(before + 1);
      }
    }
    await page.unroute(START_SCRIPT);
    await again.click();
    await expect(page.getByRole('main').first()).toBeVisible({
      timeout: 15_000,
    });
    await expect(failed(page)).toHaveCount(0);
  });

  test('the desktop Buddy’s page opens by itself too, with no words', async ({
    page,
  }) => {
    const openings = countOpenings(page);
    await page.route(START_SCRIPT, (route) =>
      openings() === 1 ? route.abort() : route.continue(),
    );
    await page.goto('/app-v2/buddy-overlay?fixture=normal');
    await expect.poll(openings).toBe(2);
    await expect(page.locator('#root > *').first()).toBeAttached({
      timeout: 15_000,
    });
    await expect(failed(page)).toHaveCount(0);
  });
});
