import type { Page, Route, TestInfo } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import {
  asPairedPhone,
  clearPhoneFixture,
  onPhone,
  PHONES,
  tapPath,
} from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import { composer } from './unified-helpers';

// A message asked from Home's box on a phone, over a link that is slow, stale
// or loses answers: it always starts its own new chat, or stays in the box.

const WORKING = 'c1 working fixture';
const QUESTION = 'Answer this instant reply fixture';

const ask = (page: Page) => page.getByRole('textbox', { name: 'Ask Row-Bot' });
/**
 * The person's message once Row-Bot has it. Until then its bubble is "You message, sending": a test that
 * loads a page on seeing that one cuts the message off on its way.
 */
const said = (page: Page, text: string) =>
  page
    .getByRole('article', { name: 'You message', exact: true })
    .filter({ hasText: text });
const chatId = (page: Page) =>
  new URL(page.url()).pathname.split('/').at(-1) ?? '';
/** The lists of chats. */
const chats = (url: URL) => url.pathname === '/api/v1/conversations';
/** Where a new chat is made. */
const newChats = (url: URL) =>
  url.pathname === '/api/v1/conversations/commands';

async function openHome(page: Page) {
  await page.goto('/app-v2/');
  await expect(ask(page)).toBeInViewport();
}
async function askFromHome(page: Page, text: string) {
  await ask(page).fill(text);
  await tapPath(page, ['Start chat']);
}
/** The new chat is open and holds this message, once. */
async function sentInItsOwnChat(page: Page, text: string, not: string) {
  await expect(page).toHaveURL(/\/conversations\/[^/?]+$/);
  expect(chatId(page)).not.toBe(not);
  await expect(said(page, text)).toHaveCount(1);
  await expect(composer(page)).toHaveValue('');
}
async function sendInChat(page: Page, text: string) {
  await expect(composer(page)).toBeVisible();
  await composer(page).fill(text);
  await page.getByRole('button', { name: 'Send', exact: true }).tap();
  await expect(said(page, text)).toHaveCount(1);
}

/** The next new chat: made at once on the server, its answer on its way until `answer` runs. */
async function newChatAnswer(page: Page) {
  let answer!: (lost?: boolean) => void;
  const gate = new Promise<boolean>(
    (resolve) => (answer = (lost = false) => resolve(lost)),
  );
  let made!: (id: string) => void;
  const chat = new Promise<string>((resolve) => (made = resolve));
  let used = false;
  await page.route(newChats, async (route) => {
    if (used || route.request().method() !== 'POST') return route.fallback();
    used = true;
    const response = await route.fetch();
    made(
      ((await response.json()) as { conversation_id: string }).conversation_id,
    );
    if (await gate) await route.abort();
    else await route.fulfill({ response });
  });
  return { chat, answer };
}

/** The phone's lists of chats, which `freeze` keeps as they were last read. */
async function chatLists(page: Page) {
  const read = new Map<string, string>();
  let frozen = false;
  await page.route(chats, async (route: Route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const query = new URL(route.request().url()).search;
    const kept = read.get(query);
    if (frozen && kept)
      return route.fulfill({ body: kept, contentType: 'application/json' });
    const response = await route.fetch();
    if (response.ok()) read.set(query, await response.text());
    await route.fulfill({ response });
  });
  return { freeze: () => void (frozen = true) };
}

/** The browser's own line about each answer cut off here on purpose. */
function expectCutOff(info: TestInfo, fixture: string) {
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      owner: 'phone-ask',
      fixture,
      signature: 'Failed to load resource: net::ERR_FAILED',
      count: 1,
      upTo: true,
    }),
  });
}

async function looks(page: Page, info: TestInfo, name: string) {
  for (const colorScheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme, reducedMotion: 'reduce' });
    await screenshot(page, info, `${name}-${colorScheme}`);
  }
}

test.afterEach(async ({ page }) => clearPhoneFixture(page));

