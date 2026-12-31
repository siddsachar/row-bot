import { randomUUID } from 'node:crypto';
import type { Locator, Page, TestInfo } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES, tapPath } from './phone-helpers';
import {
  fixtureHeaders,
  installVisualViewportFixture,
  setVisualViewportHeight,
} from './surface-helpers';
import { composer, newConversation } from './unified-helpers';

// Every control the phone's composer opens, tapped with a finger: each opens
// on the tap, a choice applies and sticks (item 5), and the sheet goes back to
// Chat settings, which shows the new value. No tap goes without an answer.
const PHONE = PHONES[1];
const KEYBOARD = 336;

const plus = (page: Page) =>
  page.getByRole('button', { name: 'Add files and more', exact: true });
const settingsRow = (page: Page) =>
  page.getByRole('menuitem', { name: /^Chat settings/ });

/** A finger beside the sheet closes it, from any level. */
async function closeSheet(page: Page): Promise<void> {
  await page.touchscreen.tap(PHONE.use.viewport.width / 2, 100);
  await expect(page.getByRole('menu')).toHaveCount(0);
}

/** Forgets that Hands-off was turned on and the level last chosen: a new chat starts on Auto. */
async function freshLevels(page: Page): Promise<void> {
  const reset = await page.request.post('/__a0_fixture/full-autonomy/reset', {
    headers: fixtureHeaders(),
  });
  expect(reset.ok()).toBe(true);
}

/** Taps a row that waits. Playwright's own tap holds back from one marked unavailable; a finger doesn't. */
async function tapWaiting(row: Locator): Promise<void> {
  await expect(row).toHaveAttribute('aria-disabled', 'true');
  await row.tap({ force: true });
  await expect(row).toContainText(WAITS);
}

/** A reply that keeps working until it is stopped. */
async function keepsWorking(page: Page): Promise<Locator> {
  await freshLevels(page);
  await newConversation(page);
  await composer(page).fill('burst fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const stop = page.getByRole('button', { name: 'Stop', exact: true });
  await expect(stop).toBeVisible();
  return stop;
}

/** An agent whose own approval level is Ask, gone again after the test. */
async function withAgentOnAsk(
  page: Page,
  run: (name: string) => Promise<void>,
): Promise<void> {
  const name = `Careful ${randomUUID().slice(0, 4)}`;
  const made = await page.request.post(`/__a0_fixture/agent-on-ask/${name}`, {
    headers: fixtureHeaders(),
  });
  expect(made.ok()).toBe(true);
  const { id } = (await made.json()) as { id: string };
  try {
    await run(name);
  } finally {
    await page.request.delete(`/__a0_fixture/agent-on-ask/${id}`, {
      headers: fixtureHeaders(),
    });
  }
}

/** Stops the reply and waits until it has ended: the page closing first would leave it running. */
async function stopReply(stop: Locator): Promise<void> {
  await stop.click();
  await expect(stop).toHaveCount(0);
}

const AGENT_LIMIT = 'This chat’s agent works on Ask at most.';
const WAITS = 'You can change this when Row-Bot is done.';

/** A microphone and recorder that hand the fixture's dictation a clip. */
async function fakeMicrophone(page: Page): Promise<void> {
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: async () => ({ getTracks: () => [{ stop() {} }] }),
      },
    });
    class Recorder {
      static isTypeSupported() {
        return true;
      }
      state = 'inactive';
      ondataavailable?: (event: { data: Blob }) => void;
      onstop?: () => void;
      start() {
        this.state = 'recording';
      }
      stop() {
        this.state = 'inactive';
        this.ondataavailable?.({
          data: new Blob(['clip'], { type: 'audio/webm' }),
        });
        this.onstop?.();
      }
    }
    Object.defineProperty(window, 'MediaRecorder', {
      configurable: true,
      value: Recorder,
    });
    Object.defineProperty(window, 'AudioContext', {
      configurable: true,
      value: undefined,
    });
  });
}

