import type { Locator, Page } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { onPhone, PHONES } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import { composer, newConversation } from './unified-helpers';

// The phone look of a chat: the message field is one row until there is a
// draft, the first letter moves no message, suggestions are names, and the
// cards and quiet steps keep 44px for a finger however small they are drawn.
const CHAT = '/app-v2/conversations/b1-workshop-chat';
const TAP = 43.9; // 44, less a rounding of the screen's own pixels.

const form = (page: Page) =>
  page.getByRole('form', { name: 'Message composer' });
const field = (page: Page) => form(page).locator('.composer-field');
const button = (page: Page, name: string) =>
  form(page).getByRole('button', { name, exact: true });
const box = async (target: Locator) => (await target.boundingBox())!;
const middle = async (target: Locator) => {
  const at = await box(target);
  return at.y + at.height / 2;
};

async function largeText(page: Page): Promise<void> {
  await page.addStyleTag({
    content: ':root { font-size: 200% !important }',
  });
}

/** Three exchanges in a window too low for them, at the newest. */
async function openChat(page: Page, height = 520): Promise<void> {
  const seeded = await page.request.post('/__b1_fixture/seed', {
    headers: fixtureHeaders(),
  });
  expect(seeded.ok()).toBe(true);
  await page.setViewportSize({ ...page.viewportSize()!, height });
  await page.goto(CHAT);
  await expect(
    page.getByRole('article', { name: 'Row-Bot message' }),
  ).toHaveCount(3);
  // A draft another test left comes with the messages.
  await composer(page).fill('');
  await expect
    .poll(() =>
      page
        .locator('.transcript')
        .evaluate((log) => log.scrollHeight - log.clientHeight - log.scrollTop),
    )
    .toBeLessThanOrEqual(1);
}

/** Every visible button and link in it, at least 44px both ways. */
async function fingerSized(target: Locator): Promise<void> {
  const small = await target.locator('button, a').evaluateAll(
    (controls, tap) =>
      controls
        .map((control) => {
          const { width, height } = control.getBoundingClientRect();
          return {
            name: control.getAttribute('aria-label') ?? control.textContent,
            width,
            height,
          };
        })
        .filter(({ width, height }) => width > 0 && height > 0)
        .filter(({ width, height }) => width < tap || height < tap),
    TAP,
  );
  expect(small).toEqual([]);
}

for (const width of [360, 375, 390, 412])
  test.describe(`${width} wide`, () => {
    onPhone({
      ...PHONES[0],
      use: { ...PHONES[0].use, viewport: { width, height: 800 } },
    });

    // WebKit cut the scroll position short by the second row's height.
    test('one letter, typed and deleted, moves no message in a long or a short chat', async ({
      page,
    }) => {
      for (const height of [520, 1100]) {
        await openChat(page, height);
        const newest = page
          .getByRole('article', { name: 'Row-Bot message' })
          .last();
        const before = await box(newest);
        await composer(page).focus();
        for (const [key, sends] of [
          ['H', true],
          ['Backspace', false],
        ] as const) {
          await page.keyboard.press(key);
          await expect(button(page, 'Send')).toBeVisible({ visible: sends });
          for (const wait of [0, 300]) {
            await page.waitForTimeout(wait);
            const { y } = await box(newest);
            expect(Math.abs(y - before.y), `${key} at ${height}`).toBeLessThan(
              1.01,
            );
          }
        }
        // Nor does an emptied last line put the field over one.
        for (const key of ['a', 'Shift+Enter', 'b', 'Backspace']) {
          await page.keyboard.press(key);
          await page.waitForTimeout(100);
          const at = await box(newest);
          expect(at.y + at.height, `${key} at ${height}`).toBeLessThanOrEqual(
            (await box(field(page))).y,
          );
        }
        await expect(
          page.getByRole('button', { name: 'Latest messages' }),
        ).toHaveCount(0);
      }
    });
  });

