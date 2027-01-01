import type { Page, Route, TestInfo } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import {
  composer,
  finishReplies,
  newConversation,
  replyBegun,
} from './unified-helpers';

// Opening a chat on a phone (5.6): asked for on the tap, once, whichever way
// the person came; the chat left behind never shows on the way, and keeps what
// was typed in it. Chats draws its first screen first, and Back returns to
// where it was left.

/** A chat with `messages` messages, "Message 0." and so on, each saying whose it is. */
async function chat(page: Page, title: string, messages: number) {
  const made = await page.request.post(
    `/__p3_fixture/named-conversation/${encodeURIComponent(title)}?messages=${messages}`,
    { headers: fixtureHeaders() },
  );
  expect(made.ok(), await made.text()).toBe(true);
  return (await made.json()).conversation_id as string;
}

const OPEN = /\/api\/v1\/conversations\/([^/]+)\/open/;
const opened = (url: string) => decodeURIComponent(OPEN.exec(url)?.[1] ?? '');

/** Every chat asked for from now on, in order. */
function asked(page: Page): string[] {
  const chats: string[] = [];
  page.on('request', (request) => {
    if (OPEN.test(request.url())) chats.push(opened(request.url()));
  });
  return chats;
}

/** Holds the answers of these chats back until `release(id)`. */
async function hold(page: Page, ...chats: string[]) {
  const gates = new Map(
    chats.map((id) => {
      let open!: () => void;
      const gate = new Promise<void>((done) => (open = done));
      return [id, { gate, open }];
    }),
  );
  await page.route(OPEN, async (route) => {
    await gates.get(opened(route.request().url()))?.gate;
    await route.continue().catch(() => undefined);
  });
  return (id: string) => gates.get(id)!.open();
}

/** What the open chat's page showed in every frame from now on. */
async function watchFrames(page: Page) {
  await page.evaluate(() => {
    const frames: string[] = [];
    Object.assign(window, { __frames: frames });
    const look = () => {
      const chat = document.getElementById('conversation');
      const text = chat?.getClientRects().length ? chat.innerText : '';
      if (text !== frames.at(-1)) frames.push(text);
      requestAnimationFrame(look);
    };
    look();
  });
  return () =>
    page.evaluate(() =>
      (window as unknown as { __frames: string[] }).__frames.splice(0),
    );
}

/** For each key pressed from now on: whether the page it was meant for was still to come. */
async function watchKeys(page: Page, to: string) {
  await page.evaluate((to) => {
    const early: boolean[] = [];
    Object.assign(window, { __early: early });
    document.addEventListener(
      'keydown',
      () => {
        const chat = document.getElementById('conversation');
        early.push(
          Boolean(chat?.hidden) ||
            !document.querySelector('h1')?.textContent.includes(to),
        );
      },
      true,
    );
  }, to);
  return () =>
    page.evaluate(() => (window as unknown as { __early: boolean[] }).__early);
}

/**
 * A page that can be as slow as a phone, in every engine: from `hold` to `release` React gets no turn for the work
 * it does piece by piece, such as the page a press leads to. What it does at once, for a press or a key or a change
 * of the app's state, still happens. Call it before the page opens. (Chromium's processor throttling needs a CDP
 * session, which no other engine has, and leaves what comes first to chance.)
 */
async function slowDrawing(page: Page) {
  await page.addInitScript(() => {
    const waiting: (() => void)[] = [];
    let held = false;
    const post = MessagePort.prototype.postMessage;
    // React gives itself its next turn with a message to itself.
    MessagePort.prototype.postMessage = function (
      this: MessagePort,
      message: unknown,
      options?: StructuredSerializeOptions | Transferable[],
    ) {
      const send = () =>
        post.call(this, message, options as StructuredSerializeOptions);
      if (held) waiting.push(send);
      else send();
    };
    Object.assign(window, {
      __holdDrawing: (hold: boolean) => {
        held = hold;
        if (!hold) for (const send of waiting.splice(0)) send();
      },
    });
  });
  const set = (hold: boolean) =>
    page.evaluate(
      (hold) =>
        (
          window as unknown as { __holdDrawing: (hold: boolean) => void }
        ).__holdDrawing(hold),
      hold,
    );
  return { hold: () => set(true), release: () => set(false) };
}

const library = (page: Page) =>
  page.getByRole('region', { name: 'Conversation library', exact: true });
const row = (page: Page, title: string) =>
  library(page).getByRole('link', { name: new RegExp(`^${title}`) });
const chats = (page: Page) =>
  page
    .getByRole('navigation', { name: 'Main' })
    .getByRole('link', { name: 'Chats' });
