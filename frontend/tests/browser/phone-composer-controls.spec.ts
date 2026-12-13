import type { Page } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES, tapPath } from './phone-helpers';
import {
  fixtureHeaders,
  installVisualViewportFixture,
  setVisualViewportHeight,
} from './surface-helpers';
import { composer, newConversation } from './unified-helpers';

// Every control the phone's composer opens, tapped with a finger: each opens
// on the tap, a choice applies and sticks, and it closes again (item 5).
const PHONE = PHONES[1];
const KEYBOARD = 336;

const plus = (page: Page) =>
  page.getByRole('button', { name: 'Add files and more', exact: true });
const settingsRow = (page: Page) =>
  page.getByRole('menuitem', { name: /^Chat settings/ });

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
      const reset = await page.request.post(
        '/__a0_fixture/full-autonomy/reset',
        { headers: fixtureHeaders() },
      );
      expect(reset.ok()).toBe(true);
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
      await expect(page.getByRole('menu')).toHaveCount(0);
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
    ]);
    await expect(page.getByRole('menu')).toHaveCount(0);
    await tapPath(page, [
      plus(page),
      settingsRow(page),
      page.getByRole('menuitem', { name: /^Mode/ }),
      page.getByRole('menuitemradio', { name: /^Chat only/ }),
    ]);
    await expect(page.getByRole('menu')).toHaveCount(0);
    await tapPath(page, [plus(page), settingsRow(page)]);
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
      // A first message whose title can never fit on one line, with a word
      // too long to break.
      await newConversation(page);
      await composer(page).fill(
        `Release notes ${theme} Releasestepsplandraftreviewshipannounce and then the follow-up notes for everyone`,
      );
      await page.getByRole('button', { name: 'Send', exact: true }).tap();
      await expect(
        page.getByRole('article', { name: 'You message' }),
      ).toHaveCount(1);

      await newConversation(page);
      const recent = page
        .getByRole('navigation', { name: 'Recent conversations' })
        .getByRole('link', { name: new RegExp(`^Release notes ${theme}`) });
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
