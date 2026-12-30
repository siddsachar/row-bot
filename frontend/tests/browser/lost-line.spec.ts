import { randomUUID } from 'node:crypto';
import type { Page, TestInfo } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import {
  asPairedPhone,
  clearPhoneFixture,
  longPress,
  onPhone,
  onPhoneWidth,
  PHONES,
} from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import { composer, newConversation } from './unified-helpers';

// The line drops around a press (U37): before its request leaves, while it is
// on its way, or once Row-Bot did it and only the answer is lost. Each time
// the press is finished once the line is back, without a reload, and once.
// Deleting, renaming, answering an approval and Stop never go again by
// themselves: they say that nothing was changed, and wait for the person (U59).

const MESSAGE = 'Answer this instant reply fixture';
const MOMENTS = ['before the request', 'on its way', 'before the answer'];
/** Where commands go: a new chat's, one chat's own, or an approval's. */
const commands = (url: URL) =>
  /^\/api\/v1\/(?:conversations|approvals)\/(?:[^/]+\/)?commands$/.test(
    url.pathname,
  );

const ask = (page: Page) => page.getByRole('textbox', { name: 'Ask Row-Bot' });
const said = (page: Page) =>
  page.getByRole('article', { name: 'You message' }).filter({
    hasText: MESSAGE,
  });

type Asked = { command_id: string; type: string };

type Expected = readonly [signature: string, atMost: number];
/** GET /commands/<id>: what became of a command Row-Bot doesn't have. */
const NOT_KNOWN: Expected = [
  'the server responded with a status of 404 (Not Found)',
  4,
];
function expectErrors(info: TestInfo, fixture: string, errors: Expected[]) {
  for (const [signature, count] of errors)
    info.annotations.push({
      type: 'expected-console-error',
      description: JSON.stringify({
        owner: 'lost-line',
        fixture,
        signature: `Failed to load resource: ${signature}`,
        count,
        upTo: true,
      }),
    });
}

/** Drops the line at this moment of the next command of this type; `asked` has every one the page sent. */
async function dropLine(
  page: Page,
  info: TestInfo,
  type: string,
  moment: string,
) {
  expectErrors(info, `the line dropped ${moment}`, [
    ['net::ERR_INTERNET_DISCONNECTED', 200],
    ['net::ERR_FAILED', 200],
    // The service worker's answer for a part of the app it can't fetch now.
    ['the server responded with a status of 503 ()', 200],
    NOT_KNOWN,
  ]);
  const asked: Asked[] = [];
  let dropped = moment === MOMENTS[0];
  await page.route(commands, async (route) => {
    const command = route.request().postDataJSON() as Asked;
    if (command.type !== type) return route.fallback();
    asked.push(command);
    if (dropped) return route.fallback();
    dropped = true;
    if (moment === MOMENTS[2])
      expect((await route.fetch()).ok(), 'it reached Row-Bot').toBe(true);
    await page.context().setOffline(true);
    await route.abort();
  });
  if (dropped) await page.context().setOffline(true);
  return {
    asked,
    back: async () => {
      // Longer than the 1.5 s that were enough (tester D).
      await page.waitForTimeout(2_000);
      await page.context().setOffline(false);
    },
  };
}
/** However often it was sent, it was one command: Row-Bot runs an id once. */
const once = (asked: Asked[]) =>
  expect(new Set(asked.map((item) => item.command_id)).size).toBe(1);

async function openHome(page: Page) {
  await page.goto('/app-v2/');
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  await expect(ask(page)).toBeInViewport();
}
async function askFromHome(page: Page) {
  await ask(page).fill(MESSAGE);
  if (onPhoneWidth(page))
    await page.getByRole('button', { name: 'Start chat', exact: true }).tap();
  else await ask(page).press('Enter');
}

/** A chat of its own, and its menu open: from its row, held by a finger on a phone. */
async function chatMenu(page: Page, name: string) {
  const title = `${name} ${randomUUID().slice(0, 8)}`;
  const made = await page.request.post(
    `/__p3_fixture/named-conversation/${encodeURIComponent(title)}`,
    { headers: fixtureHeaders() },
  );
  expect(made.ok()).toBe(true);
  const onPhone = onPhoneWidth(page);
  await page.goto(onPhone ? '/app-v2/library' : '/app-v2/');
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  const row = onPhone
    ? page
        .getByRole('region', { name: 'Conversation library', exact: true })
        .getByRole('link', { name: new RegExp(`^${title}`) })
    : page
        .getByRole('navigation', { name: 'Workspace navigation', exact: true })
        .getByRole('button', { name: title, exact: true });
  await expect(row).toBeVisible();
  if (onPhone) await longPress(page, row);
  else {
    await row.hover();
    await page
      .getByRole('button', { name: `Actions for ${title}`, exact: true })
      .click();
  }
  return { title, row };
}

test.afterEach(async ({ page }) => clearPhoneFixture(page));

