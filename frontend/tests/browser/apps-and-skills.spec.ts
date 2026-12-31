import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import {
  blockFixtureServiceWorkers,
  composer,
  fixtureState,
} from './unified-helpers';
import { onPhone, PHONES } from './phone-helpers';
import { signInPage } from './sign-in-helpers';
import type { BrowserContext, Page, TestInfo } from '@playwright/test';

// One desktop pass, as CI runs it: these journeys connect and remove apps on
// one shared fixture server, so a phone pass after it would find the desktop
// pass's apps. The phone's Apps pages are covered in capability-surfaces.
test.beforeEach(({ page: _page }, info) => {
  test.skip(
    info.project.name !== 'chromium-desktop',
    'One desktop pass over the shared apps fixture',
  );
});

// Also after a failure: the specs that follow share this server, and an app left on that can't connect any more
// would be one more thing that needs the person on their Home.
test.afterEach(async ({ page }, info) => {
  if (info.status !== 'skipped')
    await seed(page, '/__p5_fixture/apps/put-away');
});

/** Phase 3 journeys: every network effect is a local fake; clicks and dialogs are counted. */
function headers() {
  const origin = new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin;
  return {
    'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
    'X-Fixture-Origin': origin,
    Origin: origin,
  };
}

async function seed(page: Page, path: string) {
  const response = await page.request.post(path, { headers: headers() });
  expect(response.ok()).toBe(true);
}

/** Counts in-app clicks and dialogs for the complexity budget. */
function budget(page: Page) {
  let clicks = 0;
  let dialogs = 0;
  return {
    click: async (target: ReturnType<Page['locator']>) => {
      clicks += 1;
      await target.click();
    },
    dialog: () => {
      dialogs += 1;
      return page.getByRole('dialog');
    },
    report: (info: TestInfo, name: string) => {
      void info.attach(`${name}-budget`, {
        body: JSON.stringify({ clicks, dialogs }),
        contentType: 'application/json',
      });
      return { clicks, dialogs };
    },
  };
}

async function openApps(
  page: Page,
  context: BrowserContext,
  path = '/app-v2/settings/apps',
) {
  await blockFixtureServiceWorkers(context);
  await page.goto(path);
  await expect(
    page.getByRole('region', { name: /^(Apps|Skills)$/ }),
  ).toBeVisible();
}

/** A console line a test causes on purpose (a missing item, an injected outage). */
function expectConsoleError(fixture: string, signature: string) {
  test.info().annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      owner: 'apps-and-skills',
      fixture,
      signature,
      count: 1,
      upTo: true,
    }),
  });
}

async function find(page: Page, query: string) {
  await page
    .getByRole('searchbox', { name: /^Search (apps|skills)$/ })
    .fill(query);
}

async function checkLayout(page: Page, info: TestInfo, name: string) {
  await assertNoOverflow(page);
  await accessibility(page, info, name);
  await screenshot(page, info, name);
}

/** Sign in on the synthetic provider's page, which opens in its own tab. */
async function approveSignIn(
  context: BrowserContext,
  app: Page,
  start: () => Promise<void>,
) {
  const page = await signInPage(context, app, start);
  await page.getByRole('link', { name: 'Allow' }).click();
  await expect(
    page.getByText('Signed in to the synthetic service.'),
  ).toBeVisible();
  await page.close();
}

