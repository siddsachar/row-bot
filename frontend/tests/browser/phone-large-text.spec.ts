import type { Locator, Page } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { onPhone, PHONES, smallControls } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import { composer, newConversation } from './unified-helpers';

// A phone whose person chose another text size. Smaller: everything stays 44px
// for a finger. Twice the size: names take a second line,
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

/** Words whose lines stand closer than their letters are tall: one lies on the next. */
const linesOnLines = (page: Page) =>
  page.evaluate(() => {
    const found: string[] = [];
    const texts = document.createTreeWalker(document.body, 4);
    while (texts.nextNode()) {
      const text = texts.currentNode as Text;
      const holder = text.parentElement!;
      if (!text.data.trim() || !holder.checkVisibility()) continue;
      const range = document.createRange();
      range.selectNodeContents(text);
      const tops = [...range.getClientRects()]
        .filter(({ width, height }) => width > 1 && height > 1)
        .map(({ top }) => top)
        .sort((a, b) => a - b);
      const letters = parseFloat(getComputedStyle(holder).fontSize) * 0.95;
      if (
        tops.some(
          (top, at) =>
            at > 0 && top - tops[at - 1] > 1 && top - tops[at - 1] < letters,
        )
      )
        found.push(text.data.trim().slice(0, 60));
    }
    return found;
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

/** How far under the name a row's time begins, both read at one moment. */
const timeUnder = (row: Locator, name: string, time: string) =>
  row.evaluate(
    (node, [name, time]) =>
      node.querySelector(time)!.getBoundingClientRect().top -
      node.querySelector(name)!.getBoundingClientRect().bottom,
    [name, time],
  );

async function seed(page: Page): Promise<void> {
  const seeded = await page.request.post('/__b1_fixture/seed', {
    headers: fixtureHeaders(),
  });
  expect(seeded.ok()).toBe(true);
}

test.describe('at 360, smaller text', () => {
  onPhone({
    ...PHONES[0],
    use: { ...PHONES[0].use, viewport: { width: 360, height: 800 } },
  });

  test('Home, Chats, a chat, Settings, Apps, Knowledge and the sheets keep 44px for a finger', async ({
    page,
  }, info) => {
    await seed(page);
    const comfortable = async (name: string) => {
      await page.addStyleTag({
        content: ':root { font-size: calc(87.5% * 0.85) !important }',
      });
      await expect
        .poll(() => smallControls(page), { message: name })
        .toEqual([]);
      await assertNoOverflow(page);
    };
    for (const [name, path] of [
      ['Home', ''],
      ['Chats', 'library'],
      ['Settings', 'settings'],
      ['Models', 'settings/models'],
      ['Apps', 'settings/apps'],
      ['Knowledge', '?tab=knowledge'],
    ]) {
      await page.goto(`/app-v2/${path}`);
      await expect(page.locator('.connection-status.connected')).toHaveText(
        'Connected',
      );
      await comfortable(name);
      await screenshot(page, info, `phone-small-text-${name.toLowerCase()}`);
    }
    await newConversation(page);
    await comfortable('a new chat');
    await page.getByRole('button', { name: /^Model:/ }).tap();
    await expect(page.locator('.model-picker-input')).toBeVisible();
    await comfortable('the models');
    await page.keyboard.press('Escape');
    await expect(page.locator('.model-picker-input')).toHaveCount(0);
    for (const sheet of ['Add files and more', 'Conversation menu']) {
      await page.getByRole('button', { name: sheet, exact: true }).tap();
      await expect(page.getByRole('menuitem').first()).toBeVisible();
      await comfortable(sheet);
      await screenshot(
        page,
        info,
        `phone-small-text-${sheet.split(' ')[0].toLowerCase()}`,
      );
      await page.keyboard.press('Escape');
      await expect(page.getByRole('menuitem')).toHaveCount(0);
    }
  });
});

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

  test('no line of text lies on another, in a chat and in Settings', async ({
    page,
  }, info) => {
    await newConversation(page);
    await composer(page).fill('n4 question fixture');
    await page.getByRole('button', { name: 'Send', exact: true }).tap();
    const skip = page.getByRole('button', { name: 'Skip', exact: true });
    await expect(skip).toBeVisible();
    await largeText(page);
    await expect.poll(() => linesOnLines(page)).toEqual([]);
    await screenshot(page, info, 'phone-large-text-question');
    await skip.tap();
    await expect(
      page.getByRole('group', { name: 'You skipped the question' }),
    ).toBeVisible();
    await expect.poll(() => linesOnLines(page)).toEqual([]);
    await screenshot(page, info, 'phone-large-text-answered');
    for (const pane of ['data', 'proactive', 'system']) {
      await page.goto(`/app-v2/settings/${pane}`);
      await expect(
        page.locator('.settings-page-content h3').first(),
      ).toBeVisible();
      await largeText(page);
      await expect
        .poll(() => linesOnLines(page), { message: pane })
        .toEqual([]);
      await screenshot(page, info, `phone-large-text-${pane}`);
    }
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
      await timeUnder(home, '.overview-row-title', '.overview-row-time'),
    ).toBeGreaterThanOrEqual(-1);
    await assertNoOverflow(page);
    await screenshot(page, info, 'phone-large-text-home');

    await newConversation(page);
    await largeText(page);
    const recent = page.locator('.chat-empty-recent a').first();
    const name = recent.locator('.chat-empty-recent-title');
    await expect(recent).toBeVisible();
    expect(
      await timeUnder(recent, '.chat-empty-recent-title', 'time'),
    ).toBeGreaterThanOrEqual(-1);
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
