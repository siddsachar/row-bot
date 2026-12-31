import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { onPhone, onPhoneWidth, PHONES } from './phone-helpers';
import {
  composer,
  fixtureState,
  newConversation,
  nothingNeedsYou,
  releaseProducer,
} from './unified-helpers';

// The composer's last button changes: Stop turns into Send as an answer ends and, on a phone, Send takes the place
// of ∞ with the first letter and gives it back once the field is empty. A press counts for what the person saw.
const DRAFT = 'Not finished yet';

const button = (page: Page, name: string) =>
  page
    .getByRole('form', { name: 'Message composer' })
    .getByRole('button', { name, exact: true });
const keepGoing = (page: Page) => button(page, "Keep going until it's done");

async function centre(target: Locator): Promise<[number, number]> {
  await target.click({ trial: true });
  const box = (await target.boundingBox())!;
  return [box.x + box.width / 2, box.y + box.height / 2];
}

/** A press there, without waiting for the page: a finger on a phone, else the mouse. */
async function press(page: Page, [x, y]: [number, number]): Promise<void> {
  if (onPhoneWidth(page)) await page.touchscreen.tap(x, y);
  else await page.mouse.click(x, y);
}

/** At the very moment it is there: a locator would wait until it takes presses (evidence.ts). */
async function appeared(page: Page, selector: string): Promise<void> {
  await page.waitForFunction(
    (css) => document.querySelector(css)?.checkVisibility(),
    selector,
  );
}

/** An answer that goes on until `end()`, with a draft in the field. */
async function answering(page: Page): Promise<() => Promise<void>> {
  await newConversation(page);
  await composer(page).fill('target fixture');
  await button(page, 'Send').click();
  await expect(button(page, 'Stop')).toBeEnabled();
  await expect(page.getByText('Captured target is active.')).toBeVisible();
  await composer(page).fill(DRAFT);
  const held = (await fixtureState(page)).calls.at(-1)!;
  return async () => releaseProducer(page, held);
}

/** Send came and nobody pressed it: the draft is still there and nothing went out. */
async function notSent(page: Page, draft: string, sent: number) {
  await expect(button(page, 'Send')).toBeEnabled();
  await page.waitForTimeout(800);
  await expect(composer(page)).toHaveValue(draft);
  await expect(page.locator('.message-user')).toHaveCount(sent);
}

/** Later, Send does what it says. */
async function thenSends(page: Page, sent: number) {
  await press(page, await centre(button(page, 'Send')));
  await expect(composer(page)).toHaveValue('');
  await expect(page.locator('.message-user')).toHaveCount(sent + 1);
}

// The fixture holds an answer until it is released, or for 45 seconds: into the next tests, where Buddy says so.
test.afterEach(async ({ page }) => {
  await expect
    .poll(async () => {
      const going = (await fixtureState(page)).calls.filter(
        (call) => !call.quiesced,
      );
      for (const call of going) await releaseProducer(page, call);
      // A message just sent has no answer yet, but its Stop is there.
      return going.length + (await button(page, 'Stop').count());
    })
    .toBe(0);
});

function stopTurnsIntoSend() {
  test('a press begun on Stop never sends the draft', async ({ page }) => {
    const end = await answering(page);
    const [x, y] = await centre(button(page, 'Stop'));
    await page.mouse.move(x, y);
    await page.mouse.down();
    await end();
    await expect(button(page, 'Send')).toBeEnabled();
    await page.waitForTimeout(600);
    await page.mouse.up();
    await notSent(page, DRAFT, 1);
    await thenSends(page, 1);
  });

  test('a press on Stop as it turns into Send never sends the draft', async ({
    page,
  }) => {
    const end = await answering(page);
    const at = await centre(button(page, 'Stop'));
    await end();
    await appeared(page, '.composer-send');
    await press(page, at);
    await notSent(page, DRAFT, 1);
    await thenSends(page, 1);
  });

  for (const key of ['Enter', 'Space'])
    test(`${key} on Stop as it turns into Send never sends the draft`, async ({
      page,
    }) => {
      const end = await answering(page);
      await button(page, 'Stop').focus();
      await end();
      await appeared(page, '.composer-send');
      await page.keyboard.press(key);
      await notSent(page, DRAFT, 1);
      await page.keyboard.press(key);
      await expect(page.locator('.message-user')).toHaveCount(2);
    });

  test('Stop works at once, also right after sending', async ({ page }) => {
    await newConversation(page);
    await composer(page).fill('burst fixture');
    const at = await centre(button(page, 'Send'));
    await press(page, at);
    await appeared(page, '.composer-stop:enabled');
    await press(page, at);
    await expect(button(page, 'Stop')).toHaveCount(0);
  });
}