test('connect a hosted app with sign-in, then turn it off and remove it', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/apps');
  await openApps(page, context);
  const steps = budget(page);
  await find(page, 'linear');
  await steps.click(page.getByRole('link', { name: /^Linear/ }));
  await expect(
    page.getByRole('heading', { name: 'Linear', exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText(/What you ask goes to mcp\.linear\.app/),
  ).toBeVisible();
  await steps.click(page.getByRole('button', { name: 'Connect', exact: true }));
  const consent = steps.dialog();
  await expect(consent).toHaveAccessibleName('Connect Linear');
  await expect(
    consent.getByText('You sign in to Linear in your browser.'),
  ).toBeVisible();
  // Looking things up is the default, in the words of the permissions Linear documents: changes are a choice.
  await expect(
    consent.getByRole('radio', {
      name: /^Look things up Read your workspace\. It can’t create and change items\./,
    }),
  ).toBeChecked();
  await checkLayout(page, info, 'apps-consent');
  await approveSignIn(context, page, () =>
    steps.click(consent.getByRole('button', { name: 'Connect', exact: true })),
  );
  const access = steps.dialog();
  await expect(access).toHaveAccessibleName("Here's what Linear can do");
  await expect(
    access.locator('summary', { hasText: 'Looks things up' }),
  ).toBeVisible();
  await expect(
    access.locator('summary', { hasText: 'Always needs approval' }),
  ).toBeVisible();
  // Asked once, in the consent: the sheet shows that choice rather than asking again.
  await expect(access.getByRole('radio')).toHaveCount(0);
  await expect(
    access.getByText(/looks things up only, as you chose/),
  ).toBeVisible();
  await checkLayout(page, info, 'apps-access');
  await steps.click(access.getByRole('button', { name: 'Allow', exact: true }));
  await expect(
    page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
  ).toBeVisible();
  await expect(page).toHaveURL(/settings\/apps\/item\?id=mcp%3A/);
  const counted = steps.report(info, 'hosted-connect');
  expect(counted.clicks).toBeLessThanOrEqual(4);
  expect(counted.dialogs).toBeLessThanOrEqual(2);
  await expect(
    page.getByRole('button', { name: 'Try it', exact: true }),
  ).toBeVisible();
  await expect(page.getByText(/1 of 3 actions on · Read only/)).toBeVisible();
  await checkLayout(page, info, 'apps-detail-ready');

  await page.getByRole('button', { name: 'More for Linear' }).click();
  await page.getByRole('menuitem', { name: 'Turn off' }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Turn off', exact: true })
    .click();
  await expect(page.getByText('Off', { exact: true })).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Turn on', exact: true }),
  ).toBeVisible();

  await page.getByRole('button', { name: 'More for Linear' }).click();
  await page.getByRole('menuitem', { name: 'Remove…' }).click();
  const remove = page.getByRole('dialog');
  await expect(remove).toHaveAccessibleName('Remove Linear');
  await expect(remove.getByRole('button', { name: 'Cancel' })).toBeFocused();
  await expect(
    remove.getByRole('button', { name: 'Remove', exact: true }),
  ).toHaveClass(/danger/);
  await checkLayout(page, info, 'apps-remove');
  // Cleanup is part of what is agreed: the switch follows a fresh review.
  const cleanup = remove.getByRole('switch', {
    name: 'Also delete saved keys and data',
  });
  await cleanup.click();
  await expect(cleanup).toBeChecked();
  await remove.getByRole('button', { name: 'Remove', exact: true }).click();
  await expect(page).toHaveURL(/settings\/apps$/);
  await expect(page.getByRole('heading', { name: 'Your apps' })).toHaveCount(0);
});

test('an app that pages its tools gets them all, and says when it offers more than Row-Bot can use', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/apps?more_tools=1100');
  try {
    await openApps(page, context);
    await find(page, 'linear');
    await page.getByRole('link', { name: /^Linear/ }).click();
    await page.getByRole('button', { name: 'Connect', exact: true }).click();
    await approveSignIn(context, page, () =>
      page
        .getByRole('dialog')
        .getByRole('button', { name: 'Connect', exact: true })
        .click(),
    );
    const access = page.getByRole('dialog');
    await expect(access).toHaveAccessibleName("Here's what Linear can do");
    await access.getByRole('button', { name: 'Allow', exact: true }).click();
    await expect(
      page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
    ).toBeVisible();
    const note = page.getByText(
      /Linear offers more tools than Row-Bot can use: it has the first 1000, and this list shows 256\./,
    );
    await expect(note).toBeVisible();
    await note.scrollIntoViewIfNeeded();
    await checkLayout(page, info, 'apps-more-tools');
    await page.setViewportSize({ width: 390, height: 844 });
    await expect(note).toBeVisible();
    await note.scrollIntoViewIfNeeded();
    await checkLayout(page, info, 'apps-more-tools-phone');
  } finally {
    // The next journey connects Linear afresh, with its three tools.
    await page.setViewportSize({ width: 1440, height: 900 });
    await seed(page, '/__p5_fixture/apps');
    await page.getByRole('button', { name: 'More for Linear' }).click();
    await page.getByRole('menuitem', { name: 'Remove…' }).click();
    const remove = page.getByRole('dialog');
    await remove
      .getByRole('switch', { name: 'Also delete saved keys and data' })
      .click();
    await remove.getByRole('button', { name: 'Remove', exact: true }).click();
    await expect(page).toHaveURL(/settings\/apps$/);
  }
});

