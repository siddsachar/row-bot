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

// A phone whose person chose text twice the size: names take a second line,
// what stood beside a name goes under it, and no line covers another.
const box = async (target: Locator) => (await target.boundingBox())!;
const bottom = async (target: Locator) => {
  const { y, height } = await box(target);
  return y + height;
};

async function largeText(page: Page): Promise<void> {
  await page.addStyleTag({
    content: ':root { font-size: calc(87.5% * 2) !important }',
  });
  await expect(page.locator('html')).toHaveAttribute('data-large-text', '');
}

/** How far the words in it reach past its own box, up or down. */
const wordsPast = (target: Locator) =>
  target.evaluate((node) => {
    const own = node.getBoundingClientRect();
    const words = document.createRange();
    words.selectNodeContents(node);
    return Math.max(
      0,
      ...[...words.getClientRects()]
        .filter(({ width }) => width > 1)
        .map(({ top, bottom }) => Math.max(own.top - top, bottom - own.bottom)),
    );
  });

/** The width a field's hint needs, less the width it has. */
const hintCut = (field: Locator) =>
  field.evaluate((input: HTMLInputElement | HTMLTextAreaElement) => {
    const style = getComputedStyle(input);
    const pen = document.createElement('canvas').getContext('2d')!;
    pen.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    const room =
      input.clientWidth -
      parseFloat(style.paddingLeft) -
      parseFloat(style.paddingRight);
    return pen.measureText(input.placeholder).width - room;
  });

async function seed(page: Page): Promise<void> {
  const seeded = await page.request.post('/__b1_fixture/seed', {
    headers: fixtureHeaders(),
  });
  expect(seeded.ok()).toBe(true);
}

test.describe('at 360, text twice the size', () => {
  onPhone({
    ...PHONES[0],
    use: { ...PHONES[0].use, viewport: { width: 360, height: 800 } },
  });

  test('a chat: its name over its model, its steps and its hint, each whole', async ({
    page,
  }, info) => {
    await newConversation(page);
    await composer(page).fill('Save the cut list outside files fixture');
    await page.getByRole('button', { name: 'Send', exact: true }).tap();
    const card = page.getByRole('complementary', {
      name: /^Approval required/,
    });
    await expect(card).toBeVisible();
    await largeText(page);
    const header = page.locator('.conversation-heading');
    const model = header.locator('.conversation-model-switch');
    expect(await bottom(header.locator('h1'))).toBeLessThanOrEqual(
      (await box(model)).y +
        (await model.evaluate((node) =>
          parseFloat(getComputedStyle(node).paddingTop),
        )) +
        1,
    );
    expect(await wordsPast(model)).toBeLessThanOrEqual(1);
    for (const line of await page.locator('.activity-summary').all())
      expect(await wordsPast(line)).toBeLessThanOrEqual(1);
    await expect.poll(() => hintCut(composer(page))).toBeLessThanOrEqual(0);
    for (const colorScheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme });
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-large-text-chat-${colorScheme}`);
      await accessibility(page, info, `phone-large-text-chat-${colorScheme}`);
    }
    await card.getByRole('button', { name: 'Deny', exact: true }).tap();
    await expect(card).toHaveCount(0);
  });

  test('Recent, on Home and in a new chat: the time goes under the name', async ({
    page,
  }, info) => {
    await seed(page);
    await page.goto('/app-v2/');
    await largeText(page);
    const home = page
      .locator('.overview-row-button')
      .filter({ has: page.locator('.overview-row-time') })
      .first();
    await expect(home).toBeVisible();
    expect(
      (await box(home.locator('.overview-row-time'))).y,
    ).toBeGreaterThanOrEqual(
      (await bottom(home.locator('.overview-row-title'))) - 1,
    );
    await assertNoOverflow(page);
    await screenshot(page, info, 'phone-large-text-home');

    await newConversation(page);
    await largeText(page);
    const recent = page.locator('.chat-empty-recent a').first();
    const name = recent.locator('.chat-empty-recent-title');
    expect((await box(recent.locator('time'))).y).toBeGreaterThanOrEqual(
      (await bottom(name)) - 1,
    );
    // The name has the row, less its icon.
    expect((await box(name)).width).toBeGreaterThan(200);
    await assertNoOverflow(page);
    await screenshot(page, info, 'phone-large-text-new-chat');
  });

  test('Chats, Knowledge and Models: hints are whole, tabs are in reach, words stay in their buttons', async ({
    page,
  }, info) => {
    await seed(page);
    await page.goto('/app-v2/library');
    await largeText(page);
    // Its hint is short; its name still says all it searches.
    const search = page.getByRole('searchbox', { name: /titles/i });
    await expect(search).toHaveAttribute('placeholder', 'Search');
    expect(await hintCut(search)).toBeLessThanOrEqual(0);
    await assertNoOverflow(page);
    await screenshot(page, info, 'phone-large-text-chats');

    await page.goto('/app-v2/?tab=knowledge');
    await largeText(page);
    const tabs = page.locator('.phone-switch').getByRole('radio');
    await expect(tabs).toHaveCount(3);
    for (const tab of await tabs.all()) {
      const at = await box(tab);
      expect(at.x).toBeGreaterThanOrEqual(0);
      expect(at.x + at.width).toBeLessThanOrEqual(360);
    }
    await assertNoOverflow(page);
    await screenshot(page, info, 'phone-large-text-knowledge');

    // Settings' own lines say what is needed: whole, however many lines.
    await page.goto('/app-v2/settings');
    const line = page.locator('.phone-settings-notify .phone-row-meta');
    await expect(line).toBeVisible();
    await largeText(page);
    await line.evaluate((node) => {
      node.textContent = 'Needs Row-Bot over HTTPS, such as through Tailscale.';
    });
    expect(
      await line.evaluate((node) => node.scrollHeight - node.clientHeight),
    ).toBeLessThanOrEqual(1);

    await page.goto('/app-v2/settings/models');
    const main = page.getByRole('button', { name: 'Main model', exact: true });
    await expect(main).toBeVisible();
    await largeText(page);
    expect(await wordsPast(main)).toBeLessThanOrEqual(1);
    expect((await box(main)).height).toBeGreaterThanOrEqual(43.9);
    await assertNoOverflow(page);
    await screenshot(page, info, 'phone-large-text-models');
    await accessibility(page, info, 'phone-large-text-models');
  });
});