/** Paste, dictation and a keyboard's suggestions put a whole text in at once. */
function textStays() {
  test('text put in at once stays when the chat redraws at that moment', async ({
    page,
  }) => {
    await newConversation(page);
    // The chat keeps where the cursor is, and redraws as it moves: here before the page hears of the text.
    await page.evaluate(() =>
      window.addEventListener(
        'input',
        () => document.dispatchEvent(new Event('selectionchange')),
        { capture: true, once: true },
      ),
    );
    await composer(page).click();
    await page.keyboard.insertText(DRAFT);
    await expect(composer(page)).toHaveValue(DRAFT);
    await expect(button(page, 'Send')).toBeEnabled();
    await page.reload();
    await expect(composer(page)).toHaveValue(DRAFT);
  });
}

test.describe('on the computer', () => {
  stopTurnsIntoSend();
  textStays();

  test('Enter in the field sends at once', async ({ page }) => {
    await newConversation(page);
    await composer(page).pressSequentially('Hi');
    await composer(page).press('Enter');
    await expect(composer(page)).toHaveValue('');
    await expect(page.locator('.message-user')).toHaveCount(1);
  });
});

test.describe('on the phone', () => {
  onPhone(PHONES[0]);
  stopTurnsIntoSend();
  textStays();

  test('a tap meant for ∞ as the first letter comes never sends it', async ({
    page,
  }) => {
    await newConversation(page);
    const at = await centre(keepGoing(page));
    await composer(page).press('H');
    await page.touchscreen.tap(...at);
    await notSent(page, 'H', 0);
    await thenSends(page, 0);
  });

  test('a second tap on Send never turns ∞ on', async ({ page }) => {
    await newConversation(page);
    await composer(page).fill('H');
    const at = await centre(button(page, 'Send'));
    await composer(page).press('Backspace');
    await page.touchscreen.tap(...at);
    await page.waitForTimeout(800);
    await expect(keepGoing(page)).toHaveAttribute('aria-pressed', 'false');
    // Later, ∞ does what it says.
    await page.touchscreen.tap(...(await centre(keepGoing(page))));
    await expect(keepGoing(page)).toHaveAttribute('aria-pressed', 'true');
    await keepGoing(page).tap();

    // Sent, and tapped again: whatever is there by then, ∞ isn't on after the answer.
    await composer(page).fill('Hello there');
    const send = await centre(button(page, 'Send'));
    await page.touchscreen.tap(...send);
    await page.touchscreen.tap(...send);
    await expect(page.locator('.message-user')).toHaveCount(1);
    const stop = button(page, 'Stop');
    await expect(stop.or(keepGoing(page))).toBeVisible();
    const { calls } = await fixtureState(page);
    if (await stop.isVisible()) await releaseProducer(page, calls.at(-1)!);
    await expect(keepGoing(page)).toHaveAttribute('aria-pressed', 'false');
  });
});

/** Messages that are answered at once, or once released; each says which it is. */
const quick = (name: string) => `${name} fork fixture`;
const mine = (page: Page, text: string) =>
  page.locator('.message-user').filter({ hasText: text });

/** Every message went exactly once, was answered once, and nothing is left in the box. */
async function wentOnce(page: Page, names: string[]) {
  for (const name of names) {
    await expect(mine(page, quick(name))).toHaveCount(1, { timeout: 15_000 });
    await expect(
      page.locator('.message-assistant').filter({ hasText: `Noted: ${name}.` }),
    ).toHaveCount(1, { timeout: 15_000 });
  }
  await expect(composer(page)).toHaveValue('');
  await expect(button(page, 'Stop')).toHaveCount(0);
  // Nothing goes a second time later either.
  await page.waitForTimeout(500);
  for (const name of names)
    await expect(mine(page, quick(name))).toHaveCount(1);
}

/** The chat's own reads take a while, as on a busy or slow computer. */
async function slowReads(page: Page, ms: number) {
  await page.route(/\/conversations\/[^/]+\/workspace$/, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, ms));
    await route.continue();
  });
}