test('connect an API-key app with one pasted key', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/apps');
  await openApps(page, context);
  const steps = budget(page);
  await find(page, 'coda');
  await steps.click(page.getByRole('link', { name: /^Coda/ }));
  await steps.click(page.getByRole('button', { name: 'Connect', exact: true }));
  const consent = steps.dialog();
  await expect(consent.getByText(/You paste a key/)).toBeVisible();
  await steps.click(
    consent.getByRole('button', { name: 'Connect', exact: true }),
  );
  const key = page.getByLabel('API key');
  await expect(key).toHaveAttribute('type', 'password');
  await key.fill('synthetic-coda-key');
  await steps.click(
    page.getByRole('button', { name: 'Continue', exact: true }),
  );
  await steps.click(
    steps.dialog().getByRole('button', { name: 'Allow', exact: true }),
  );
  await expect(
    page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
  ).toBeVisible();
  const counted = steps.report(info, 'api-key-connect');
  expect(counted.clicks).toBeLessThanOrEqual(5);
  await expect(page.getByText('Saved in your system keychain')).toBeVisible();
  await expect(page.getByText('synthetic-coda-key')).toHaveCount(0);
});

test('fix sign-in after stopping half way', async ({ page, context }, info) => {
  await seed(page, '/__p5_fixture/apps');
  await openApps(page, context, '/app-v2/settings/apps/notion');
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  const signIn = await signInPage(context, page, () =>
    page
      .getByRole('dialog')
      .getByRole('button', { name: 'Connect', exact: true })
      .click(),
  );
  await signIn.close(); // Closed without signing in.
  await expect(
    page.getByText('Finish signing in to Notion in your browser.', {
      exact: false,
    }),
  ).toBeVisible();
  await checkLayout(page, info, 'apps-stepper-sign-in');
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  await expect(page).toHaveURL(/settings\/apps\/item\?id=mcp%3A/);
  await expect(page.getByText('Sign in needed', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await approveSignIn(context, page, () =>
    page
      .getByRole('dialog')
      .getByRole('button', { name: 'Sign in', exact: true })
      .click(),
  );
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Allow', exact: true })
    .click();
  await expect(
    page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
  ).toBeVisible();
});

test('a sign-in allowed only in part says so, and signing in again allows more', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/apps');
  const asked = 'pages:read pages:write comments:read';
  for (const granted of ['pages:read comments:read', asked])
    await seed(
      page,
      `/__p5_fixture/apps/grant?${new URLSearchParams({ asked, granted })}`,
    );
  await openApps(page, context, '/app-v2/settings/apps/asana');
  const dialog = page.getByRole('dialog');
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await approveSignIn(context, page, () =>
    dialog.getByRole('button', { name: 'Connect', exact: true }).click(),
  );
  await dialog.getByRole('button', { name: 'Allow', exact: true }).click();
  await expect(page.getByText('Not allowed: Pages write')).toBeVisible();
  await checkLayout(page, info, 'apps-sign-in-part');
  await approveSignIn(context, page, () =>
    page.getByRole('button', { name: 'Sign in again to allow more' }).click(),
  );
  await expect(page.getByText('Not allowed: Pages write')).toHaveCount(0);
  const allowed = page.locator('summary', {
    hasText: 'Allowed when you signed in',
  });
  await expect(allowed).toContainText('3');
  await allowed.click();
  await expect(page.getByText('Pages write', { exact: true })).toBeVisible();
});

test('using credits is left out of looking things up unless it is ticked, and then asks first', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/apps?credits=true');
  const asked = 'pages:read comments:read text_to_speech';
  await seed(
    page,
    `/__p5_fixture/apps/grant?${new URLSearchParams({ asked, granted: asked })}`,
  );
  await openApps(page, context, '/app-v2/settings/apps/sentry');
  const dialog = page.getByRole('dialog');
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  const speech = dialog.getByRole('checkbox', { name: 'Make speech' });
  await expect(speech).not.toBeChecked();
  await speech.check();
  await dialog
    .locator('summary', { hasText: 'What Row-Bot asks Sentry for' })
    .click();
  await expect(
    dialog.getByText('Uses your credits', { exact: true }),
  ).toBeVisible();
  await expect(
    dialog.getByText('Change your pages', { exact: true }),
  ).toHaveCount(0);
  await checkLayout(page, info, 'apps-credits-consent');
  await approveSignIn(context, page, () =>
    dialog.getByRole('button', { name: 'Connect', exact: true }).click(),
  );
  await expect(
    dialog.getByText(/You allowed it to use your credits/),
  ).toBeVisible();
  // Stopped here, setup carries on from what was allowed: nothing left to tick, and Allow finishes it.
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.getByRole('button', { name: 'Continue setup' }).click();
  await expect(dialog.getByText(/You’re signed in already/)).toBeVisible();
  await expect(dialog.getByRole('checkbox')).toHaveCount(0);
  await checkLayout(page, info, 'apps-signed-in-already');
  await dialog.getByRole('button', { name: 'Continue setup' }).click();
  await expect(
    dialog.getByText(/You allowed it to use your credits/),
  ).toBeVisible();
  await dialog.getByRole('button', { name: 'Allow', exact: true }).click();
  await expect(
    page.locator('summary', { hasText: 'Uses credits' }),
  ).toBeVisible();
});