test.describe(`${PHONE.name}: every composer control by touch`, () => {
  onPhone(PHONE);

  for (const theme of ['light', 'dark'] as const)
    test(`Hands-off beside + opens the levels on a tap, and a level applies, sticks and closes (${theme})`, async ({
      page,
    }, info) => {
      // Hands-off asks once per install: forget an earlier spec's yes.
      await freshLevels(page);
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await asPairedPhone(page);
      await newConversation(page);
      await tapPath(page, [
        plus(page),
        settingsRow(page),
        page.getByRole('menuitem', { name: /^Approvals/ }),
        page.getByRole('menuitemradio', { name: /^Hands-off/ }),
      ]);
      const dialog = page.getByRole('alertdialog', {
        name: 'Turn on Hands-off?',
      });
      await dialog.getByRole('button', { name: 'Turn on' }).tap();
      await expect(dialog).toHaveCount(0);

      // The mark beside + is the way back: a tap opens the levels.
      const chip = page.getByRole('button', { name: 'Approvals: Hands-off' });
      await expect(chip).toBeInViewport();
      // No label left over the composer once the sheet has closed.
      await expect(page.getByRole('tooltip')).toHaveCount(0);
      await screenshot(page, info, `phone-controls-hands-off-${theme}`);
      await chip.tap();
      const levels = page.getByRole('menu', { name: 'Approvals' });
      await expect(levels).toBeInViewport();
      await expect(
        levels.getByRole('menuitemradio', { name: /^Hands-off/ }),
      ).toHaveAttribute('aria-checked', 'true');
      await screenshot(page, info, `phone-controls-approvals-${theme}`);
      await levels.getByRole('menuitemradio', { name: /^Auto/ }).tap();
      const settings = page.getByRole('menu', { name: 'Chat settings' });
      await expect(
        settings.getByRole('menuitem', { name: /^Approvals/ }),
      ).toContainText('Auto');
      await screenshot(page, info, `phone-controls-chosen-${theme}`);
      await closeSheet(page);
      await expect(chip).toHaveCount(0);
      await expect(page.getByRole('tooltip')).toHaveCount(0);
      await plus(page).tap();
      await expect(settingsRow(page)).toContainText('Approvals: Auto');
    });

  test('Agent, Mode, Skills, apps, Talk and Dictate each open on a tap, and a choice sticks', async ({
    page,
  }) => {
    await fakeMicrophone(page);
    await asPairedPhone(page);
    await newConversation(page);

    // Agent and Mode, one level below Chat settings.
    await tapPath(page, [
      plus(page),
      settingsRow(page),
      page.getByRole('menuitem', { name: /^Agent/ }),
      page.getByRole('menuitemradio', { name: /^Research/ }),
      page.getByRole('menuitem', { name: /^Mode/ }),
      page.getByRole('menuitemradio', { name: /^Chat only/ }),
    ]);
    await expect(page.getByRole('menuitem', { name: /^Agent/ })).toContainText(
      'Research',
    );
    await expect(page.getByRole('menuitem', { name: /^Mode/ })).toContainText(
      'Chat only',
    );
    await page.getByRole('menuitem', { name: 'Back', exact: true }).tap();

    // Apps, one level down, and back up to +.
    await page.getByRole('menuitem', { name: /^Use an app/ }).tap();
    await expect(page.getByRole('menu', { name: 'Use an app' })).toBeVisible();
    await page.getByRole('menuitem', { name: 'Back', exact: true }).tap();
    await expect(settingsRow(page)).toBeInViewport();

    // Skills opens its own sheet once + has closed.
    await page.getByRole('menuitem', { name: /^Skills/ }).tap();
    await expect(page.getByRole('menu')).toHaveCount(0);
    const skills = page.getByRole('dialog');
    await expect(skills).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(skills).toHaveCount(0);

    // Talk's choices, then away again.
    await page.getByRole('button', { name: 'Talk', exact: true }).tap();
    await expect(
      page.getByRole('menuitem', { name: /^Talk with Row-Bot/ }),
    ).toBeInViewport();
    await page.keyboard.press('Escape');
    await expect(page.getByRole('menu')).toHaveCount(0);

    // Dictate records, and a second tap writes what was said.
    await page.getByRole('button', { name: 'Dictate', exact: true }).tap();
    await page
      .getByRole('button', { name: 'Finish dictation', exact: true })
      .tap();
    await expect(composer(page)).toHaveValue('Browser dictated fixture text.');
  });

  for (const theme of ['light', 'dark'] as const)
    test(`a Talk that can't start says why on a tap (${theme})`, async ({
      page,
    }, info) => {
      // A host with no Talk and no Live voice: Talk is the one button.
      await page.route('**/voice/dictation/capability', async (route) => {
        const response = await route.fetch();
        const view = await response.json();
        await route.fulfill({
          response,
          json: {
            ...view,
            talk_available: false,
            talk_reason: 'host_unavailable',
            live_providers: [],
          },
        });
      });
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await asPairedPhone(page);
      await newConversation(page);
      const talk = page.getByRole('button', { name: 'Talk', exact: true });
      await expect(talk).toHaveAttribute('aria-disabled', 'true');
      // It looks held, not pressed: a dimmed glyph with no fill or edge, as an idle icon is.
      expect(
        await talk.evaluate((el) => {
          const style = getComputedStyle(el);
          return [style.backgroundColor, style.borderTopColor];
        }),
      ).toEqual(['rgba(0, 0, 0, 0)', 'rgba(0, 0, 0, 0)']);
      // Once the host's voice has been read.
      await expect(talk).toHaveAttribute(
        'title',
        'Talk isn’t available in this Row-Bot. Restart Row-Bot to try again.',
      );
      // Playwright waits for an aria-disabled control to enable; a finger does not.
      await talk.tap({ force: true });
      const why = page.getByRole('alert');
      await expect(why).toHaveText(
        'Talk isn’t available in this Row-Bot. Restart Row-Bot to try again.',
      );
      await expect(why).toBeInViewport();
      // Above the composer, inside its side padding: off its border and the screen's edge.
      const note = (await why.boundingBox())!;
      const frame = (await page.locator('.composer').boundingBox())!;
      const gutter = await page
        .locator('.composer')
        .evaluate((el) => parseFloat(getComputedStyle(el).paddingLeft));
      expect(note.x).toBeGreaterThanOrEqual(frame.x + gutter - 1);
      expect(note.x + note.width).toBeLessThanOrEqual(
        frame.x + frame.width - gutter + 1,
      );
      expect(note.y + note.height).toBeLessThan(frame.y);
      await screenshot(page, info, `phone-talk-why-${theme}`);
      // The next tap anywhere puts it away.
      await page
        .getByRole('heading', { name: 'What would you like to work on?' })
        .tap();
      await expect(why).toHaveCount(0);
    });

  test('Talk without the voice it answers in names it, and makes way for Dictate (5.5.2 T31)', async ({
    page,
  }, info) => {
    const needs =
      'Row-Bot needs the Kokoro voice to answer you. Set it up in Voice settings.';
    const missing = async (code: string) =>
      expect(
        (
          await page.request.post(`/__voice_needs_fixture/${code}`, {
            headers: fixtureHeaders(),
          })
        ).ok(),
      ).toBe(true);
    info.annotations.push({
      type: 'expected-console-error',
      description: JSON.stringify({
        owner: 'ConversationVoice',
        fixture: 'voice_needs_fixture refuses a start of Talk',
        signature:
          'Failed to load resource: the server responded with a status of 409 (Conflict)',
        count: 1,
      }),
    });
    // No Live voice key: Talk is one tap.
    await page.route('**/voice/dictation/capability', async (route) => {
      const response = await route.fetch();
      const view = await response.json();
      await route.fulfill({ response, json: { ...view, live_providers: [] } });
    });
    await missing('kokoro_model_missing');
    try {
      await fakeMicrophone(page);
      await asPairedPhone(page);
      await newConversation(page);
      const note = page.getByRole('alert').filter({ hasText: needs });
      await page.getByRole('button', { name: 'Talk', exact: true }).tap();
      await expect(note).toBeInViewport();
      await expect(
        note.getByRole('button', { name: 'Open Voice settings' }),
      ).toBeInViewport();

      await page.getByRole('button', { name: 'Dictate', exact: true }).tap();
      await expect(page.getByText(/^Listening\./)).toBeVisible();
      await expect(note).toHaveCount(0);
      await page
        .getByRole('button', { name: 'Cancel dictation', exact: true })
        .tap();
      await expect(
        page.getByRole('button', { name: 'Dictate', exact: true }),
      ).toBeVisible();
    } finally {
      await missing('nothing');
    }
  });

  for (const theme of ['light', 'dark'] as const)
    test(`while Row-Bot works the level changes on a tap, and every other row says why it waits (${theme})`, async ({
      page,
    }, info) => {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await asPairedPhone(page);
      const stop = await keepsWorking(page);
      await tapPath(page, [
        plus(page),
        settingsRow(page),
        page.getByRole('menuitem', { name: /^Approvals/ }),
      ]);
      await expect(
        page.getByText(/^Counts from Row-Bot's next action\./),
      ).toBeInViewport();
      await screenshot(page, info, `phone-working-levels-${theme}`);
      await page.getByRole('menuitemradio', { name: /^Block/ }).tap();
      const settings = page.getByRole('menu', { name: 'Chat settings' });
      await expect(
        settings.getByRole('menuitem', { name: /^Approvals/ }),
      ).toContainText(/Block$/);
      for (const name of [/^Agent/, /^Mode/]) {
        await tapWaiting(settings.getByRole('menuitem', { name }));
      }
      await screenshot(page, info, `phone-working-settings-${theme}`);
      await settings.getByRole('menuitem', { name: 'Back' }).tap();
      for (const name of [/^Use an app/, /^Skills/]) {
        await tapWaiting(page.getByRole('menuitem', { name }));
      }
      // The reply is still at work, and what it was told holds once it is done.
      await page.keyboard.press('Escape');
      await expect(stop).toBeVisible();
      await page.getByRole('button', { name: /^Model: / }).tap({ force: true });
      // Nothing went wrong: a notice, not an error.
      await expect(page.getByText(WAITS, { exact: true })).toBeInViewport();
      await expect(page.locator('.chat-error')).toHaveCount(0);
      await screenshot(page, info, `phone-working-model-${theme}`);
      await stop.tap();
      await expect(stop).toHaveCount(0);
      await tapPath(page, [plus(page), settingsRow(page)]);
      await expect(
        page.getByRole('menuitem', { name: /^Approvals/ }),
      ).toContainText(/Block$/);
    });

  for (const theme of ['light', 'dark'] as const)
    test(`an agent on Ask: the levels past it say why they aren't available (${theme})`, async ({
      page,
    }, info) => {
      await freshLevels(page);
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await asPairedPhone(page);
      await withAgentOnAsk(page, async (name) => {
        await newConversation(page);
        await tapPath(page, [
          plus(page),
          settingsRow(page),
          page.getByRole('menuitem', { name: /^Agent/ }),
        ]);
        // Last in a long list: it scrolls into view.
        await page
          .getByRole('menuitemradio', { name: new RegExp(`^${name}`) })
          .tap();
        const approvals = page.getByRole('menuitem', { name: /^Approvals/ });
        // The chat is on Auto; its turns run on Ask.
        await expect(approvals).toContainText(/Ask$/);
        await approvals.tap();
        const auto = page.getByRole('menuitemradio', { name: /^Auto/ });
        await expect(auto).toContainText(AGENT_LIMIT);
        await expect(auto).toHaveAttribute('aria-disabled', 'true');
        await screenshot(page, info, `phone-agent-limit-${theme}`);
        await page.getByRole('menuitem', { name: 'Back' }).tap();
        // Another agent gives the chat's own level back.
        await tapPath(page, [
          page.getByRole('menuitem', { name: /^Agent/ }),
          page.getByRole('menuitemradio', { name: /^Default/ }),
        ]);
        await expect(approvals).toContainText(/Auto$/);
      });
    });

  test('Send sits above the keyboard, and Stop stops a running reply', async ({
    page,
  }) => {
    await installVisualViewportFixture(page);
    await asPairedPhone(page);
    await newConversation(page);
    await composer(page).focus();
    await composer(page).fill('burst fixture');
    await setVisualViewportHeight(page, PHONE.use.viewport.height - KEYBOARD);
    const send = page.getByRole('button', { name: 'Send', exact: true });
    const box = (await send.boundingBox())!;
    expect(box.y + box.height).toBeLessThanOrEqual(
      PHONE.use.viewport.height - KEYBOARD,
    );
    await send.tap();
    await setVisualViewportHeight(page, PHONE.use.viewport.height);
    const stop = page.getByRole('button', { name: 'Stop', exact: true });
    await expect(stop).toBeInViewport();
    await stop.tap();
    await expect(stop).toHaveCount(0);
    await expect(composer(page)).toBeEditable();
  });

  for (const theme of ['light', 'dark'] as const)
    test(`a new chat never scrolls sideways, with a long title in Recent and a multi-line draft (${theme})`, async ({
      page,
    }, info) => {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await asPairedPhone(page);
      // A chat whose title can never fit on one line, with a word too long to
      // break. Pinned last, it leads Recent whatever earlier specs pinned.
      // Its own each run: the fixture server keeps every earlier run's chat,
      // and one more of the same name made two. At most 60 characters.
      const title = `Wide ${theme} Releasestepsplandraftreviewshipannounce ${randomUUID().slice(0, 8)}`;
      const named = await page.request.post(
        `/__p3_fixture/named-conversation/${encodeURIComponent(title)}?pinned=true`,
        { headers: fixtureHeaders() },
      );
      expect(named.ok()).toBe(true);

      await newConversation(page);
      const recent = page
        .getByRole('navigation', { name: 'Recent conversations' })
        .getByRole('link', { name: new RegExp(`^${title}`) });
      await expect(recent).toBeVisible();
      await composer(page).fill('Pack for the trip:\n- passport\n- charger');
      // Nothing scrolls sideways, and nothing is cut off at the right edge
      // (the conversation clips what overflows, so the page alone can't tell).
      const layout = await page.evaluate(() => {
        const client = document.documentElement.clientWidth;
        const log = document.querySelector('[role="log"]')!;
        const rows = [
          ...document.querySelectorAll(
            '.chat-empty-prompt, .chat-empty-recent a',
          ),
        ];
        return {
          client,
          page: document.documentElement.scrollWidth,
          log: log.scrollWidth - log.clientWidth,
          right: Math.max(
            ...rows.map((row) => row.getBoundingClientRect().right),
          ),
        };
      });
      expect(layout.page).toBeLessThanOrEqual(layout.client);
      expect(layout.log).toBeLessThanOrEqual(0);
      expect(layout.right).toBeLessThanOrEqual(layout.client);
      // The title is cut short with an ellipsis.
      expect(
        await recent
          .locator('.chat-empty-recent-title')
          .evaluate((title) => title.scrollWidth > title.clientWidth),
      ).toBe(true);
      await screenshot(page, info, `composer-phone-newline-${theme}`);
    });
});

test.describe('on a computer: the same controls', () => {
  for (const theme of ['light', 'dark'] as const)
    test(`an agent on Ask: the levels past it say why they aren't available (${theme})`, async ({
      page,
    }, info) => {
      await freshLevels(page);
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await withAgentOnAsk(page, async (name) => {
        await newConversation(page);
        await plus(page).click();
        await page.getByRole('menuitem', { name: /^Agent/ }).click();
        await page
          .getByRole('menuitemradio', { name: new RegExp(`^${name}`) })
          .click();
        await page.getByRole('button', { name: 'Approvals: Ask' }).click();
        for (const level of [/^Auto/, /^Hands-off/]) {
          const row = page.getByRole('menuitem', { name: level });
          await expect(row).toContainText(AGENT_LIMIT);
          await expect(row).toHaveAttribute('aria-disabled', 'true');
        }
        await screenshot(page, info, `desktop-agent-limit-${theme}`);
      });
    });

  for (const theme of ['light', 'dark'] as const)
    test(`the level changes, and the rest says why it waits (${theme})`, async ({
      page,
    }, info) => {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      const stop = await keepsWorking(page);
      await page.getByRole('button', { name: /^Approvals: / }).click();
      await expect(
        page.getByText(/^Counts from Row-Bot's next action\./),
      ).toBeVisible();
      await screenshot(page, info, `desktop-working-levels-${theme}`);
      await page.getByRole('menuitem', { name: /^Block/ }).click();
      await expect(
        page.getByRole('button', { name: 'Approvals: Block' }),
      ).toBeVisible();
      await plus(page).click();
      const agent = page.getByRole('menuitem', { name: /^Agent/ });
      await agent.click({ force: true });
      await expect(agent).toContainText(WAITS);
      await screenshot(page, info, `desktop-working-rows-${theme}`);
      await page.keyboard.press('Escape');
      await page
        .getByRole('button', { name: 'Model', exact: true })
        .click({ force: true });
      await expect(page.getByText(WAITS, { exact: true })).toBeVisible();
      await expect(page.locator('.chat-error')).toHaveCount(0);
      await screenshot(page, info, `desktop-working-model-${theme}`);
      await expect(stop).toBeVisible();
      await stopReply(stop);
    });
});

/*
 * U131: while a reply runs, the next message is sent right after picking
 * another approval level, on a line where every answer takes 300 ms.
 */
const NEXT = 'And tidy up after that';
const queueButton = (page: Page) =>
  page.getByRole('button', { name: 'Queue message', exact: true });
const reason = (page: Page) => page.locator('.chat-error');

/** Every answer 300 ms late, and the change held until `save` says how it goes. */
async function lateAnswers(page: Page) {
  const messages: { revision: string; status: number }[] = [];
  let changes = 0;
  let decide!: (saved: boolean) => void;
  const decided = new Promise<boolean>((resolve) => (decide = resolve));
  await page.route('**/api/v1/**', async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 300));
    const body = route.request().postData() ?? '';
    if (
      body.includes('"type":"conversation.controls"') &&
      (changes += 1) === 1 &&
      !(await decided)
    ) {
      // Row-Bot refuses it: no other agent while a reply runs.
      const refused = JSON.parse(body);
      refused.payload.profile_id = 'another-agent';
      await route.fallback({ postData: JSON.stringify(refused) });
      return;
    }
    await route.fallback().catch(() => undefined);
  });
  page.on('response', (response) => {
    const body = response.request().postData() ?? '';
    if (body.includes('"type":"conversation.steer"'))
      messages.push({
        revision: JSON.parse(body).expected_revision,
        status: response.status(),
      });
  });
  return { messages, save: decide };
}