/** The answer has just ended: its button is Send again. */
const ended = (page: Page) => appeared(page, '.composer-send');

/** Type and send, with nothing in between that waits for the page. */
async function typeAndSend(page: Page, text: string, how: 'Enter' | 'Send') {
  await page.keyboard.insertText(text);
  if (how === 'Enter') await page.keyboard.press('Enter');
  else await pressSend(page);
}

/** A person's press on Send: also when it is greyed out, where a locator would wait until it isn't. */
async function pressSend(page: Page) {
  // Not in its first moment: that press was meant for what stood there before.
  await page.waitForFunction(
    () =>
      document.querySelector('.composer-send') &&
      !document.querySelector('.composer-actions[data-fresh]'),
  );
  const box = (await button(page, 'Send').boundingBox())!;
  await press(page, [box.x + box.width / 2, box.y + box.height / 2]);
}

/** The server refuses what is added to an answer that is over by then; the page logs that. */
function mayBeRefused(info: TestInfo, count: number) {
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      owner: 'composer-press',
      fixture: 'a message added to an answer that has just ended',
      signature:
        'Failed to load resource: the server responded with a status of 409 (Conflict)',
      count,
      upTo: true,
    }),
  });
}

test.describe('a message sent as an answer ends goes, once (U170)', () => {
  test.beforeEach(({ page }) => {
    test.skip(onPhoneWidth(page), 'Return adds a line on a phone.');
  });

  // With quick reads a computer is ready again before any press: those two hold what already worked.
  // Slow ones are where a press came to nothing. A press on Send is later than Enter, so its reads are slower.
  for (const slow of [false, true])
    for (const how of ['Enter', 'Send'] as const)
      test(`right after a short answer, by ${how}${slow ? ', on a slow computer' : ''}`, async ({
        page,
      }) => {
        test.slow();
        await newConversation(page);
        if (slow) await slowReads(page, how === 'Enter' ? 700 : 1500);
        await composer(page).click();
        const names: string[] = [];
        for (const wait of [0, 25, 50, 100, 150, 200, 300, 400, 500]) {
          const name = `After ${wait} ms`;
          if (names.length) {
            await expect(
              page
                .locator('.message-assistant')
                .filter({ hasText: `Noted: ${names.at(-1)}.` }),
            ).toHaveCount(1, { timeout: 15_000 });
            await ended(page);
          }
          if (wait) await page.waitForTimeout(wait);
          await typeAndSend(page, quick(name), how);
          names.push(name);
        }
        await wentOnce(page, names);
        await page.unrouteAll({ behavior: 'ignoreErrors' });
      });

  test('as soon as the reply can be read, before its turn has ended', async ({
    page,
  }, info) => {
    mayBeRefused(info, 5);
    test.slow();
    await newConversation(page);
    await slowReads(page, 700);
    await composer(page).click();
    const names: string[] = [];
    for (const name of ['First', 'Second', 'Third', 'Fourth', 'Fifth']) {
      if (names.length)
        await page.waitForFunction(
          (words) => document.body.innerText.includes(words),
          `Noted: ${names.at(-1)}.`,
        );
      await typeAndSend(page, quick(name), 'Enter');
      names.push(name);
    }
    await wentOnce(page, names);
    await page.unrouteAll({ behavior: 'ignoreErrors' });
  });

  test('around the end of a long answer', async ({ page }, info) => {
    mayBeRefused(info, 7);
    test.slow();
    await newConversation(page);
    const names: string[] = [];
    // Before the end it is added to the answer, after it the next message; between them it is either.
    for (const early of [40, 20, 0, -20, -40, -80, -160]) {
      await composer(page).fill('target fixture');
      await composer(page).press('Enter');
      await expect(button(page, 'Stop')).toBeEnabled();
      await expect(
        page.getByText('Captured target is active.').last(),
      ).toBeVisible();
      const name = `Pressed ${early} ms before`;
      await composer(page).fill(quick(name));
      const held = (await fixtureState(page)).calls.at(-1)!;
      const wait = (ms: number) => page.waitForTimeout(Math.max(0, ms));
      await Promise.all([
        wait(early).then(() => releaseProducer(page, held)),
        wait(-early).then(() => page.keyboard.press('Enter')),
      ]);
      names.push(name);
      await wentOnce(page, names);
    }
  });
});