test('add a skill turns it on and Try it only drafts', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p4_fixture/integration-skills');
  await openApps(page, context, '/app-v2/settings/skills');
  const steps = budget(page);
  await find(page, 'writing');
  await steps.click(page.getByRole('link', { name: /^Browser writing/ }));
  await steps.click(page.getByRole('button', { name: 'Add', exact: true }));
  const consent = steps.dialog();
  await expect(
    consent.getByText(/Adds the skill and turns it on/),
  ).toBeVisible();
  await steps.click(consent.getByRole('button', { name: 'Add', exact: true }));
  await expect(
    page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
  ).toBeVisible();
  const counted = steps.report(info, 'add-skill');
  expect(counted.clicks).toBeLessThanOrEqual(3);
  await expect(
    page.getByText('/browser-writing', { exact: true }),
  ).toBeVisible();
  const inside = page.locator('summary', { hasText: "What's inside" });
  await expect(inside).toContainText('2 files');
  await inside.click();
  await expect(page.getByText('references/checklist.txt')).toBeVisible();
  await checkLayout(page, info, 'skills-detail');
  const before = (await fixtureState(page)).calls.length;
  await page.getByRole('button', { name: 'Try it', exact: true }).click();
  await expect(composer(page)).toHaveValue('/browser-writing ');
  expect((await fixtureState(page)).calls.length).toBe(before);
});