/** The one change or message Row-Bot refuses on purpose shows in the browser's console. */
function expectOneRefusal(info: TestInfo): void {
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature:
        'Failed to load resource: the server responded with a status of 409 (Conflict)',
      count: 1,
      owner: 'phone-composer-controls',
      fixture: 'a level or a message Row-Bot refuses',
    }),
  });
}

/** Picks Block, by finger on a phone. */
async function pickBlock(page: Page, phone: boolean): Promise<void> {
  if (!phone) {
    await page.getByRole('button', { name: /^Approvals: / }).click();
    await page.getByRole('menuitem', { name: /^Block/ }).click();
    return;
  }
  await tapPath(page, [
    plus(page),
    settingsRow(page),
    page.getByRole('menuitem', { name: /^Approvals/ }),
    page.getByRole('menuitemradio', { name: /^Block/ }),
  ]);
  await closeSheet(page);
}

/** Enter twice, or two taps on Queue message. */
async function sendTwice(page: Page, phone: boolean): Promise<void> {
  if (phone) {
    const box = (await queueButton(page).boundingBox())!;
    const at = [box.x + box.width / 2, box.y + box.height / 2] as const;
    await page.touchscreen.tap(...at);
    await page.touchscreen.tap(...at);
    return;
  }
  await composer(page).press('Enter');
  await composer(page).press('Enter');
}