test.describe('a message that has to wait a moment says so (U170)', () => {
  /** One message Row-Bot has, whose own reads after it wait for `finish()`. */
  async function stillFinishing(page: Page, text: string) {
    await newConversation(page);
    let finish = () => {};
    const finished = new Promise<void>((resolve) => {
      finish = resolve;
    });
    await page.route(/\/conversations\/[^/]+\/workspace$/, async (route) => {
      await finished;
      await route.continue();
    });
    await composer(page).fill(text);
    await button(page, 'Send').click();
    await expect(page.locator('.message-user')).toHaveCount(1);
    return finish;
  }
  const line = (page: Page) => page.locator('.composer-held');
  const WAITS = 'Your message goes as soon as Row-Bot is ready for it.';
  const NOT_SENT =
    'This message wasn’t sent. Send it again if you still want to.';

  /** The line as it stands, at both widths and in both colours. */
  async function pictures(page: Page, info: TestInfo, name: string) {
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme });
      for (const [width, height] of [
        [390, 844],
        [1280, 800],
      ]) {
        await page.setViewportSize({ width, height });
        await screenshot(page, info, `${name}-${width}-${colorScheme}`);
      }
    }
    await page.emulateMedia({ colorScheme: 'light' });
  }

  test('then goes by itself', async ({ page }, info) => {
    test.skip(onPhoneWidth(page), 'Sets its own widths.');
    const finish = await stillFinishing(page, quick('First'));
    await ended(page);
    await typeAndSend(page, quick('Second'), 'Enter');
    await expect(line(page)).toHaveText(WAITS);
    await pictures(page, info, 'message-waits');
    await page.setViewportSize({ width: 320, height: 640 });
    await expect(line(page)).toBeInViewport({ ratio: 1 });
    await assertNoOverflow(page);
    await page.setViewportSize({ width: 1280, height: 800 });
    await expect(composer(page)).toHaveValue(quick('Second'));
    finish();
    await wentOnce(page, ['First', 'Second']);
    await expect(line(page)).toHaveText('');
  });

  for (const how of ['Enter', 'Send'] as const)
    test(`pressed before a new chat has opened, by ${how}`, async ({
      page,
    }) => {
      test.skip(onPhoneWidth(page), 'Return adds a line on a phone.');
      await page.goto('/app-v2/');
      let open = () => {};
      const opened = new Promise<void>((resolve) => {
        open = resolve;
      });
      await page.route(/\/conversations\/[^/]+\/open$/, async (route) => {
        await opened;
        await route.continue();
      });
      await page.getByRole('button', { name: 'New chat', exact: true }).click();
      await expect(page).toHaveURL(/\/conversations\/[^/?]+$/);
      await composer(page).click();
      await typeAndSend(page, quick('First'), how);
      await expect(line(page)).toHaveText(WAITS);
      await expect(composer(page)).toHaveValue(quick('First'));
      open();
      await wentOnce(page, ['First']);
      await expect(line(page)).toHaveText('');
      await page.unrouteAll({ behavior: 'ignoreErrors' });
    });

  for (const from of ['Home', 'a chat'])
    test(`pressed right after New chat, before the chat exists, from ${from}`, async ({
      page,
    }) => {
      test.skip(onPhoneWidth(page), 'Return adds a line on a phone.');
      if (from === 'Home') await page.goto('/app-v2/');
      else {
        await newConversation(page);
        // Used, so that New chat makes another.
        await composer(page).fill('Stays in the first chat');
      }
      await expect(page.locator('.connection-status.connected')).toHaveText(
        'Connected',
      );
      let make = () => {};
      const made = new Promise<void>((resolve) => {
        make = resolve;
      });
      await page.route('**/api/v1/conversations/commands', async (route) => {
        await made;
        await route.continue();
      });
      const before = page.url();
      await page.getByRole('button', { name: 'New chat', exact: true }).click();
      await page.keyboard.type(quick('First'));
      await page.keyboard.press('Enter');
      make();
      await expect(page).not.toHaveURL(before);
      await wentOnce(page, ['First']);
      await expect(page.locator('.message-user')).toHaveCount(1);
      if (from === 'a chat') {
        await page.goto(before);
        await expect(composer(page)).toHaveValue('Stays in the first chat');
        await expect(page.locator('.message-user')).toHaveCount(0);
      }
      await page.unrouteAll({ behavior: 'ignoreErrors' });
    });

  test('and that it wasn’t sent, after Stop', async ({ page }, info) => {
    test.skip(onPhoneWidth(page), 'Sets its own widths.');
    const finish = await stillFinishing(page, 'target fixture');
    await expect(page.getByText('Captured target is active.')).toBeVisible();
    const held = (await fixtureState(page)).calls.at(-1)!;
    await composer(page).fill('Too late');
    await composer(page).press('Enter');
    await button(page, 'Stop').click();
    await expect(line(page)).toHaveText(NOT_SENT);
    await page.setViewportSize({ width: 320, height: 640 });
    await expect(line(page)).toBeInViewport({ ratio: 1 });
    await assertNoOverflow(page);
    await screenshot(page, info, 'message-not-sent-320-light');
    // Stop ends the turn only once the held answer lets go: from then on Send is there and the message could go.
    finish();
    await releaseProducer(page, held);
    await notSent(page, 'Too late', 1);
    await expect(line(page)).toHaveText(NOT_SENT);
    await pictures(page, info, 'message-not-sent');
  });

  test('and stays in the box when the page is reloaded', async ({ page }) => {
    test.skip(onPhoneWidth(page), 'Return adds a line on a phone.');
    const finish = await stillFinishing(page, quick('First'));
    await ended(page);
    await typeAndSend(page, quick('Second'), 'Enter');
    await expect(line(page)).toHaveText(WAITS);
    // Still waiting as the page goes.
    await page.unrouteAll({ behavior: 'ignoreErrors' });
    await page.reload();
    finish();
    await expect(composer(page)).toHaveValue(quick('Second'));
    await expect(button(page, 'Send')).toBeEnabled();
    await page.waitForTimeout(1500);
    await expect(mine(page, quick('Second'))).toHaveCount(0);
    await button(page, 'Send').click();
    await wentOnce(page, ['First', 'Second']);
  });
});

