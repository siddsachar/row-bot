import type { Page } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';
import {
  composer,
  conversationState,
  fixtureState,
  newConversation,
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
  // Keep going starts at once and goes on until the verifier calls it done,
  // with no turn limit (5.6 K1); /goal still works.
  await send(page, '/goal Two quick fixture steps');
  const row = page.getByRole('region', { name: 'Keep going', exact: true });
  await expect(row.getByText('Done', { exact: true })).toBeVisible();
  await screenshot(page, testInfo, 'goal-done');
  await expect(
    page.getByRole('note').filter({ hasText: /^Keep going · turn \d$/ }),
  ).toHaveCount(1);
  // What the person asked for is in the chat like any other message, once.
  await expect(
    page
      .getByRole('article', { name: 'You message' })
      .filter({ hasText: 'Two quick fixture steps' }),
  ).toHaveCount(1);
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

/** Row-Bot, connected, whose new chats don't finish opening before `open()`. */
async function slowToOpen(page: Page, path = '/app-v2/') {
  let open = () => {};
  const held = new Promise<void>((resolve) => (open = resolve));
  await page.route('**/api/v1/conversations/*/open', async (route) => {
    await held;
    await route.continue();
  });
  await page.goto(path);
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  return open;
}

const opening = (page: Page) =>
  page.getByLabel('Opening conversation', { exact: true });

test('on a phone, the chat’s menu opened while a new chat still opens stays, and gets the focus back', async ({
  page,
}) => {
  await page.setViewportSize({ width: 375, height: 812 });
  const open = await slowToOpen(page, '/app-v2/?new=chat');
  await expect(opening(page)).toBeVisible();
  const more = page.getByRole('button', { name: 'Conversation menu' });
  await more.click();
  const menu = page.getByRole('menu');
  await expect(menu).toBeVisible();
  open();
  await expect(opening(page)).toHaveCount(0);
  await expect(menu).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(menu).toHaveCount(0);
  await expect(more).toBeFocused();
});

for (const pause of [0, 1] as const)
  test(`a double click on New chat${pause ? ', its second click once the chat is there,' : ''} still puts the focus in the field`, async ({
    page,
  }) => {
    const open = await slowToOpen(page);
    const newChat = page.getByRole('button', { name: 'New chat', exact: true });
    if (pause) {
      await newChat.click();
      await expect(opening(page)).toBeVisible();
      await newChat.click();
    } else await newChat.dblclick();
    await expect(opening(page)).toBeVisible();
    open();
    await expect(opening(page)).toHaveCount(0);
    await expect(composer(page)).toBeFocused();
    await page.keyboard.type('Straight on');
    await expect(composer(page)).toHaveValue('Straight on');
  });

test('what somebody types while a new chat opens is all in its field, without a click on it', async ({
  page,
}) => {
  const open = await slowToOpen(page);
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await expect(opening(page)).toBeVisible();
  await page.keyboard.type('Book a table', { delay: 20 });
  open();
  await page.keyboard.type(' for two', { delay: 20 });
  await expect(opening(page)).toHaveCount(0);
  await page.keyboard.type(' at eight', { delay: 20 });
  await expect(composer(page)).toBeFocused();
  await expect(composer(page)).toHaveValue('Book a table for two at eight');
});

test('spaces typed while a new chat opens stay plain ones: at the end, two in a row, and on the next line', async ({
  page,
}) => {
  const open = await slowToOpen(page);
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  await expect(opening(page)).toBeVisible();
  await page.keyboard.type('Two  spaces ', { delay: 20 });
  await page.keyboard.press('Shift+Enter');
  await page.keyboard.type(' and one at the end ', { delay: 20 });
  open();
  await expect(opening(page)).toHaveCount(0);
  await expect(composer(page)).toBeFocused();
  // Read as it is: toHaveValue would do, but its message shows a no-break space as a plain one.
  expect(
    await composer(page).evaluate((field: HTMLTextAreaElement) =>
      field.value.replace(/\u00a0/g, '<no-break space>'),
    ),
  ).toBe('Two  spaces \n and one at the end ');
});

test('what somebody types right after the New chat shortcut is all in the new chat’s field', async ({
  page,
}) => {
  const used = await newConversation(page);
  await send(page, 'Say hello');
  await expect(
    page.getByRole('button', { name: 'Stop', exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole('log', { name: 'Conversation' }).getByText('Say hello'),
  ).toBeVisible();
  await composer(page).focus();
  let open = () => {};
  const held = new Promise<void>((resolve) => (open = resolve));
  await page.route('**/api/v1/conversations/*/open', async (route) => {
    if (!route.request().url().includes(used)) await held;
    await route.continue();
  });
  await page.keyboard.press('ControlOrMeta+Shift+KeyO');
  await page.keyboard.type('Book a table', { delay: 20 });
  await expect(page).not.toHaveURL(new RegExp(used));
  await expect(opening(page)).toBeVisible();
  await page.keyboard.type(' for two', { delay: 20 });
  open();
  await page.keyboard.type(' at eight', { delay: 20 });
  await expect(opening(page)).toHaveCount(0);
  await expect(composer(page)).toBeFocused();
  await expect(composer(page)).toHaveValue('Book a table for two at eight');
});

/** Every request takes this much longer, as over remote access. */
async function slowLine(page: Page, delay: number) {
  await page.route('**/api/v1/**', async (route) => {
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
    // The page can be gone, or its read given up, by then.
    await route.fallback().catch(() => undefined);
  });
}
const PLAN = 'Plan a small garden for me';

for (const delay of [0, 300, 1_000]) {
  for (const from of ['Home', 'a chat'] as const)
    test(`every letter typed right after New chat from ${from} is in its field, on a line ${delay} ms slow (U23)`, async ({
      page,
    }) => {
      if (from === 'Home') {
        await page.goto('/app-v2/');
        await expect(page.locator('.connection-status.connected')).toHaveText(
          'Connected',
        );
      } else {
        await newConversation(page);
        // Used, so that New chat makes another.
        await composer(page).fill('Waits in the first chat');
      }
      const before = page.url();
      await slowLine(page, delay);
      await page.getByRole('button', { name: 'New chat', exact: true }).click();
      await page.keyboard.type(PLAN, { delay: 110 });
      // The address of the chat it started from fits the pattern too.
      await expect(page).not.toHaveURL(before);
      await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?]+/);
      await expect(opening(page)).toHaveCount(0);
      await expect(composer(page)).toBeFocused();
      await expect(composer(page)).toHaveValue(PLAN);
    });

  test(`what is typed right after pressing a chat in the list is in its field, on a line ${delay} ms slow (U23)`, async ({
    page,
  }) => {
    const first = await newConversation(page);
    // Its own words name it in the list, among the other tests' chats.
    const words = first.slice(0, 8);
    // Answered before its chat is left, which reloads the page.
    await send(page, `${words} instant reply fixture`);
    await expect(
      page.getByText('Here it is, straight away.', { exact: true }),
    ).toBeVisible();
    await newConversation(page);
    await slowLine(page, delay);
    await page
      .getByRole('navigation')
      .locator('.nav-conversation-link')
      .filter({ hasText: words })
      .click();
    await page.keyboard.type(PLAN, { delay: 110 });
    await expect(page).toHaveURL(new RegExp(`/conversations/${first}$`));
    await expect(composer(page)).toHaveValue(PLAN);
    await expect(composer(page)).toBeFocused();
  });
}

test('every letter typed right after New chat in the drawer of a narrow window is in its field, on a slow line (U23)', async ({
  page,
}) => {
  await page.setViewportSize({ width: 900, height: 800 });
  await newConversation(page);
  await composer(page).fill('Waits in the first chat');
  const before = page.url();
  await slowLine(page, 300);
  await page
    .getByRole('button', { name: 'Toggle navigation', exact: true })
    .click();
  await page
    .getByRole('dialog', { name: 'Conversations' })
    .getByRole('button', { name: 'New chat', exact: true })
    .click();
  await page.keyboard.type(PLAN, { delay: 110 });
  await expect(page).not.toHaveURL(before);
  await expect(opening(page)).toHaveCount(0);
  await expect(composer(page)).toBeFocused();
  await expect(composer(page)).toHaveValue(PLAN);
});

test('a paste and dictated words right after New chat are in its field once, on a slow line (U23)', async ({
  page,
}) => {
  await page.goto('/app-v2/');
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  await slowLine(page, 1_000);
  await page.getByRole('button', { name: 'New chat', exact: true }).click();
  // The system's dictation writes whole words into the field in focus.
  await page.keyboard.insertText('Plan a garden');
  await page.evaluate(() => {
    const data = new DataTransfer();
    data.setData('text/plain', ' with roses');
    const field = document.activeElement as HTMLTextAreaElement;
    // A page can't read the clipboard for itself: what a paste does, done here.
    if (
      field.dispatchEvent(
        new ClipboardEvent('paste', {
          clipboardData: data,
          bubbles: true,
          cancelable: true,
        }),
      )
    )
      document.execCommand('insertText', false, data.getData('text/plain'));
  });
  await expect(page).toHaveURL(/\/app-v2\/conversations\/[^/?]+/);
  await expect(opening(page)).toHaveCount(0);
  await page.keyboard.insertText(' and herbs');
  await expect(composer(page)).toHaveValue(
    'Plan a garden with roses and herbs',
  );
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