test.describe('at 360', () => {
  onPhone({
    ...PHONES[0],
    use: { ...PHONES[0].use, viewport: { width: 360, height: 800 } },
  });

  test('the message field is one row until there is a draft', async ({
    page,
  }, info) => {
    await newConversation(page);
    const plus = button(page, 'Add files and more');
    const last = button(page, "Keep going until it's done");
    const row = await middle(composer(page));
    expect(Math.abs((await middle(plus)) - row)).toBeLessThan(2);
    expect(Math.abs((await middle(last)) - row)).toBeLessThan(2);
    expect((await box(field(page))).height).toBeLessThanOrEqual(52);
    await fingerSized(field(page));
    await screenshot(page, info, 'phone-chat-empty-field');

    await composer(page).tap();
    await page.keyboard.type('Hi');
    await expect(composer(page)).toBeFocused();
    expect(
      await composer(page).evaluate(
        (input: HTMLTextAreaElement) => input.selectionStart,
      ),
    ).toBe(2);
    expect(
      (await middle(plus)) - (await middle(composer(page))),
    ).toBeGreaterThan(30);
    await expect(button(page, 'Send')).toBeVisible();
    await fingerSized(field(page));
    await page.keyboard.press('Backspace');
    await page.keyboard.press('Backspace');
    await expect(composer(page)).toBeFocused();
    expect((await box(field(page))).height).toBeLessThanOrEqual(52);
  });

  for (const large of [false, true])
    test(`the first letter moves no message and covers none${large ? ', also at twice the size' : ''}`, async ({
      page,
    }, info) => {
      await openChat(page);
      if (large) await largeText(page);
      const log = page.locator('.transcript');
      await log.evaluate((element) => (element.scrollTop = 1e6));
      const newest = page
        .getByRole('article', { name: 'Row-Bot message' })
        .last();
      const before = await box(newest);
      await composer(page).focus();
      await page.keyboard.type('H');
      await expect(button(page, 'Send')).toBeVisible();
      // Where it is, and stays: nothing scrolls there a moment later either.
      for (const wait of [0, 300]) {
        await page.waitForTimeout(wait);
        const after = await box(newest);
        expect(Math.abs(after.y - before.y)).toBeLessThanOrEqual(1);
        expect(after.y + after.height).toBeLessThanOrEqual(
          (await box(field(page))).y,
        );
      }
      await screenshot(
        page,
        info,
        `phone-chat-first-letter${large ? '-200' : ''}`,
      );
      await page.keyboard.press('Backspace');
      await expect(button(page, 'Send')).toBeHidden();
      expect(Math.abs((await box(newest)).y - before.y)).toBeLessThanOrEqual(1);

      // A draft of several lines pushes the messages up, and covers none.
      await composer(page).fill('One\nTwo\nThree\nFour');
      await expect
        .poll(async () => {
          const at = await box(newest);
          return (await box(field(page))).y - (at.y + at.height);
        })
        .toBeGreaterThanOrEqual(0);
    });

  test('someone reading further up keeps their place when they type', async ({
    page,
  }) => {
    await openChat(page);
    const log = page.locator('.transcript');
    await log.evaluate((element) => (element.scrollTop = 0));
    const first = page.getByRole('article').first();
    await expect(
      page.getByRole('button', { name: 'Latest messages' }),
    ).toBeVisible();
    const before = await box(first);
    await composer(page).focus();
    await page.keyboard.type('H');
    await expect(button(page, 'Send')).toBeVisible();
    expect((await box(first)).y).toBeCloseTo(before.y, 0);
    // The way back to the newest stays in reach, above the field.
    const latest = await box(
      page.getByRole('button', { name: 'Latest messages' }),
    );
    expect(latest.y + latest.height).toBeLessThanOrEqual(
      (await box(field(page))).y,
    );
    await page.getByRole('button', { name: 'Latest messages' }).tap();
    await expect(
      page.getByRole('article', { name: 'Row-Bot message' }).last(),
    ).toBeInViewport({ ratio: 1 });
  });

  test('a suggestion is a name; its whole message is in the field to read, not sent', async ({
    page,
  }, info) => {
    await newConversation(page);
    await page.getByRole('button', { name: 'More ideas' }).tap();
    const ideas = page
      .getByRole('group', { name: 'Example prompts' })
      .getByRole('button');
    await expect(ideas).toHaveCount(6);
    await fingerSized(page.locator('.chat-empty'));
    await screenshot(page, info, 'phone-chat-suggestions');
    for (const idea of await ideas.all()) {
      await composer(page).fill('');
      await idea.scrollIntoViewIfNeeded();
      await idea.tap();
      await expect(composer(page)).not.toHaveValue('');
      await expect(composer(page)).toBeFocused();
      const cut = await composer(page).evaluate(
        (input) => input.scrollHeight - input.clientHeight,
      );
      expect(cut).toBeLessThanOrEqual(1);
    }
    await expect(page.getByRole('article')).toHaveCount(0);
  });

  test('the approval and the interrupted card: small pills, a finger wide', async ({
    page,
  }, info) => {
    await newConversation(page);
    await composer(page).fill('Save the cut list outside files fixture');
    await button(page, 'Send').tap();
    const card = page.getByRole('complementary', {
      name: /^Approval required/,
    });
    const deny = card.getByRole('button', { name: 'Deny', exact: true });
    const approve = card.getByRole('button', { name: 'Approve', exact: true });
    await expect(approve).toBeEnabled();
    await fingerSized(card);
    expect((await box(deny)).width).toBeCloseTo((await box(approve)).width, 0);
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme });
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-chat-approval-${colorScheme}`);
      await accessibility(page, info, `phone-chat-approval-${colorScheme}`);
    }
    // The steps' lines above it are a finger high too.
    for (const line of await page.locator('.activity-summary').all())
      expect((await box(line)).height).toBeGreaterThanOrEqual(TAP);
    // With text twice the size each word stays whole.
    await largeText(page);
    for (const choice of [deny, approve])
      expect(
        await choice.evaluate((node) => {
          const words = document.createRange();
          words.selectNodeContents(node);
          return new Set(
            [...words.getClientRects()].map((line) => Math.round(line.top)),
          ).size;
        }),
      ).toBe(1);
    await assertNoOverflow(page);
    await deny.tap();
    await expect(card).toHaveCount(0);

    await newConversation(page);
    await composer(page).fill('fail first draft');
    await button(page, 'Send').tap();
    const notice = page.locator('.turn-notice');
    await expect(
      notice.getByRole('button', { name: /^(Resume|Retry)$/ }),
    ).toBeVisible();
    await fingerSized(notice);
    await screenshot(page, info, 'phone-chat-interrupted');
  });

  test('a message needs no picture of you, and still says it is yours', async ({
    page,
  }, info) => {
    await openChat(page, 800);
    const mine = page.getByRole('article', { name: 'You message' });
    await expect(mine).toHaveCount(3);
    await expect(
      page.locator('.message-user .turn-marker:visible'),
    ).toHaveCount(0);
    await assertNoOverflow(page);
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme });
      await accessibility(page, info, `phone-chat-${colorScheme}`);
    }
  });
});
