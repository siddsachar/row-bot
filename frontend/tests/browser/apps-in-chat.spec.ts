import type { BrowserContext, Page } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { signInPage } from './sign-in-helpers';
import {
  blockFixtureServiceWorkers,
  composer,
  fixtureState,
  newConversation,
} from './unified-helpers';

/*
 * Apps in chat (Phase 5): the agent suggests an app from the local catalog and
 * the person connects it in the chat, then Continue goes on; a tool step and
 * its approval name the app; @ focuses a message on it, + → Apps switches it
 * off for one chat, and an app that needs a sign-in waits in Home's Needs you.
 * Every service is a local fake; the model is scripted.
 */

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

// Also after a failure: the specs that follow share this server, and an app left signed out would need the person
// on their Home.
test.afterEach(async ({ page }, info) => {
  if (info.status !== 'skipped')
    await seed(page, '/__p5_fixture/apps/put-away');
});

async function send(page: Page, text: string) {
  await composer(page).fill(text);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
}

/** Sign in on the synthetic provider's page, which opens in its own tab. */
async function approveSignIn(
  context: BrowserContext,
  chat: Page,
  start: () => Promise<void>,
) {
  const page = await signInPage(context, chat, start);
  await page.getByRole('link', { name: 'Allow' }).click();
  await expect(
    page.getByText('Signed in to the synthetic service.'),
  ).toBeVisible();
  await page.close();
}

async function lastCall(page: Page) {
  const state = await fixtureState(page);
  return state.calls.at(-1) as unknown as {
    case: string;
    app_scope?: { focus: string[]; exclude_servers: string[] } | null;
  };
}

test('an app found in the chat connects there, names itself on its steps, and follows the chat', async ({
  page,
  context,
}, testInfo) => {
  test.skip(
    (testInfo.project.use.viewport?.width ?? 1440) < 768,
    'Desktop only (the nightly apps lane): the phone’s + sheet names it “Use an app”',
  );
  test.slow();
  await seed(page, '/__p5_fixture/apps');
  await blockFixtureServiceWorkers(context);
  await newConversation(page);

  // The agent suggests an app from the local catalog: the card shows it as the catalog does.
  await send(page, 'Find my meeting notes connect fixture Granola');
  const card = page.getByRole('group', { name: 'Apps to connect' });
  const granola = card.getByRole('listitem', { name: 'Granola', exact: true });
  await expect(granola).toContainText('by Granola');
  await assertNoOverflow(page);
  await screenshot(page, testInfo, 'chat-connect-card');

  // Connecting is the app's own consent sheet and plan, right in the chat.
  await granola.getByRole('button', { name: 'Connect', exact: true }).click();
  const consent = page.getByRole('dialog', { name: 'Connect Granola' });
  await expect(consent).toContainText('What you ask goes to mcp.granola.ai.');
  await consent
    .getByRole('radio', { name: /^Look things up and make changes/ })
    .check();
  await approveSignIn(context, page, () =>
    consent.getByRole('button', { name: 'Connect', exact: true }).click(),
  );
  const access = page.getByRole('dialog', {
    name: "Here's what Granola can do",
  });
  await access.getByRole('button', { name: 'Allow', exact: true }).click();
  const ready = card.getByRole('listitem', { name: 'Granola, Ready' });
  await expect(ready).toBeVisible();
  await screenshot(page, testInfo, 'chat-connect-ready');

  // Continue is the person's own message, in fixed words (an app's name can come from a third-party listing).
  await ready.getByRole('button', { name: 'Continue', exact: true }).click();
  await expect(
    page
      .getByRole('article', { name: 'Row-Bot message' })
      .getByText('Continuing with what you asked.', { exact: true })
      .first(),
  ).toBeVisible();

  // A step through the app shows its logo and name, and its change asks first, named too.
  await send(page, 'app tool fixture Granola');
  const approval = page.getByRole('complementary', {
    name: /Approval required for .* in Granola$/,
  });
  await expect(approval).toBeVisible();
  await expect(approval.locator('.app-icon')).toBeVisible();
  await page
    .getByText(/Used \d+ tools?/)
    .first()
    .click();
  await expect(page.locator('.activity-step-app').first()).toContainText(
    'Granola',
  );
  await screenshot(page, testInfo, 'chat-app-steps');
  await approval.getByRole('button', { name: 'Deny', exact: true }).click();
  await expect(
    page.getByText('You said no, so Row-Bot stopped there.').first(),
  ).toBeVisible();

  // @ lists the chat's apps; choosing one keeps the mention in the message.
  await composer(page).fill('Look this up in @Gra');
  const mentions = page.getByRole('listbox', { name: 'Mentions' });
  const mention = mentions
    .getByRole('group', { name: 'Apps' })
    .getByRole('option', { name: /^Granola/ });
  await expect(mention).toBeVisible();
  await screenshot(page, testInfo, 'chat-mention');
  await mention.click();
  await expect(composer(page)).toHaveValue('Look this up in @Granola ');

  // + → Apps switches it off for this chat only; a turn then leaves it out.
  await page.getByRole('button', { name: 'Add files and more' }).click();
  await page.getByRole('menuitem', { name: /^Apps/ }).click();
  const apps = page.getByRole('menu', { name: /^Apps/ });
  const toggle = apps.getByRole('menuitemcheckbox', { name: 'Granola' });
  await expect(toggle).toHaveAttribute('aria-checked', 'true');
  await expect(
    apps.getByRole('menuitem', { name: 'Find more apps' }),
  ).toBeVisible();
  await screenshot(page, testInfo, 'chat-apps-menu');
  await toggle.click();
  await expect(toggle).toHaveAttribute('aria-checked', 'false');
  await page.keyboard.press('Escape');
  await page.keyboard.press('Escape');
  await send(page, 'Granola is connected now');
  await expect
    .poll(async () => (await lastCall(page)).app_scope?.exclude_servers ?? [])
    .toHaveLength(1);

  // Signed out by the service: Home's Needs you offers its fix, one click away.
  await seed(page, '/__p5_fixture/apps/sign-out?name=granola');
  await page.goto('/app-v2/');
  const needs = page.getByRole('list', { name: 'Needs you' });
  await expect(needs.getByText('Sign in to Granola')).toBeVisible();
  await screenshot(page, testInfo, 'home-needs-you');
  await needs.getByRole('link', { name: 'Open Granola settings' }).click();
  await expect(page).toHaveURL(/\/settings\/apps\/item\?id=/);
  const fix = page.getByRole('dialog', { name: /Sign in again|Fix Granola/ });
  await expect(fix).toBeVisible();

  // Leave no app behind: other specs connect Granola on this same server.
  await page.keyboard.press('Escape');
  await expect(fix).toHaveCount(0);
  await page.getByRole('button', { name: 'More for Granola' }).click();
  await page.getByRole('menuitem', { name: 'Remove…' }).click();
  await page
    .getByRole('dialog')
    .getByRole('button', { name: 'Remove', exact: true })
    .click();
  await expect(page).toHaveURL(/settings\/apps$/);
});