test.describe(PHONES[0].name, () => {
  onPhone(PHONES[0]);
  test.beforeEach(async ({ page }) => {
    await asPairedPhone(page);
  });

  test('a message from Home never lands in the chat an earlier, slow New chat made', async ({
    page,
  }) => {
    await openHome(page);
    await tapPath(page, ['Chats']);
    const slow = await newChatAnswer(page);
    await tapPath(page, ['New chat', 'Home']);
    const first = await slow.chat;
    slow.answer();
    // The chat is found in the list and put to work.
    await page.goto(`/app-v2/conversations/${first}`);
    await sendInChat(page, WORKING);

    await openHome(page);
    await askFromHome(page, QUESTION);

    await sentInItsOwnChat(page, QUESTION, first);
  });

  test('a message from Home never lands in a chat at work that the phone still lists as new', async ({
    page,
  }) => {
    const lists = await chatLists(page);
    await openHome(page);
    await tapPath(page, ['Chats', 'New chat']);
    await expect(page).toHaveURL(/\/conversations\/[^/?]+$/);
    const first = chatId(page);
    lists.freeze();
    await sendInChat(page, WORKING);
    // Another chat is looked at, then Home.
    await tapPath(page, ['Back']);
    const other = page.locator('a[href$="/conversations/p1-browser-a"]');
    await other.first().scrollIntoViewIfNeeded();
    await other.first().tap();
    await expect(page).toHaveURL(/p1-browser-a$/);
    await expect(composer(page)).toBeVisible();
    await tapPath(page, ['Back', 'Home']);
    await expect(ask(page)).toBeInViewport();

    await askFromHome(page, QUESTION);

    await sentInItsOwnChat(page, QUESTION, first);
  });

  test('a message whose person goes elsewhere while its chat is made is answered in that chat', async ({
    page,
  }, info) => {
    await openHome(page);
    const slow = await newChatAnswer(page);
    await askFromHome(page, QUESTION);
    const own = await slow.chat;
    await tapPath(page, ['Chats']);
    slow.answer();

    const notice = page.getByText('Row-Bot is answering in a new chat', {
      exact: true,
    });
    await expect(notice).toBeVisible();
    await looks(page, info, 'phone-ask-answered-elsewhere');
    await expect(page).toHaveURL(/\/library/);
    await tapPath(page, [page.getByRole('button', { name: 'Open' }).last()]);
    await expect(page).toHaveURL(new RegExp(`/conversations/${own}$`));
    await expect(said(page, QUESTION)).toHaveCount(1);
    await openHome(page);
    await expect(ask(page)).toHaveValue('');
  });

  test('a message whose new chat can’t be confirmed stays on Home, also over a reload, and Try again makes one chat', async ({
    page,
  }, info) => {
    await openHome(page);
    const lost = await newChatAnswer(page);
    await askFromHome(page, QUESTION);
    const own = await lost.chat;
    expectCutOff(info, 'the new chat’s lost answer');
    lost.answer(true);

    const line = page
      .getByRole('alert')
      .filter({ hasText: 'Your message is kept on Home.' });
    await expect(line).toBeVisible();
    await expect(ask(page)).toHaveValue(QUESTION);
    await looks(page, info, 'phone-ask-kept-on-home');
    await page.reload();
    await expect(ask(page)).toHaveValue(QUESTION);
    await tapPath(page, ['Start chat']);

    await expect(page).toHaveURL(new RegExp(`/conversations/${own}$`));
    await expect(said(page, QUESTION)).toHaveCount(1);
    await openHome(page);
    await expect(ask(page)).toHaveValue('');
  });

  test('what is written in Home’s box and in a chat Row-Bot can’t be reached from survives the app closing', async ({
    page,
  }, info) => {
    expectCutOff(info, 'the draft that can’t be saved');
    await openHome(page);
    await ask(page).fill('Half a thought');
    await tapPath(page, ['Chats', 'New chat']);
    await expect(page).toHaveURL(/\/conversations\/[^/?]+$/);
    // Home's words are Home's: another New chat doesn't take them.
    await expect(composer(page)).toHaveValue('');
    const chat = page.url();
    await page.route('**/api/v1/conversations/*/draft', (route) =>
      route.request().method() === 'PUT' ? route.abort() : route.fallback(),
    );
    await composer(page).fill('Written in a tunnel');
    await page.goto('about:blank');
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    await asPairedPhone(page);

    await page.goto(chat);
    await expect(composer(page)).toHaveValue('Written in a tunnel');
    await openHome(page);
    await expect(ask(page)).toHaveValue('Half a thought');
    await ask(page).fill('');
  });

  test('a phone whose sign-in ended says that unsent text was cleared, never what it was, and only when there was some', async ({
    page,
  }, info) => {
    const served = await page.request.post('/__r2_fixture/connect-page', {
      headers: fixtureHeaders(),
    });
    const { html, headers } = (await served.json()) as {
      html: string;
      headers: Record<string, string>;
    };
    await page.route('**/connect', (route) =>
      route.fulfill({ body: html, headers, contentType: 'text/html' }),
    );
    await openHome(page);
    await ask(page).fill('Half a thought');
    const line = page.getByText(
      /^Unsent text that was only on this device was cleared\./,
    );

    await page.goto('/connect');
    await expect(line).toBeInViewport();
    // Only a device that signed itself out is told that it did.
    await expect(page.getByText('This device is signed out.')).toBeHidden();
    await expect(page.getByText('Half a thought')).toHaveCount(0);
    await looks(page, info, 'phone-ask-cleared-at-sign-in');

    await page.reload();
    await expect(
      page.getByRole('heading', { name: 'Connect to this Row-Bot' }),
    ).toBeVisible();
    await expect(line).toBeHidden();
    await openHome(page);
    await expect(ask(page)).toHaveValue('');
  });
});