async function levelIs(page: Page, phone: boolean, level: RegExp) {
  if (!phone) {
    await expect(
      page.getByRole('button', { name: /^Approvals: / }),
    ).toHaveAccessibleName(level);
    return;
  }
  await tapPath(page, [plus(page), settingsRow(page)]);
  await expect(
    page.getByRole('menuitem', { name: /^Approvals/ }),
  ).toContainText(level);
  await closeSheet(page);
}

for (const phone of [false, true])
  test.describe(`a message right after another level, on a slow line (U131), ${phone ? 'phone' : 'computer'}`, () => {
    if (phone) onPhone(PHONE);

    test('it waits for the level, then goes once', async ({ page }, info) => {
      if (phone) await asPairedPhone(page);
      const stop = await keepsWorking(page);
      await composer(page).fill(NEXT);
      const { messages, save } = await lateAnswers(page);
      await pickBlock(page, phone);
      await sendTwice(page, phone);
      await page.waitForTimeout(600);
      expect(messages).toEqual([]);
      await expect(composer(page)).toHaveValue(NEXT);
      await screenshot(page, info, `waits-for-level-${phone}`);
      save(true);
      await expect(page.getByText('1 message waiting')).toBeVisible();
      await expect(composer(page)).toHaveValue('');
      // Once, and never refused on the way.
      await page.waitForTimeout(800);
      expect(messages.map(({ status }) => status)).toEqual([202]);
      await expect(reason(page)).toHaveCount(0);
      await levelIs(page, phone, /Block$/);
      await stopReply(stop);
    });

    test('a level that is not saved keeps it in the box, with why until the next press', async ({
      page,
    }, info) => {
      expectOneRefusal(info);
      if (phone) await asPairedPhone(page);
      const stop = await keepsWorking(page);
      await composer(page).fill(NEXT);
      const { messages, save } = await lateAnswers(page);
      await pickBlock(page, phone);
      await sendTwice(page, phone);
      save(false);
      await expect(reason(page)).toContainText(
        /^Your message wasn't sent\. The approval level wasn't changed to Block\. This chat is on (?!Block)/,
      );
      // The button shows the level that holds.
      if (!phone) await levelIs(page, phone, /^Approvals: (?!Block)/);
      await page.waitForTimeout(2_000);
      await expect(reason(page)).toBeVisible();
      await expect(composer(page)).toHaveValue(NEXT);
      expect(messages).toEqual([]);
      await screenshot(page, info, `level-not-saved-${phone}`);
      await queueButton(page).click();
      await expect(page.getByText('1 message waiting')).toBeVisible();
      await expect(reason(page)).toHaveCount(0);
      expect(messages).toHaveLength(1);
      await stopReply(stop);
    });

    test('a level changed on another device still keeps it, with a reason that stays', async ({
      page,
    }, info) => {
      expectOneRefusal(info);
      if (phone) await asPairedPhone(page);
      const stop = await keepsWorking(page);
      await composer(page).fill(NEXT);
      const { messages } = await lateAnswers(page);
      // This window hears of it only as its message is refused.
      let elsewhere = false;
      await page.route('**/api/v1/conversations/*/commands', async (route) => {
        if (!route.request().postData()?.includes('"conversation.steer"'))
          return route.fallback();
        elsewhere = true;
        const other = JSON.parse(route.request().postData()!);
        await route.fallback({
          postData: JSON.stringify({ ...other, expected_revision: '999' }),
        });
      });
      await page.route('**/api/v1/conversations/*/workspace', async (route) => {
        if (!elsewhere) return route.fallback();
        const response = await route.fetch();
        const json = await response.json();
        json.controls.approval_mode = 'full';
        await route.fulfill({ response, json });
      });
      await queueButton(page).click();
      await expect(reason(page)).toContainText(
        "Your message wasn't sent, because this chat's approval level or incognito was changed at the same moment, here or on another device.",
      );
      await page.waitForTimeout(2_000);
      await expect(reason(page)).toBeVisible();
      await expect(composer(page)).toHaveValue(NEXT);
      expect(messages).toHaveLength(1);
      await screenshot(page, info, `level-changed-elsewhere-${phone}`);
      await stopReply(stop);
    });
  });
