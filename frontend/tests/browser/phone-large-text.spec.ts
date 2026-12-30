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
import {
  composer,
  newConversation,
  openAddResource,
  openConversation,
} from './unified-helpers';

// A phone whose person chose another text size. Smaller: everything stays 44px
// for a finger. Twice the size: names take a second line,
// what stood beside a name goes under it, and nothing covers a line of text.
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

/** Words of a Settings page with a control or other words on them, or past the screen's edge. */
const wordsCovered = (page: Page) =>
  page.locator('.settings-page-content').evaluate((content) => {
    const found = new Set<string>();
    const words: { holder: Element; text: string; at: DOMRect }[] = [];
    const texts = document.createTreeWalker(content, 4);
    while (texts.nextNode()) {
      const text = texts.currentNode as Text;
      const holder = text.parentElement!;
      if (
        !text.data.trim() ||
        !holder.checkVisibility({ visibilityProperty: true }) ||
        holder.closest('option, .visually-hidden, .alog-show')
      )
        continue;
      const range = document.createRange();
      range.selectNodeContents(text);
      for (const { x, y, width, height } of range.getClientRects()) {
        if (width < 3 || height < 3) continue;
        // The letters, less the room above and below them.
        const at = new DOMRect(x, y + height / 5, width, (height * 3) / 5);
        words.push({ holder, text: text.data.trim().slice(0, 60), at });
      }
    }
    const meet = (a: DOMRect, b: DOMRect) =>
      Math.min(a.right, b.right) - Math.max(a.left, b.left) > 2 &&
      Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2;
    const controls = [
      ...content.querySelectorAll('button, a.button, select, input'),
    ].filter(
      (node) =>
        node.checkVisibility({
          opacityProperty: true,
          visibilityProperty: true,
        }) && node.getBoundingClientRect().width > 3,
    );
    for (const { holder, text, at } of words) {
      if (at.right > innerWidth + 1 || at.left < -1)
        found.add(`${text}: past the edge`);
      for (const control of controls)
        if (
          !control.contains(holder) &&
          meet(at, control.getBoundingClientRect())
        )
          found.add(`${text}: under a control`);
      for (const other of words)
        if (
          !other.holder.contains(holder) &&
          !holder.contains(other.holder) &&
          meet(at, other.at)
        )
          found.add(`${text}: with "${other.text}" on it`);
    }
    return [...found];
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

  test('nor in a new chat, a reply’s table and Copy diagnostics', async ({
    page,
  }, info) => {
    await newConversation(page);
    await largeText(page);
    await expect.poll(() => linesOnLines(page)).toEqual([]);
    try {
      await composer(page).fill('f3 components fixture');
      await page.getByRole('button', { name: 'Send', exact: true }).tap();
      await expect(page.locator('.answer-title').first()).toBeVisible();
      await expect(
        page.getByRole('button', { name: 'Stop', exact: true }),
      ).toHaveCount(0);
      await expect.poll(() => linesOnLines(page)).toEqual([]);
      await screenshot(page, info, 'phone-large-text-reply');
    } finally {
      const reset = await page.request.post('/__f3_fixture/reset', {
        headers: fixtureHeaders(),
      });
      expect(reset.ok()).toBe(true);
    }
    await page.goto('/app-v2/settings/system');
    await page.getByRole('button', { name: 'Copy diagnostics' }).click();
    await expect(
      page.getByRole('dialog', { name: 'Copy diagnostics' }),
    ).toContainText('Row-Bot diagnostics');
    await largeText(page);
    await expect.poll(() => linesOnLines(page)).toEqual([]);
    await screenshot(page, info, 'phone-large-text-diagnostics');
  });

  test('typing / over a notice shows the commands; the notice comes back after', async ({
    page,
  }, info) => {
    await newConversation(page);
    await largeText(page);
    await composer(page).fill('/profile default');
    await page.getByRole('button', { name: 'Send', exact: true }).tap();
    const notice = page.getByText('Agent profile: Default', { exact: true });
    await expect(notice).toBeVisible();
    await composer(page).fill('/');
    const commands = page.getByRole('listbox', { name: 'Slash commands' });
    await expect(commands).toBeVisible();
    await expect(notice).toBeHidden();
    await screenshot(page, info, 'phone-large-text-commands');
    await composer(page).fill('');
    await expect(commands).toHaveCount(0);
    await expect(notice).toBeVisible();
  });

  test('Add resource: its button comes after the name, never on it', async ({
    page,
  }, info) => {
    await newConversation(page);
    await page.setViewportSize({ ...page.viewportSize()!, height: 667 });
    await largeText(page);
    await openAddResource(page);
    const sheet = page.getByRole('dialog', {
      name: 'Add resource',
      exact: true,
    });
    const name = sheet.getByRole('textbox', { name: 'Name (optional)' });
    await expect(name).toBeVisible();
    // Also while the form is at its top and both are further down.
    expect(
      (await box(sheet.getByRole('button', { name: 'Create Deck' }))).y,
    ).toBeGreaterThanOrEqual(await bottom(name));
    await name.fill('Allotment plan');
    await screenshot(page, info, 'phone-large-text-add-resource');
  });

  test('exporting a design: each format’s name stays on its own button', async ({
    page,
  }, info) => {
    const seeded = await page.request.post('/__a2_fixture/seed', {
      headers: fixtureHeaders(),
    });
    expect(seeded.ok()).toBe(true);
    await openConversation(page, 'a2-design-chat');
    await page.getByRole('button', { name: /^Working on / }).tap();
    await page.getByRole('button', { name: 'Share or export' }).tap();
    await page.getByRole('menuitem', { name: 'Export…' }).tap();
    const formats = page
      .getByRole('group', { name: 'Export format' })
      .getByRole('button');
    await expect(formats.first()).toBeVisible();
    await largeText(page);
    await screenshot(page, info, 'phone-large-text-export');
    expect(
      await formats.evaluateAll((buttons) =>
        buttons
          .filter((button) => button.scrollWidth > button.clientWidth)
          .map((button) => button.textContent),
      ),
    ).toEqual([]);
  });

  test('in Settings, a control never lies on words: it goes under them', async ({
    page,
  }, info) => {
    for (const [pane, row] of [
      ['proactive', 'End-of-day wrap'],
      ['storage', 'Chats and files'],
      ['tools', 'No custom tools yet'],
      ['voice', 'Try it'],
      ['learning', 'Using changes'],
    ] as const) {
      await page.goto(`/app-v2/settings/${pane}`);
      const name = page
        .locator('.settings-row-label')
        .getByText(row, { exact: true });
      await expect(name).toBeAttached();
      await page
        .locator('.settings-page-content details')
        .evaluateAll((all: HTMLDetailsElement[]) => {
          for (const details of all) details.open = true;
        });
      await largeText(page);
      await expect
        .poll(() => wordsCovered(page), { message: pane })
        .toEqual([]);
      await assertNoOverflow(page);
      await name.scrollIntoViewIfNeeded();
      await screenshot(page, info, `phone-large-text-row-${pane}`);
      if (pane !== 'proactive') continue;
      // A switch is small: it stays beside its words.
      const small = page
        .locator('.settings-row')
        .filter({ hasText: 'Make it a workflow' });
      const beside = await box(small.getByRole('switch'));
      const words = await box(small.locator('.settings-row-text'));
      expect(beside.x).toBeGreaterThanOrEqual(words.x + words.width);
      expect(beside.y).toBeLessThan(words.y + words.height);
    }
  });

  test('a dialog’s title and description grow too, and long ones scroll', async ({
    page,
  }, info) => {
    const size = (target: Locator) =>
      target.evaluate((node) => {
        const { fontSize, lineHeight } = getComputedStyle(node);
        return [parseFloat(fontSize), parseFloat(lineHeight)];
      });
    await page.goto('/app-v2/settings/data');
    await page.getByRole('button', { name: 'Open Sandboxes' }).click();
    const dialog = page.getByRole('dialog', { name: 'Sandboxes', exact: true });
    const title = dialog.getByRole('heading', { name: 'Sandboxes' });
    const words = dialog.getByText(/^A second Row-Bot that starts empty/);
    const [titled, worded] = [await size(title), await size(words)];
    // Also where the phone is short.
    await page.setViewportSize({ ...page.viewportSize()!, height: 667 });
    await largeText(page);
    await expect
      .poll(async () => [await size(title), await size(words)])
      .toEqual([titled.map((px) => px * 2), worded.map((px) => px * 2)]);
    await screenshot(page, info, 'phone-large-text-dialog');
    // A row's field stands under its name.
    expect(
      (await box(dialog.getByRole('textbox', { name: 'Name' }))).y,
    ).toBeGreaterThanOrEqual(
      await bottom(dialog.getByText('Name', { exact: true })),
    );
    // What the dialog is for keeps most of the screen.
    const heading = dialog.locator('.dialog-header > div');
    expect((await box(heading)).height).toBeLessThanOrEqual(667 * 0.4 + 1);
    // To its last word, by keyboard.
    await heading.focus();
    await expect(heading).toBeFocused();
    await page.keyboard.press('End');
    await expect
      .poll(() =>
        heading.evaluate(
          ({ scrollTop, clientHeight, scrollHeight }) =>
            scrollHeight - clientHeight - scrollTop,
        ),
      )
      .toBeLessThan(2);
    await assertNoOverflow(page);
    await accessibility(page, info, 'phone-large-text-dialog');
  });

  test('a new Buddy look: its description and every body stay on the screen', async ({
    page,
  }, info) => {
    await page.goto('/app-v2/settings/buddy');
    await page.getByRole('button', { name: /New look/ }).click();
    const sheet = page.getByRole('dialog', { name: 'New look', exact: true });
    const bodies = sheet
      .getByRole('radiogroup', { name: 'Body' })
      .getByRole('radio');
    await expect(bodies).toHaveCount(4);
    await largeText(page);
    await screenshot(page, info, 'phone-large-text-new-look');
    const { width } = page.viewportSize()!;
    for (const part of [
      sheet.getByRole('textbox', { name: 'Describe your Buddy' }),
      ...(await bodies.all()),
    ]) {
      const { x, width: wide } = await box(part);
      expect(x).toBeGreaterThanOrEqual(0);
      expect(x + wide).toBeLessThanOrEqual(width);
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
