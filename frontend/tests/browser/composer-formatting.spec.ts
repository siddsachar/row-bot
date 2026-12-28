import type { Page } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import {
  blockFixtureServiceWorkers,
  composer,
  fixtureState,
  newConversation,
  releaseProducer,
} from './unified-helpers';

test.use({ serviceWorkers: 'allow' });
test.beforeEach(async ({ context }) => {
  await blockFixtureServiceWorkers(context);
});

const sentMessage = (page: Page, text: string) =>
  page.getByRole('article', { name: 'You message' }).filter({ hasText: text });

const replies = async (page: Page) => (await fixtureState(page)).calls.length;

/** Lets the reply to the message sent after *before* replies end: held, Buddy would show it in the specs after. */
async function letReplyEnd(page: Page, before: number): Promise<void> {
  await expect.poll(() => replies(page)).toBeGreaterThan(before);
  await releaseProducer(page, (await fixtureState(page)).calls.at(-1)!);
  await expect(
    page.getByText('Synthetic stream settled.', { exact: false }),
  ).toBeVisible();
}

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

      const before = await replies(page);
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
      await letReplyEnd(page, before);
    });
  }

  test('formatted text pastes as Markdown', async ({ page, browserName }) => {
    test.skip(
      browserName === 'firefox',
      'Firefox hands a paste event made by a script no data',
    );
    await newConversation(page);
    const box = composer(page);
    await box.focus();
    await box.evaluate((field) => {
      const data = new DataTransfer();
      data.setData('text/plain', 'Notes One Two');
      data.setData(
        'text/html',
        '<h3>Notes</h3><ul><li><strong>One</strong></li><li>Two</li></ul>',
      );
      field.dispatchEvent(
        new ClipboardEvent('paste', {
          clipboardData: data,
          bubbles: true,
          cancelable: true,
        }),
      );
    });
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

      const before = await replies(page);
      await page.getByRole('button', { name: 'Send', exact: true }).tap();
      const sent = sentMessage(page, 'Pack for the trip:');
      await expect(sent).toHaveCount(1);
      await expect(sent.locator('ul > li')).toHaveText(['passport', 'charger']);
      await expect(box).toHaveValue('');
      await screenshot(page, info, `composer-phone-sent-${theme}`);
      await letReplyEnd(page, before);
    });
  }
});

test('a key typed restyles the message box, not the chat above it', async ({
  page,
}) => {
  await newConversation(page);
  const box = composer(page);
  await box.focus();
  await page.keyboard.type('Hello');
  // A key changes the field's text. A `:has()` rule on anything around both
  // the field and the messages makes the browser check them all again.
  const around = await box.evaluate((field) => {
    const subjects = new Set<string>();
    // The element a `:has()` hangs on: what stands before it, up to a space,
    // a combinator, a comma or the bracket it sits in; first in a bracket
    // (`.row:not(:has(…))`), what stands before that.
    const subject = (selector: string, at: number): string => {
      let depth = 0;
      let from = at;
      let inside = false;
      for (; from > 0; from--) {
        const before = selector[from - 1];
        if (before === ')') depth++;
        else if (before === '(' && !depth--) {
          inside = true;
          break;
        } else if (!depth && /[\s>+~,]/.test(before)) break;
      }
      if (from < at) return selector.slice(from, at);
      return inside
        ? subject(selector, selector.lastIndexOf(':', from - 1))
        : '*';
    };
    const read = (rules: CSSRuleList) => {
      for (const rule of rules) {
        if (rule instanceof CSSStyleRule)
          for (const found of rule.selectorText.matchAll(/:has\(/g))
            subjects.add(subject(rule.selectorText, found.index));
        if ('cssRules' in rule) read((rule as CSSGroupingRule).cssRules);
      }
    };
    for (const sheet of document.styleSheets) read(sheet.cssRules);
    const wide: string[] = [];
    const chat = field.closest('.chat-workspace');
    for (let at = chat; at; at = at.parentElement)
      for (const each of subjects) if (at.matches(each)) wide.push(each);
    return { chat: Boolean(chat), rules: subjects.size > 0, wide };
  });
  expect(around).toEqual({ chat: true, rules: true, wide: [] });
});