for (const phone of [undefined, PHONES[1]])
  test.describe(phone?.name ?? 'desktop', () => {
    if (phone) onPhone(phone);
    else test.use({ viewport: { width: 1280, height: 800 } });
    test.beforeEach(async ({ page }) => {
      if (phone) await asPairedPhone(page);
    });

    for (const moment of MOMENTS) {
      test(`a message from Home gets its one chat by itself, the line dropped ${moment}`, async ({
        page,
      }, info) => {
        await openHome(page);
        const line = await dropLine(page, info, 'conversation.create', moment);
        await askFromHome(page);

        await expect(
          page
            .getByRole('alert')
            .filter({ hasText: 'Your message is kept on Home.' }),
        ).toBeVisible();
        await expect(ask(page)).toHaveValue(MESSAGE);
        if (moment === MOMENTS[0])
          await screenshot(
            page,
            info,
            `lost-line-home-${phone ? 'phone' : 'desktop'}`,
          );
        await line.back();

        await expect(page).toHaveURL(/\/conversations\/[^/?]+$/, {
          timeout: 30_000,
        });
        await expect(said(page)).toHaveCount(1);
        await expect(composer(page)).toHaveValue('');
        once(line.asked);
        await openHome(page);
        await expect(ask(page)).toHaveValue('');
      });

      test(`a message in a chat is sent once by itself, the line dropped ${moment}`, async ({
        page,
      }, info) => {
        await newConversation(page);
        const line = await dropLine(page, info, 'conversation.submit', moment);
        const send = page.getByRole('button', { name: 'Send', exact: true });
        await composer(page).fill(MESSAGE);
        // With no line there is nothing to press: the text waits for the person.
        if (moment === MOMENTS[0]) await expect(send).toBeDisabled();
        else await send.click();
        await expect(composer(page)).toHaveValue(MESSAGE);
        await line.back();
        if (moment === MOMENTS[0]) await send.click();

        await expect(composer(page)).toHaveValue('', { timeout: 30_000 });
        await expect(said(page)).toHaveCount(1);
        once(line.asked);
        await page.reload();
        await expect(said(page)).toHaveCount(1);
      });
    }

    test('a message still on its way when the page closes is in the chat once, and leaves the box', async ({
      page,
    }, info) => {
      expectErrors(info, 'the page closed on its way', [NOT_KNOWN]);
      await newConversation(page);
      const chat = page.url();
      // Row-Bot gets it only once the page is gone and has asked about it.
      let late: Parameters<typeof page.request.post>[1];
      let url = '';
      await page.route(commands, async (route) => {
        const request = route.request();
        url = request.url();
        late = {
          headers: await request.allHeaders(),
          data: request.postDataBuffer()!,
        };
      });
      await composer(page).fill(MESSAGE);
      await page.getByRole('button', { name: 'Send', exact: true }).click();
      await expect.poll(() => url).not.toBe('');
      await page.goto('/app-v2/');
      await page.unroute(commands);
      await page.goto(chat);
      await expect(composer(page)).toHaveValue(MESSAGE);
      expect((await page.request.post(url, late)).ok()).toBe(true);

      await expect(composer(page)).toHaveValue('', { timeout: 30_000 });
      await expect(said(page)).toHaveCount(1);
      await expect(
        page.getByRole('button', { name: 'Check if it was sent' }),
      ).toHaveCount(0, { timeout: 30_000 });
    });

    test('a message from Home goes to the empty chat its closed window left, not to another', async ({
      page,
    }) => {
      const closed = await page.context().newPage();
      if (phone) await asPairedPhone(closed);
      await openHome(closed);
      // Row-Bot makes the chat; the window is gone before it hears of it.
      let made = '';
      await closed.route(commands, async (route) => {
        const answer = await route.fetch();
        made = ((await answer.json()) as { conversation_id: string })
          .conversation_id;
      });
      await askFromHome(closed);
      await expect.poll(() => made).not.toBe('');
      const gone = closed.waitForEvent('close');
      // As a person closes it: the page still hears that it goes.
      await closed.close({ runBeforeUnload: true });
      await gone;

      await openHome(page);
      await expect(ask(page)).toHaveValue(MESSAGE);
      if (onPhoneWidth(page))
        await page
          .getByRole('button', { name: 'Start chat', exact: true })
          .tap();
      else await ask(page).press('Enter');

      await expect(page).toHaveURL(new RegExp(`/conversations/${made}$`));
      await expect(said(page)).toHaveCount(1);
    });

    test('Try again starts the chat without a reload, and a message changed meanwhile is left alone', async ({
      page,
    }, info) => {
      await openHome(page);
      const line = await dropLine(
        page,
        info,
        'conversation.create',
        MOMENTS[1],
      );
      await askFromHome(page);
      const again = page.getByRole('button', {
        name: 'Try again',
        exact: true,
      });
      await expect(again).toBeVisible();
      await ask(page).fill(`${MESSAGE} now`);
      await line.back();
      // Nothing goes by itself any more: these are other words than the press had.
      await page.waitForTimeout(6_000);
      await expect(ask(page)).toHaveValue(`${MESSAGE} now`);

      await again.click();

      await expect(page).toHaveURL(/\/conversations\/[^/?]+$/);
      await expect(said(page)).toHaveText(new RegExp(`${MESSAGE} now`));
      once(line.asked);
    });

    test('a chat whose delete the line lost says it was not deleted, and is back in the list', async ({
      page,
    }, info) => {
      const { title, row } = await chatMenu(page, 'Garden plans');
      const line = await dropLine(
        page,
        info,
        'conversation.delete',
        MOMENTS[1],
      );
      await page
        .getByRole('menuitem', { name: 'Delete…', exact: true })
        .click();
      await page
        .getByRole('alertdialog')
        .getByRole('button', { name: 'Delete conversation', exact: true })
        .click();
      await expect(row).toHaveCount(0);
      await line.back();

      await expect(
        page.getByText(
          `'${title}' wasn't deleted. Row-Bot couldn't be reached.`,
          { exact: true },
        ),
      ).toBeVisible({ timeout: 15_000 });
      await expect(row).toBeVisible();
      once(line.asked);
      await page.reload();
      await expect(row).toBeVisible();
    });

    test('a rename without a line says nothing was changed, and goes with the next press', async ({
      page,
    }, info) => {
      const { title } = await chatMenu(page, 'Trip to Porto');
      await page.getByRole('menuitem', { name: 'Rename', exact: true }).click();
      const named = (name: string) =>
        page.getByRole('dialog', { name, exact: true });
      const name = named(title).getByRole('textbox', {
        name: 'Name',
        exact: true,
      });
      const renamed = title.replace('Porto', 'Lisbon');
      await name.fill(renamed);
      const line = await dropLine(
        page,
        info,
        'conversation.rename',
        MOMENTS[0],
      );
      await name.press('Enter');
      const why = page.getByText(
        "Row-Bot can't be reached, so nothing was changed. Try again once it's back.",
      );
      await expect(why).toBeVisible();
      await expect(name).toHaveValue(renamed);
      await line.back();
      await expect(named(title)).toBeVisible();

      await name.press('Enter');
      await expect(named(renamed)).toBeVisible();
      await expect(why).toHaveCount(0);
    });

    test('Approve and Stop that the line lost say so until it is back, and change nothing', async ({
      page,
    }, info) => {
      const lost = page.getByText('Disconnected. What you last saw is kept.', {
        exact: true,
      });
      const press = (name: string) =>
        page.getByRole('button', { name, exact: true });
      const onCard = page
        .getByRole('complementary', { name: /^Approval required/ })
        .getByText('Disconnected. What you last saw is kept.', { exact: true });
      // What the page reads by itself is lost with the line: the chat list after a
      // message, and a read of the chat's own, on its way as the line drops.
      const list = (url: URL) => url.pathname === '/api/v1/conversations';
      let dropped = () => {};
      const drop = new Promise<void>((resolve) => (dropped = resolve));
      await newConversation(page);
      await page.route('**/composer/query', async (route) => {
        await drop;
        await route.abort('internetdisconnected').catch(() => undefined);
      });
      let lists = 0;
      await page.route(list, (route) => {
        lists += 1;
        return route.abort('internetdisconnected');
      });
      await composer(page).fill('c1 commit fixture');
      await press('Send').click();
      await expect.poll(() => lists).toBeGreaterThan(0);
      await expect(press('Approve')).toBeVisible();
      const approve = await dropLine(
        page,
        info,
        'approval.resolve',
        MOMENTS[1],
      );
      await press('Approve').click();
      await expect(onCard).toBeVisible();
      dropped();
      await page.waitForTimeout(500);
      // The card says it, and nothing else: counted at once, as a second one may go again.
      expect(await lost.count()).toBe(1);
      await screenshot(
        page,
        info,
        `lost-line-approve-${phone ? 'phone' : 'desktop'}`,
      );
      await page.unroute('**/composer/query');
      await page.unroute(list);
      const readAgain = page.waitForResponse(
        (answer) => list(new URL(answer.url())) && answer.ok(),
      );
      await approve.back();
      await readAgain; // The sidebar gets what it missed by itself.

      await expect(lost).toHaveCount(0, { timeout: 30_000 });
      once(approve.asked);
      // It still waits for an answer, and takes the other one.
      await press('Deny').click();
      await expect(press('Approve')).toHaveCount(0);
      await expect(press('Stop')).toHaveCount(0);

      await composer(page).fill('c1 working fixture');
      await press('Send').click();
      await expect(
        page.getByText('Working through the launch checklist.'),
      ).toBeVisible();
      const stop = await dropLine(page, info, 'conversation.stop', MOMENTS[1]);
      await press('Stop').click();
      await expect(lost).toBeVisible();
      await stop.back();

      await expect(lost).toHaveCount(0, { timeout: 30_000 });
      once(stop.asked);
      // The reply goes on until it is stopped again.
      await press('Stop').click();
      await expect(press('Stop')).toHaveCount(0);
    });
  });