test('a package brings its own app and finishes setup in one plan', async ({
  page,
  context,
}, info) => {
  await openApps(
    page,
    context,
    '/app-v2/settings/apps/item?id=plugin%3Abundled%3Alocal-text-tools',
  );
  await page.getByRole('button', { name: 'Add', exact: true }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Add', exact: true })
    .click();
  // What the package runs and may do is shown before anything is added.
  await expect(
    page.getByText('Asks to run programs on this computer.'),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(page).toHaveURL(
    /settings\/apps\/item\?id=plugin%3A[a-z-]*local-text-tools/,
  );
  const included = page.getByRole('region', { name: 'Included' });
  await expect(included.getByRole('link').nth(1)).toBeVisible();
  await page
    .getByRole('button', { name: 'Continue setup', exact: true })
    .click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Continue setup', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: 'Continue setup', exact: true }),
  ).toHaveCount(0);
  await checkLayout(page, info, 'apps-package');
  await included
    .getByRole('link')
    .filter({ hasText: /connection|text-stats|local/i })
    .first()
    .click();
  await expect(page.getByText(/Installed as part of/)).toBeVisible();
});

test('legacy links land on Apps, Skills, one item or Advanced', async ({
  page,
  context,
}) => {
  expectConsoleError(
    'a legacy link to a skill that is not added',
    'Failed to load resource: the server responded with a status of 404 (Not Found)',
  );
  await blockFixtureServiceWorkers(context);
  for (const [from, to] of [
    [
      '/app-v2/settings/integrations?type=skill&tab=discover',
      /\/settings\/skills$/,
    ],
    ['/app-v2/settings/integrations?type=mcp&tab=my', /\/settings\/apps$/],
    [
      '/app-v2/settings/integrations?type=mcp&view=catalogs',
      /\/settings\/apps\?view=advanced$/,
    ],
    [
      '/app-v2/settings/integrations?tab=my&type=skill&selected=skill%3Abrowser-writing',
      /\/settings\/skills\/browser-writing$/,
    ],
    ['/app-v2/settings/mcp#mcp-servers', /\/settings\/apps$/],
    ['/app-v2/settings/mcp#mcp-runtimes', /\/settings\/apps\?view=advanced$/],
    ['/app-v2/settings/plugins#plugin-marketplace', /\/settings\/apps$/],
    [
      '/app-v2/settings/skills#public-skills',
      /\/settings\/skills#public-skills$/,
    ],
  ] as const) {
    await page.goto(from);
    await expect(page).toHaveURL(to);
  }
  await expect(
    page.getByRole('searchbox', { name: 'Search skills' }),
  ).toBeVisible();
});

test('pending and unavailable catalogs explain themselves and offer a way on', async ({
  page,
  context,
}, info) => {
  expectConsoleError(
    'an injected catalog outage',
    'Failed to load resource: the server responded with a status of 503 (Service Unavailable)',
  );
  await blockFixtureServiceWorkers(context);
  let calls = 0;
  await page.route(
    '**/api/v1/integrations/items?*scope=catalog*',
    async (route) => {
      calls += 1;
      if (calls === 1)
        return route.fulfill({
          status: 503,
          contentType: 'application/json',
          body: JSON.stringify({ code: 'dependency_unavailable', status: 503 }),
        });
      const response = await route.fetch();
      const body = await response.json();
      body.sources = [
        {
          source: 'official',
          status: 'pending',
          message: '',
          fetched_at: null,
        },
      ];
      return route.fulfill({ response, json: body });
    },
  );
  await page.goto('/app-v2/settings/apps');
  await expect(page.getByRole('alert')).toContainText("Couldn't load apps");
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(
    page.getByText('Preparing the app catalog…', { exact: false }),
  ).toBeVisible();
  await page.unroute('**/api/v1/integrations/items?*scope=catalog*');
  await find(page, 'zzzz-no-such-app');
  await expect(
    page.getByRole('heading', { name: /No apps match/ }),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Refresh catalogs' }).first(),
  ).toBeVisible();
  await checkLayout(page, info, 'apps-empty');
});

test('Apps works with the keyboard and names everything for screen readers', async ({
  page,
  context,
}, info) => {
  await openApps(page, context);
  await page.getByRole('searchbox', { name: 'Search apps' }).focus();
  await page.keyboard.type('context7');
  // The search's own result: the list shown before it goes as the results come, and the focus with it.
  const card = page
    .getByRole('region', { name: 'Best match' })
    .getByRole('link', { name: /^Context7/ });
  await expect(card).toBeVisible();
  await card.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { name: 'Context7' })).toBeFocused();
  await page.getByRole('button', { name: 'Connect', exact: true }).focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: 'Connect', exact: true }),
  ).toBeFocused();
  await checkLayout(page, info, 'apps-context7-detail');
  await page.goto('/app-v2/settings/apps');
  await expect(page.getByRole('heading', { name: 'Featured' })).toBeVisible();
  await checkLayout(page, info, 'apps-home');
  const viewport = page.viewportSize()!;
  await page.setViewportSize({ width: 320, height: 800 });
  await assertNoOverflow(page);
  await screenshot(page, info, 'apps-home-320');
  await page.setViewportSize(viewport);
});

