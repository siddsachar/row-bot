import type { Page } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';
import {
  composer,
  conversationState,
  dismissContext,
  fixtureState,
  newConversation,
  revealContext,
} from './unified-helpers';

/*
 * Phase 11 · do it by conversation: setup cards, Connect cards, slash
 * commands with arguments, goals that run, and Stop keeping the reply so far.
 * Paste and drop are covered by Conversation.test.tsx, and Stop and Message
 * for delegated agents by DelegatedActivity.test.tsx and
 * test_delegated_activity.py. The fixture scripts the model; every server
 * owner (goals, approvals, runs, uploads) is real.
 */

async function send(page: Page, text: string) {
  await composer(page).fill(text);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
}

test('a tool the work needs asks to be turned on, in the chat', async ({
  page,
}, testInfo) => {
  await newConversation(page);
  await send(page, 'Search the web for tide tables setup fixture');
  const card = page.getByRole('complementary', {
    name: 'Turn on Web Search',
    exact: true,
  });
  await expect(card).toContainText('Turn on Web Search?');
  await expect(card).toContainText('Row-Bot needs Web Search for this.');
  await expect(card.getByRole('button', { name: 'More choices' })).toHaveCount(
    0,
  );
  await screenshot(page, testInfo, 'setup-card');
  await card.getByRole('button', { name: 'Turn on', exact: true }).click();
  await expect(
    page.getByText('Synthetic approval resumed.', { exact: true }),
  ).toBeVisible();
});

test('a folder the work needs is chosen on a card in the chat (B277), from Row-Bot’s workspace folder in a browser (F19)', async ({
  page,
}, testInfo) => {
  const prepared = await page.request.post('/__s6_fixture/workspace', {
    headers: fixtureHeaders(),
  });
  expect(prepared.ok()).toBe(true);
  try {
    await newConversation(page);
    await send(page, 'Work on my tide app folder fixture');
    const card = page.getByRole('complementary', {
      name: 'Use an existing folder',
      exact: true,
    });
    // A browser has no folder picker for this computer: the card offers
    // Row-Bot's workspace folder instead, folder by folder.
    await expect(card).not.toContainText('desktop app');
    const browser = card.getByRole('region', { name: 'Choose a code folder' });
    await browser
      .getByRole('button', { name: 'Projects', exact: true })
      .click();
    await expect(
      browser.getByRole('button', {
        name: 'tide-app, Git repository',
        exact: true,
      }),
    ).toBeVisible();
    await screenshot(page, testInfo, 'folder-card');
    await browser
      .getByRole('button', { name: 'tide-app, Git repository', exact: true })
      .click();
    await browser
      .getByRole('button', { name: 'Use tide-app', exact: true })
      .click();
    await expect(
      page.getByText('Synthetic approval resumed.', { exact: true }),
    ).toBeVisible();
  } finally {
    const reset = await page.request.post('/__s6_fixture/reset', {
      headers: fixtureHeaders(),
    });
    expect(reset.ok()).toBe(true);
  }
});

test('an app the work needs shows a Connect card that opens its consent sheet', async ({
  page,
}, testInfo) => {
  await newConversation(page);
  // The publisher line waits for the app's catalog details; a busy fixture server answered them 8 s late.
  const details = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/integrations/detail',
  );
  // Figma: no other spec in this fixture backend connects it (an app already added gets no Connect card).
  await send(page, 'Find my design file connect fixture Figma');
  expect((await details).ok()).toBe(true);
  const card = page.getByRole('group', {
    name: 'Apps to connect',
    exact: true,
  });
  const figma = card.getByRole('listitem', { name: 'Figma', exact: true });
  // The card names the app as Row-Bot's catalog knows it.
  await expect(figma).toContainText('by Figma');
  await screenshot(page, testInfo, 'connect-card');
  await figma.getByRole('button', { name: 'Connect', exact: true }).click();
  // Connecting is the app's own consent sheet, right in the chat.
  const sheet = page.getByRole('dialog', {
    name: 'Connect Figma',
    exact: true,
  });
  await expect(sheet).toContainText('What you ask goes to mcp.figma.com.');
  await sheet.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(sheet).toHaveCount(0);
});