const heading = (page: Page) => page.getByRole('heading', { level: 1 });
const own = (info: TestInfo) =>
  `${info.project.name.replace(/[^a-z]/g, '')} ${info.repeatEachIndex}-${info.workerIndex}-${info.retry}`;

for (const phone of PHONES)
  test.describe(phone.name, () => {
    onPhone(phone);
    const width = phone.use.viewport.width;

    test.beforeEach(async ({ page }) => {
      await asPairedPhone(page);
    });

    test('a tap asks for its chat once and shows it under its own name; the chat left behind stays out of sight and keeps its draft', async ({
      page,
    }, info) => {
      const next = `Next stop ${width} ${own(info)}`;
      const nextId = await chat(page, next, 6);
      const seeded = await page.request.post('/__d1_fixture/rules/seed', {
        headers: fixtureHeaders(),
      });
      expect(seeded.ok()).toBe(true);
      await page.goto('/app-v2/');
      await newConversation(page);
      await composer(page).fill('Run the tests always allow fixture');
      await page.getByRole('button', { name: 'Send', exact: true }).tap();
      const approval = page.getByRole('complementary', {
        name: /^Approval required/,
      });
      await expect(approval).toContainText('npm test', { timeout: 15_000 });
      await composer(page).fill('Half a thought');
      const left = page.url().split('/').at(-1)!;
      await page.goBack();
      await chats(page).tap();
      await expect(row(page, next)).toBeVisible();

      const release = await hold(page, nextId);
      const requests = asked(page);
      const frames = await watchFrames(page);
      await row(page, next).tap();
      await expect(page).toHaveURL(new RegExp(`/conversations/${nextId}`));
      await expect(heading(page)).toContainText(next);
      await expect(
        page.getByLabel('Opening conversation', { exact: true }),
      ).toBeVisible();
      await expect(approval).toHaveCount(0);
      for (const scheme of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: scheme });
        await expect(page.locator('html')).toHaveAttribute(
          'data-theme',
          scheme,
        );
        await screenshot(page, info, `phone-opening-chat-${width}-${scheme}`);
      }
      await page.emulateMedia({ colorScheme: 'light' });
      // Typed before it opened: it is this chat's, not the one before.
      await composer(page).fill('For the next chat');
      release(nextId);
      await expect(
        page.getByRole('log', { name: 'Conversation' }),
      ).toContainText('Message 5.');
      await expect(composer(page)).toHaveValue('For the next chat');
      expect(requests).toEqual([nextId]);
      for (const frame of await frames()) {
        expect(frame).not.toContain('always allow fixture');
        expect(frame).not.toContain('npm test');
      }

      await page.goBack();
      await library(page).locator(`a[href$="/conversations/${left}"]`).tap();
      await expect(composer(page)).toHaveValue('Half a thought');
      await expect(approval).toBeVisible();
      await approval.getByRole('button', { name: /^Deny/ }).first().tap();
      await expect(approval).toHaveCount(0);
    });

    test('letters and Enter right after a tap stay out of the chat left behind, and Back returns to Chats', async ({
      page,
    }, info) => {
      const draft = `Has a draft ${width} ${own(info)}`;
      const old = await chat(page, draft, 6);
      const next = `Typed too soon ${width} ${own(info)}`;
      const nextId = await chat(page, next, 60);
      const drawing = await slowDrawing(page);
      await page.goto('/app-v2/library');
      await row(page, draft).tap();
      await composer(page).fill('Half a thought');
      await page.goBack();
      await expect(row(page, next)).toBeVisible();
      const requests = asked(page);
      const early = await watchKeys(page, next);
      // As slow as a phone: both keys come before the page they are meant for.
      await drawing.hold();
      await row(page, next).tap();
      await page.keyboard.press('z');
      await page.keyboard.press('Enter');
      expect(await early()).toEqual([true, true]);
      await drawing.release();
      const log = page.getByRole('log', { name: 'Conversation' });
      await expect(log).toContainText('Message 59.');
      expect(requests).toEqual([nextId]);
      await expect(composer(page)).toHaveValue('');
      await expect(log).not.toContainText('Half a thought');
      await page.goBack();
      await expect(library(page)).toBeVisible();
      await library(page).locator(`a[href$="/conversations/${old}"]`).tap();
      await expect(log).toContainText('Message 5.');
      await expect(composer(page)).toHaveValue('Half a thought');
      await expect(log).not.toContainText('Half a thought');
    });

    test('a second tap before the first chat answered shows only the second', async ({
      page,
    }, info) => {
      const [first, second] = [
        `First pick ${width} ${own(info)}`,
        `Second pick ${width} ${own(info)}`,
      ];
      const firstId = await chat(page, first, 4);
      const secondId = await chat(page, second, 8);
      await page.goto('/app-v2/library');
      await expect(row(page, first)).toBeVisible();
      const release = await hold(page, firstId, secondId);
      const requests = asked(page);
      await row(page, first).tap();
      await expect(heading(page)).toContainText(first);
      await page.goBack();
      const frames = await watchFrames(page);
      await row(page, second).tap();
      await expect(heading(page)).toContainText(second);
      release(firstId);
      release(secondId);
      await expect(
        page.getByRole('log', { name: 'Conversation' }),
      ).toContainText('Message 7.');
      expect(requests).toEqual([firstId, secondId]);
      // The first has four messages; only the second's were ever drawn.
      for (const frame of await frames())
        if (frame.includes('Message 3.')) expect(frame).toContain('Message 7.');
      await expect(heading(page)).toContainText(second);
    });

    test('a long chat is not drawn out of sight while Chats still shows', async ({
      page,
    }, info) => {
      const title = `Sixty messages ${width} ${own(info)}`;
      await chat(page, title, 60);
      const drawing = await slowDrawing(page);
      await page.goto('/app-v2/library');
      await expect(row(page, title)).toBeVisible();
      await page.evaluate(() => {
        const drawn: boolean[] = [];
        Object.assign(window, { __drawnHidden: drawn });
        new MutationObserver(() => {
          const chat = document.getElementById('conversation');
          if (chat?.textContent.includes('Message 59.'))
            drawn.push(Boolean(chat.hidden));
        }).observe(document.body, { childList: true, subtree: true });
      });
      // As slow as a phone: the answer is here before Chats has made way.
      await drawing.hold();
      const answer = page.waitForResponse(OPEN);
      await row(page, title).tap();
      await (await answer).finished();
      await page.evaluate(
        () =>
          new Promise((done) =>
            requestAnimationFrame(() => requestAnimationFrame(done)),
          ),
      );
      await expect(library(page)).toBeVisible();
      await drawing.release();
      await expect(
        page.getByRole('log', { name: 'Conversation' }),
      ).toContainText('Message 59.');
      const drawn = await page.evaluate(
        () => (window as unknown as { __drawnHidden: boolean[] }).__drawnHidden,
      );
      expect(drawn.length).toBeGreaterThan(0);
      expect(drawn).not.toContain(true);
    });

    test('each way into a chat asks for it once', async ({ page }, info) => {
      const title = `Many ways ${width} ${own(info)}`;
      const id = await chat(page, title, 4);
      const other = await chat(page, `Another ${title}`, 4);
      const there = () =>
        expect(page.getByRole('log', { name: 'Conversation' })).toContainText(
          'Message 3.',
        );
      await page.goto('/app-v2/library');
      await expect(row(page, title)).toBeVisible();
      const requests = asked(page);
      const once = async (chat: string, way: () => Promise<unknown>) => {
        requests.length = 0;
        await way();
        await expect(page).toHaveURL(new RegExp(`/conversations/${chat}`));
        await there();
        await page.waitForTimeout(250);
        expect(requests).toEqual([chat]);
      };
      // A row, another row after Back, the browser's Forward, and a search result.
      await once(id, () => row(page, title).tap());
      await page.goBack();
      await once(other, () => row(page, `Another ${title}`).tap());
      await page.goBack();
      // Back to the chat that is still open asks nothing and shows it at once.
      requests.length = 0;
      await page.goForward();
      await there();
      expect(requests).toEqual([]);
      await page.goBack();
      const search = page.getByRole('searchbox', {
        name: 'Search titles and messages',
      });
      await search.fill(title);
      await once(id, () =>
        page
          .getByRole('list', { name: 'Conversation search results' })
          .getByRole('button', { name: new RegExp(`^${title}`) })
          .first()
          .tap(),
      );
    });

    test('Back returns to the same place far down Chats, on its second page too, and Select reaches both pages', async ({
      page,
    }, info) => {
      const TOTAL = 230;
      const near = await chat(page, `Eightieth ${width} ${own(info)}`, 4);
      const far = await chat(page, `On page two ${width} ${own(info)}`, 4);
      // The whole list is a stand-in, so the shared server keeps its few chats.
      let rows: Record<string, unknown>[] | undefined;
      let body: Record<string, unknown> & { items: object[] };
      await page.route(/\/api\/v1\/conversations\?/, async (route: Route) => {
        body ??= await (await route.fetch()).json();
        rows ??= Array.from({ length: TOTAL }, (_, index) => ({
          ...body.items[0],
          id: index === 80 ? near : index === 150 ? far : `stand-in-${index}`,
          title: `Stand in ${index}`,
          pinned: false,
          updated_at: new Date(Date.now() - index * 3_600_000).toISOString(),
        }));
        const wanted = new URL(route.request().url()).searchParams;
        const from = Number(wanted.get('cursor') ?? 0);
        const to = from + Number(wanted.get('limit') ?? 50);
        await route.fulfill({
          json: {
            ...body,
            items: rows.slice(from, to),
            has_more: to < TOTAL,
            next_cursor: to < TOTAL ? String(to) : null,
          },
        });
      });
      await page.goto('/app-v2/library');
      await expect(page.getByText('Page 1 of 3')).toBeAttached();
      const place = (title: string) =>
        row(page, title).evaluate((element) =>
          Math.round(element.getBoundingClientRect().top),
        );
      const returns = async (title: string) => {
        // Clear of the header and the tab bar, so the tap itself scrolls nothing.
        await row(page, title).evaluate((element) =>
          element.scrollIntoView({ block: 'center' }),
        );
        const before = await place(title);
        await row(page, title).tap();
        await expect(
          page.getByRole('log', { name: 'Conversation' }),
        ).toContainText('Message 3.');
        await page.goBack();
        await expect(row(page, title)).toBeInViewport();
        expect(Math.abs((await place(title)) - before)).toBeLessThanOrEqual(2);
      };
      await returns('Stand in 80');
      await page.getByRole('button', { name: 'Next rows' }).tap();
      await returns('Stand in 150');

      await page.getByRole('button', { name: 'More for Chats' }).tap();
      await page.getByRole('menuitem', { name: 'Select' }).tap();
      const tick = (title: string) =>
        library(page)
          .getByRole('button', { name: new RegExp(`^${title}`) })
          .tap();
      await tick('Stand in 150');
      await page.getByRole('button', { name: 'Previous rows' }).tap();
      await tick('Stand in 95');
      await expect(page.getByText('2 selected')).toBeVisible();
    });
  });

