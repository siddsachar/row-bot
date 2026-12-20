import type { Page } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import {
  blockFixtureServiceWorkers,
  composer,
  newConversation,
} from './unified-helpers';

test.use({ serviceWorkers: 'allow' });
test.beforeEach(async ({ context }) => {
  await blockFixtureServiceWorkers(context);
});

const sentMessage = (page: Page, text: string) =>
  page.getByRole('article', { name: 'You message' }).filter({ hasText: text });

test.describe('desktop keys', () => {
  test.skip(
    ({ hasTouch }) => hasTouch,
    'A touch device keeps Return for a new line',
  );
  for (const theme of ['light', 'dark'] as const) {
    test(`lists, nesting and a code block type as Markdown and send formatted (${theme})`, async ({
      page,
    }, info) => {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await newConversation(page);
      const box = composer(page);
      await expect(box).toHaveAttribute('enterkeyhint', 'send');
      await box.focus();
      const keys = page.keyboard;
      await keys.type('Release steps:');
      await keys.press('Shift+Enter');
      await keys.type('1. Plan');
      await keys.press('Enter');
      // Undo takes back the continued item in one step.
      await expect(box).toHaveValue('Release steps:\n1. Plan\n2. ');
      await keys.press('ControlOrMeta+z');
      await expect(box).toHaveValue('Release steps:\n1. Plan');
      await keys.press('Enter');
      await keys.press('Tab');
      await keys.type('Draft the notes');
      await keys.press('Enter');
      await keys.type('Review them');
      await keys.press('Enter');
      // An empty nested item steps back out.
      await keys.press('Enter');
      await keys.type('Ship');
      await keys.press('Enter');
      // An empty top-level item ends the list; the caret stays on its line.
      await keys.press('Enter');
      await keys.type('```py');
      await keys.press('Enter');
      await keys.type("print('shipped')");
      await keys.press('Enter');
      // Enter on the block's empty last line leaves it.
      await keys.press('Enter');
      await keys.type('Thanks');
      await expect(box).toHaveValue(
        [
          'Release steps:',
          '1. Plan',
          '   1. Draft the notes',
          '   2. Review them',
          '2. Ship',
          '```py',
          "print('shipped')",
          '```',
          'Thanks',
        ].join('\n'),
      );
      await screenshot(page, info, `composer-formatting-typed-${theme}`);

      await keys.press('ControlOrMeta+Enter');
      const sent = sentMessage(page, 'Release steps:');
      await expect(sent).toHaveCount(1);
      await expect(box).toHaveValue('');
      const steps = sent.locator('ol').first();
      await expect(steps.locator(':scope > li')).toHaveCount(2);
      await expect(
        steps.locator(':scope > li').first().locator('ol > li'),
      ).toHaveText(['Draft the notes', 'Review them']);
      await expect(sent.locator('pre')).toContainText("print('shipped')");
      await screenshot(page, info, `composer-formatting-sent-${theme}`);
    });
  }

  test('formatted text pastes as Markdown', async ({ page }) => {
    await newConversation(page);
    const box = composer(page);
    // Really copied from a page: Firefox hands a paste event made by a script no data.
    await page.evaluate(() => {
      const copied = document.createElement('div');
      copied.id = 'copied';
      copied.innerHTML =
        '<h3>Notes</h3><ul><li><strong>One</strong></li><li>Two</li></ul>';
      document.body.append(copied);
      getSelection()!.selectAllChildren(copied);
    });
    await page.keyboard.press('ControlOrMeta+c');
    await page.evaluate(() => document.getElementById('copied')!.remove());
    await box.focus();
    await page.keyboard.press('ControlOrMeta+v');
    await expect(box).toHaveValue('### Notes\n\n- **One**\n- Two');
  });
});

test.describe('phone keys', () => {
  test.use({
    viewport: { width: 390, height: 844 },
    hasTouch: true,
    isMobile: true,
  });
  test.skip(
    ({ browserName }) => browserName === 'firefox',
    'Firefox has no mobile emulation',
  );

  for (const theme of ['light', 'dark'] as const) {
    test(`Return adds a line and Send sends (${theme})`, async ({
      page,
    }, info) => {
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await newConversation(page);
      const box = composer(page);
      await expect(box).toHaveAttribute('enterkeyhint', 'enter');
      await box.focus();
      await page.keyboard.type('Pack for the trip:');
      await page.keyboard.press('Enter');
      await page.keyboard.type('- passport');
      await page.keyboard.press('Enter');
      await page.keyboard.type('charger');
      await expect(box).toHaveValue(
        'Pack for the trip:\n- passport\n- charger',
      );
      await expect(sentMessage(page, 'Pack for the trip:')).toHaveCount(0);
      await screenshot(page, info, `composer-phone-newline-${theme}`);

      await page.getByRole('button', { name: 'Send', exact: true }).tap();
      const sent = sentMessage(page, 'Pack for the trip:');
      await expect(sent).toHaveCount(1);
      await expect(sent.locator('ul > li')).toHaveText(['passport', 'charger']);
      await expect(box).toHaveValue('');
      await screenshot(page, info, `composer-phone-sent-${theme}`);
    });
  }
});