test('slash commands run with their argument instead of reaching the model', async ({
  page,
}, testInfo) => {
  const conversation = await newConversation(page);
  const before = (await fixtureState(page)).calls.length;
  await send(page, '/profile default');
  await expect(
    page.getByText('Agent profile: Default', { exact: true }),
  ).toBeVisible();
  await send(page, '/reasoning default');
  await expect(
    page.getByText('Thinking: Provider default', { exact: true }),
  ).toBeVisible();
  await expect(page.getByRole('article', { name: 'You message' })).toHaveCount(
    0,
  );
  expect((await fixtureState(page)).calls).toHaveLength(before);
  // /skills opens the Skills list and leaves the keyboard in it; Escape gives it back.
  await send(page, '/skills');
  const skills = page.getByRole('dialog', { name: 'Skills', exact: true });
  const search = skills.getByRole('searchbox', { name: 'Search skills' });
  await expect(search).toBeFocused();
  await search.fill('zz');
  await expect(skills.getByText('No skills match.')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(skills).toHaveCount(0);
  await expect(composer(page)).toBeFocused();
  // A goal starts at once and continues until the verifier calls it done.
  await send(page, '/goal Two quick fixture steps');
  const goal = (await revealContext(page)).locator('.context-goal');
  await expect(goal.getByText('Done', { exact: true })).toBeVisible();
  // No turn limit by default (B243).
  await expect(goal.getByText('Turn 2', { exact: true })).toBeVisible();
  await screenshot(page, testInfo, 'goal-done');
  await dismissContext(page);
  await expect(
    page.getByRole('note').filter({ hasText: /^Goal · turn \d$/ }),
  ).toHaveCount(2);
  await expect(composer(page)).toHaveValue('');
  expect(
    (await conversationState(page, conversation)).conversation
      .resource_bindings,
  ).toEqual([]);
});

test('Stop keeps the reply streamed so far', async ({ page }, testInfo) => {
  await newConversation(page);
  await send(page, 'stop fixture');
  await expect(
    page.getByText('Synthetic stream is active.', { exact: true }),
  ).toBeVisible();
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  const reply = page
    .getByRole('article', { name: 'Row-Bot message' })
    .filter({ hasText: 'Synthetic stream is active.' });
  await expect(reply).toHaveCount(1);
  await expect(reply.locator('.turn-chip')).toHaveText('Stopped');
  await expect(page.getByText('Stopped before a reply')).toHaveCount(0);
  await screenshot(page, testInfo, 'stop-keeps-partial');
});

test('a welcome prompt fills the composer to edit first', async ({ page }) => {
  await newConversation(page);
  await page
    .getByRole('button', { name: 'Plan a weekly brief', exact: true })
    .click();
  await expect(composer(page)).toHaveValue(
    'Set up a weekly research briefing, switched off until I check it',
  );
  await expect(page.getByRole('article', { name: 'You message' })).toHaveCount(
    0,
  );
});

test('what you send leaves the composer at once, even when the reply is instant', async ({
  page,
}, testInfo) => {
  await newConversation(page);
  // Sending refreshes the conversation afterwards; however long that takes,
  // the sent text must not wait in the composer to be sent again.
  await page.route('**/api/v1/conversations/*/workspace', async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 2_000));
    await route.continue();
  });
  await send(page, 'Answer this instant reply fixture');
  await expect(
    page
      .getByRole('log', { name: 'Conversation' })
      .getByText('Here it is, straight away.', { exact: true }),
  ).toBeVisible();
  await expect(composer(page)).toHaveValue('', { timeout: 1_000 });
  await screenshot(page, testInfo, 'composer-after-instant-reply');
  await page.unroute('**/api/v1/conversations/*/workspace');
});

test('what is typed while a new chat opens is not focused again under the cursor', async ({
  page,
}) => {
  // WebKit lost a fill now and then right after a chat opened (1 in 270): the
  // chat focused its composer once it had loaded, though the field had it.
  await page.addInitScript(() => {
    const again: string[] = [];
    (window as unknown as { __focusedAgain: string[] }).__focusedAgain = again;
    const focus = HTMLElement.prototype.focus;
    HTMLElement.prototype.focus = function (
      this: HTMLElement,
      options?: FocusOptions,
    ) {
      if (this.id === 'message-composer' && document.activeElement === this)
        again.push(this.id);
      return focus.call(this, options);
    };
  });
  await page.goto('/app-v2/');
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  let opening = 0;
  let opened = 0;
  await page.route('**/api/v1/conversations/*/open', async (route) => {
    opening += 1;
    await new Promise((resolve) => setTimeout(resolve, 1_000));
    await route.continue();
    opened += 1;
  });
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await expect.poll(() => opening).toBe(1);
  await composer(page).fill('Half a thought');
  await expect.poll(() => opened).toBe(1);
  await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?]+/);
  await expect(
    page.getByLabel('Opening conversation', { exact: true }),
  ).toHaveCount(0);
  await expect(composer(page)).toBeFocused();
  await composer(page).pressSequentially(', finished');
  await expect(composer(page)).toHaveValue('Half a thought, finished');
  expect(
    await page.evaluate(
      () =>
        (window as unknown as { __focusedAgain: string[] }).__focusedAgain
          .length,
    ),
  ).toBe(0);
  await page.unroute('**/api/v1/conversations/*/open');
});

test('Enter while a new chat is still opening sends the message once (R2)', async ({
  page,
}) => {
  await page.goto('/app-v2/');
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  // The new chat's controls arrive late: Enter pressed meanwhile is kept and
  // sent once it has opened, never dropped with the text left behind.
  let opening = 0;
  let opened = 0;
  await page.route('**/api/v1/conversations/*/open', async (route) => {
    opening += 1;
    await new Promise((resolve) => setTimeout(resolve, 1_500));
    await route.continue();
    opened += 1;
  });
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await expect.poll(() => opening).toBe(1);
  await composer(page).fill('Answer this instant reply fixture');
  await composer(page).press('Enter');
  expect(opened).toBe(0);
  const sent = page.getByRole('article', { name: 'You message' });
  await expect(sent).toHaveCount(1);
  await expect(sent).toContainText('Answer this instant reply fixture');
  await expect(composer(page)).toHaveValue('');
  await page.unroute('**/api/v1/conversations/*/open');
});