test('accounts, channels and key tools are apps, set up in their own scoped settings', async ({
  page,
  context,
}, testInfo) => {
  await blockFixtureServiceWorkers(context);
  for (const [app, heading, editor] of [
    // A built-in way goes by its own name: one way to its app, not the app itself.
    ['google', 'Google account', 'How to set up Google'],
    ['telegram', 'Telegram channel', 'Telegram'],
    ['tavily', 'Tavily web search', 'Tavily web search'],
  ] as const) {
    await page.goto(`/app-v2/settings/apps/${app}`);
    if (app !== 'tavily') {
      // The only way to its app, not set up yet: it opens straight into
      // its owner's own page, scoped to it alone, and Back is the library.
      await expect(page).toHaveURL(/edit=1/);
      await expect(
        app === 'telegram'
          ? page.locator('details[open]').filter({ hasText: 'Telegram' })
          : page.getByText(editor).first(),
      ).toBeVisible();
      await expect(
        page.getByRole('link', { name: 'Back', exact: true }),
      ).toHaveAttribute('href', '/app-v2/settings/apps');
      await screenshot(page, testInfo, `app-${app}-settings`);
      continue;
    }
    await expect(
      page.getByRole('heading', { name: heading, exact: true, level: 3 }),
    ).toBeVisible();
    if (app === 'tavily') {
      // Tavily's hosted server is a way too: the page is the built-in web search tool, and the
      // others are folded under "Other ways to connect" (GH1).
      const others = page.locator('details.app-other-ways');
      await others.getByText('Other ways to connect', { exact: true }).click();
      await expect(
        others.getByRole('link', { name: /Tavily MCP Hosted/ }),
      ).toBeVisible();
      await screenshot(page, testInfo, `app-${app}`);
    }
    await expect(page.getByText(/Built in/).first()).toBeVisible();
    await page.getByRole('button', { name: 'Set up', exact: true }).click();
    await expect(page).toHaveURL(/edit=1/);
    // Its owner's own page, scoped to it alone.
    await expect(page.getByText(editor).first()).toBeVisible();
    await screenshot(page, testInfo, `app-${app}-settings`);
  }
  // The old pages open the apps, and so their setup.
  await page.goto('/app-v2/settings/channels#telegram');
  await expect(page).toHaveURL(/channel%3Atelegram&edit=1$/);
  await page.goto('/app-v2/settings/accounts#google');
  await expect(page).toHaveURL(/account%3Agoogle&edit=1$/);
});

test('connecting Slack offers its app and, beside it, the Slack channel to talk to Row-Bot from there', async ({
  page,
  context,
}, testInfo) => {
  await blockFixtureServiceWorkers(context);
  for (const [width, height, size] of [
    [1440, 900, 'desktop'],
    [390, 844, 'phone'],
  ] as const) {
    await page.setViewportSize({ width, height });
    await newConversation(page);
    await send(page, 'connect fixture Slack');
    const card = page.getByRole('group', { name: 'Apps to connect' });
    await expect(
      card.getByRole('listitem', { name: 'Slack', exact: true }),
    ).toBeVisible();
    const app = card.getByRole('listitem', { name: 'Slack', exact: true });
    await expect(app).toContainText('Slack workspace search');
    await expect(
      app.getByRole('button', { name: 'Connect', exact: true }),
    ).not.toHaveClass(/primary/);
    const channel = card.getByRole('listitem', { name: 'Slack channel' });
    await expect(channel).toContainText('Talk to Row-Bot from Slack.');
    // Part of Row-Bot: set up in its own settings.
    await expect(
      channel.getByRole('link', { name: 'Set up', exact: true }),
    ).toBeVisible();
    await assertNoOverflow(page);
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await screenshot(page, testInfo, `chat-connect-slack-${size}-${scheme}`);
    }
    await page.emulateMedia({ colorScheme: 'light' });
  }
});