test.describe('a tap on Send right after an answer goes, once (U170)', () => {
  onPhone(PHONES[0]);

  test('on the phone, with slow reads', async ({ page }) => {
    test.slow();
    await newConversation(page);
    await slowReads(page, 1500);
    const names: string[] = [];
    for (const name of ['One', 'Two', 'Three']) {
      await composer(page).fill(quick(name));
      await pressSend(page);
      names.push(name);
      // The answer is there and its Stop is gone; the reads after the message still go on.
      await expect(
        page
          .locator('.message-assistant')
          .filter({ hasText: `Noted: ${name}.` }),
      ).toHaveCount(1, { timeout: 15_000 });
      await expect(button(page, 'Stop')).toHaveCount(0);
    }
    await wentOnce(page, names);
    await page.unrouteAll({ behavior: 'ignoreErrors' });
  });
});

test('a press in the sidebar counts though a row arrives above it meanwhile', async ({
  page,
}) => {
  test.skip(onPhoneWidth(page), 'A phone has no sidebar.');
  await nothingNeedsYou(page);
  // What needs the person is read after the first screen; here, in the middle of a press.
  let arrive = () => {};
  const pressed = new Promise<void>((resolve) => {
    arrive = resolve;
  });
  await page.route('**/api/v1/monitor/attention', async (route) => {
    await pressed;
    await route.fulfill({
      json: {
        schema_version: 1,
        update: null,
        problems: [
          {
            id: 'press-fixture',
            title: 'A check needs you',
            detail: '',
            place: 'health',
            fix: null,
            links: [],
          },
        ],
      },
    });
  });
  await page.goto('/app-v2/');
  const sidebar = page.getByRole('navigation', {
    name: 'Workspace navigation',
  });
  // Its favourites are there, so only the held row still moves it.
  const agents = sidebar.getByRole('button', { name: /^All agents \(/ });
  await expect(sidebar.getByText(/needs? you$/)).toHaveCount(0);
  const [x, y] = await centre(agents);
  await page.mouse.move(x, y);
  await page.mouse.down();
  arrive();
  await expect(sidebar.getByText(/needs? you$/)).toBeVisible();
  expect((await agents.boundingBox())!.y).toBeGreaterThan(y);
  await page.mouse.up();
  await expect(page.getByRole('dialog', { name: 'Agents' })).toBeVisible();
  // A read still under way has nobody left to answer it.
  await page.unrouteAll({ behavior: 'ignoreErrors' });
});