test('on a computer a chat picked in the sidebar takes the open one’s place without an empty moment', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium-desktop',
    'One focused Chromium pass',
  );
  const from = await chat(page, `Open now ${own(info)}`, 60);
  const title = `Picked next ${own(info)}`;
  const next = await chat(page, title, 6);
  await page.goto(`/app-v2/conversations/${from}`);
  const log = page.getByRole('log', { name: 'Conversation' });
  await expect(log).toContainText('Message 59.');
  const link = page
    .getByRole('list', { name: 'Recent conversations' })
    .getByRole('button', { name: title, exact: true });
  await expect(link).toBeVisible();
  // As slow as a phone, so the page's own turn after the press is long enough to see.
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 });
  const requests = asked(page);
  const frames = await watchFrames(page);
  await link.click();
  await expect(log).toContainText('Message 5.');
  await expect(page).toHaveURL(new RegExp(`/conversations/${next}`));
  const shown = await frames();
  await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 });
  expect(shown.filter((text) => !text)).toEqual([]);
  expect(requests).toEqual([next]);
});

for (const way of ['the sidebar', 'Ctrl+K'] as const)
  test(`on a computer, letters and Enter right after picking a chat in ${way} stay out of the chat left behind`, async ({
    page,
  }, info) => {
    test.skip(
      info.project.name !== 'chromium-desktop',
      'One focused Chromium pass',
    );
    const mark = `${way.replace(/\W/g, '')} ${own(info)}`;
    const old = await chat(page, `Keeps its draft ${mark}`, 60);
    const next = `Picked in a hurry ${mark}`;
    const nextId = await chat(page, next, 6);
    await page.goto(`/app-v2/conversations/${old}`);
    const log = page.getByRole('log', { name: 'Conversation' });
    await expect(log).toContainText('Message 59.');
    await composer(page).fill('Half a thought');
    const requests = asked(page);
    const cdp = await page.context().newCDPSession(page);
    const pick =
      way === 'Ctrl+K'
        ? page.getByRole('option', { name: new RegExp(`^${next}`) }).first()
        : page
            .getByRole('list', { name: 'Recent conversations' })
            .getByRole('button', { name: next, exact: true });
    if (way === 'Ctrl+K') {
      await page.keyboard.press('Control+k');
      await page.keyboard.type(next);
    }
    await expect(pick).toBeVisible();
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 6 });
    await pick.click();
    await page.keyboard.press('z');
    await page.keyboard.press('Enter');
    await expect(page).toHaveURL(new RegExp(`/conversations/${nextId}`));
    await expect(log).toContainText('Message 5.');
    await cdp.send('Emulation.setCPUThrottlingRate', { rate: 1 });
    await expect(log).not.toContainText('Half a thought');
    expect(requests).toEqual([nextId]);
    // The letter and its Enter went to the chat that was picked.
    await replyBegun(page);
    await finishReplies(page);
    await page.goto(`/app-v2/conversations/${old}`);
    await expect(log).toContainText('Message 59.');
    await expect(composer(page)).toHaveValue('Half a thought');
    await expect(log).not.toContainText('Half a thought');
  });