test('Chat apps lists the apps Row-Bot can chat through, and nothing else', async ({
  page,
  context,
}, info) => {
  await openApps(page, context);
  await page
    .getByRole('group', { name: 'Categories' })
    .getByRole('button', { name: 'Chat apps' })
    .click();
  await expect(page).toHaveURL(/category=chat/);
  const all = page.getByRole('region', { name: 'All apps' });
  await expect(all.getByRole('link', { name: /^Telegram/ })).toBeVisible();
  await expect(all.getByRole('link', { name: /^Discord/ })).toBeVisible();
  await expect(all.getByRole('link', { name: /^GitHub/ })).toHaveCount(0);
  await views(page, info, 'apps-chat-apps');
});

/** Light and dark evidence of one view, and 320 px where the view is a page of its own. */
async function views(page: Page, info: TestInfo, name: string, narrow = false) {
  await checkLayout(page, info, `${name}-light`);
  await page.emulateMedia({ colorScheme: 'dark' });
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark');
  await assertNoOverflow(page);
  await screenshot(page, info, `${name}-dark`);
  await page.emulateMedia({ colorScheme: 'light' });
  if (narrow) {
    const viewport = page.viewportSize()!;
    await page.setViewportSize({ width: 320, height: 800 });
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}-320`);
    await page.setViewportSize(viewport);
  }
}

test('GitHub is one card, and its token goes only to the keychain', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/connect-anything');
  await openApps(page, context);
  await find(page, 'send email');
  await expect(
    page
      .getByRole('link')
      .filter({ hasText: /Resend/ })
      .first(),
  ).toBeVisible();
  await views(page, info, 'p4-search-send-email', true);
  await find(page, 'github');
  const card = page.getByRole('link', { name: /^GitHub/ }).first();
  await expect(card).toBeVisible();
  await views(page, info, 'p4-search-github', true);
  await card.click();
  await expect(
    page.getByRole('heading', { name: 'GitHub', exact: true }),
  ).toBeVisible();
  // GitHub's card opens Row-Bot's own sign-in (GH1); GitHub's servers are its other ways.
  await expect(
    page.getByRole('button', { name: 'Sign in with GitHub' }),
  ).toBeVisible();
  await page.getByText('Other ways to connect', { exact: true }).click();
  const ways = page.locator('details', { hasText: 'Other ways to connect' });
  await expect(ways.getByText('GitHub with your own OAuth app')).toBeVisible();
  await expect(
    ways.getByText('GitHub MCP Server on this computer'),
  ).toBeVisible();
  await views(page, info, 'p4-github-detail', true);
  // The token way: GitHub's hosted server.
  await ways
    .getByRole('link')
    .filter({ hasNotText: /own OAuth app|on this computer/ })
    .first()
    .click();
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Connect', exact: true })
    .click();
  const token = page.getByLabel('Personal access token');
  await expect(token).toHaveAttribute('type', 'password');
  await expect(page.getByLabel('Read only')).toHaveValue('true');
  await expect(
    page.getByRole('link', { name: 'Where do I get this?' }),
  ).toHaveAttribute(
    'href',
    'https://github.com/settings/personal-access-tokens/new',
  );
  await views(page, info, 'p4-inputs', true);
  await token.fill('synthetic-github-token');
  await page.getByRole('button', { name: 'Continue', exact: true }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Allow', exact: true })
    .click();
  await expect(
    page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
  ).toBeVisible();
  await expect(page.getByText('synthetic-github-token')).toHaveCount(0);

  // Its settings stay editable: the saved token is never shown, blank keeps it.
  const settings = page
    .getByRole('article', { name: 'GitHub' })
    .getByRole('region', { name: 'Settings', exact: true });
  await expect(settings).toContainText(/Read only\s*Yes/);
  await settings
    .getByRole('button', { name: 'Change settings', exact: true })
    .click();
  const form = page.getByRole('dialog', { name: 'Settings for GitHub' });
  const saved = form.getByLabel('Personal access token (optional)');
  await expect(saved).toHaveValue('');
  await expect(saved).toHaveAttribute('placeholder', '••••••••');
  await form.getByLabel('Read only').selectOption('false');
  await views(page, info, 'p5-change-settings', true);
  await form.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByText('Settings saved.')).toBeVisible();
  await expect(settings).toContainText(/Read only\s*No/);
  await expect(page.getByText('synthetic-github-token')).toHaveCount(0);

  // Your apps lists it once, with its way, down to a narrow phone.
  await openApps(page, context);
  const yours = page.getByRole('region', { name: 'Your apps' });
  await expect(yours.getByRole('link', { name: /^GitHub/ })).toHaveCount(1);
  await views(page, info, 'p5-your-apps', true);
});

test('a server that asks to sign in when first checked signs in before anything else', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/connect-anything');
  await openApps(page, context);
  await page.getByRole('button', { name: 'Add from link or file' }).click();
  await page
    .getByRole('textbox', { name: /^Link/ })
    .fill('https://signs-in.example.test/mcp');
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Continue', exact: true })
    .click();
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  const consent = page.getByRole('dialog');
  await expect(
    consent.getByText(/asks, you sign in to it in your browser/),
  ).toBeVisible();
  const provider = await signInPage(context, page, () =>
    consent.getByRole('button', { name: 'Connect', exact: true }).click(),
  );
  await expect(
    page.getByText(/Finish signing in to .* in your browser/),
  ).toBeVisible();
  await views(page, info, 'p4-detected-sign-in');
  await provider.getByRole('link', { name: 'Allow' }).click();
  await provider.close();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Allow', exact: true })
    .click();
  await expect(
    page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
  ).toBeVisible();
});

test('a local app shows exactly what it installs, then waits for its program', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/connect-anything');
  await openApps(page, context);
  await page
    .getByRole('link', { name: /^Blender Build/ })
    .first()
    .click();
  await page
    .getByRole('button', { name: /^(Continue setup|Turn on|Connect)$/ })
    .click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: /^(Continue setup|Turn on|Connect)$/ })
    .click();
  await expect(
    page.getByText('fixture-blender-bridge 1.0.0').first(),
  ).toBeVisible();
  await page.getByText('Exactly what will be installed').click();
  await expect(page.locator('.plan-review-items code').first()).toContainText(
    'sha512-',
  );
  await views(page, info, 'p4-runtime-consent', true);
  await page.getByRole('button', { name: 'Install', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Check again' })).toBeVisible();
  await expect(
    page.getByText('Open Blender 5.1 with its MCP add-on, then check again.'),
  ).toBeVisible();
  await views(page, info, 'p4-local-app-check', true);
  await seed(page, '/__p5_fixture/connect-anything/program');
  await page.getByRole('button', { name: 'Check again' }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Allow', exact: true })
    .click();
  await expect(
    page.getByTestId('conversation-pane').getByText('Ready', { exact: true }),
  ).toBeVisible();
});

test('a picked bundle is checked, reviewed and asks for its own settings', async ({
  page,
  context,
}, info) => {
  await seed(page, '/__p5_fixture/connect-anything');
  await openApps(page, context);
  const bundle = await (
    await page.request.get('/__p5_fixture/connect-anything/bundle', {
      headers: headers(),
    })
  ).json();
  await page.getByRole('button', { name: 'Add from link or file' }).click();
  await page.getByLabel('Or choose a file').setInputFiles({
    name: bundle.name,
    mimeType: 'application/zip',
    buffer: Buffer.from(bundle.data, 'base64'),
  });
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Continue', exact: true })
    .click();
  await expect(
    page.getByRole('heading', { name: /field-notes|Field notes/ }),
  ).toBeVisible();
  await views(page, info, 'p4-mcpb-import', true);
  await page.getByRole('button', { name: 'Connect', exact: true }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Connect', exact: true })
    .click();
  await expect(
    page.getByText(/Not signed, so Row-Bot can't tell who made it/),
  ).toBeVisible();
  await views(page, info, 'p4-mcpb-review');
  await page.getByRole('button', { name: 'Install', exact: true }).click();
  await expect(page.getByLabel('Notes key')).toHaveAttribute(
    'type',
    'password',
  );
  await expect(page.getByLabel('Notes folder (optional)')).toHaveValue('notes');
});

/** The ⋯ menu is beside the app's name, which wraps; a main button is a pill below, beside who made it. */
async function phoneHeader(page: Page, name: string, main?: string) {
  const heading = page.getByRole('heading', { name, exact: true });
  const menu = page.getByRole('button', { name: `More for ${name}` });
  await expect(heading).toBeVisible();
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 });
    await assertNoOverflow(page);
    const title = (await heading.boundingBox())!;
    const about = (await heading.locator('..').boundingBox())!;
    const more = (await menu.boundingBox())!;
    expect(Math.min(more.width, more.height)).toBeGreaterThanOrEqual(44);
    expect(more.x).toBeGreaterThanOrEqual(title.x + title.width);
    expect(more.x + more.width).toBeLessThanOrEqual(width);
    const middle = more.y + more.height / 2;
    expect(middle).toBeGreaterThan(about.y);
    expect(middle).toBeLessThan(about.y + about.height);
    if (!main) continue;
    const button = (await page
      .getByRole('article')
      .getByRole('button', { name: main, exact: true })
      .boundingBox())!;
    // A pill under the header: at the end of the line that says who made it, or under that line on a small phone.
    expect(button.y).toBeGreaterThanOrEqual(more.y + more.height);
    expect(button.y).toBeGreaterThanOrEqual(about.y + about.height);
    expect(button.height).toBeGreaterThanOrEqual(44);
    expect(button.width).toBeLessThan(width * 0.6);
    if (width === 390)
      expect(button.x + button.width).toBeGreaterThan(width - 24);
    expect(button.x + button.width).toBeLessThanOrEqual(width);
  }
}

test.describe('on a phone', () => {
  onPhone(PHONES[1]!);

  test("an app's menu stays beside its name, however long", async ({
    page,
    context,
  }) => {
    await seed(page, '/__p5_fixture/connect-anything');
    await openApps(page, context);
    await page
      .getByRole('link', { name: /^Blender Build/ })
      .first()
      .click();
    const long = 'Blender for Architecture, Engineering and Construction Teams';
    // Earlier journeys leave this app in a state of their own: the page shows the one it's given here.
    for (const [name, label] of [
      ['Blender', 'Continue setup'],
      [long, 'Continue setup'],
      [long, ''],
    ] as const) {
      const item = (url: URL) => url.pathname.endsWith('/integrations/detail');
      await page.route(item, async (route) => {
        const response = await route.fetch();
        const text = await response.text();
        const view = JSON.parse(
          text.replaceAll(/"name": ?"Blender"/g, `"name":"${name}"`),
        );
        view.plan = null;
        view.entry.blockers = [];
        view.entry.next_action = {
          kind: label ? 'continue_setup' : 'none',
          label,
        };
        await route.fulfill({ response, json: view });
      });
      await page.reload();
      await phoneHeader(page, name, label);
      await page.unroute(item);
    }
  });
});
