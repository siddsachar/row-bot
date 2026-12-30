import type { Page } from '@playwright/test';
import { accessibility, expect, screenshot, test } from './evidence';
import { standIn, type StandIn } from './stage-stand-ins';

// Buddy's stage and pill (WP2–WP6) from the fake presence driver's
// storyboards, over stand-in apps whose controls sit where the marks land.
// The stage fills a 1440×900 display; the pill is its own 480×64 window.

const DISPLAY = '0,0,1440,900';

async function appearance(page: Page, mode: 'light' | 'dark') {
  await page.addInitScript((value) => {
    try {
      localStorage.setItem(
        'row-bot.appearance.v1',
        JSON.stringify({ version: 1, appearance: value, accent: 'blue' }),
      );
    } catch {
      /* not this origin */
    }
  }, mode);
}

async function stage(
  page: Page,
  name: string,
  upTo: number,
  over?: { app: StandIn; mode: 'light' | 'dark' },
) {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(
    `/app-v2/buddy-overlay?surface=stage&display=${DISPLAY}&storyboard=${name}&upTo=${upTo}`,
  );
  await expect(page.locator('.buddy-stage')).toBeVisible();
  if (over) await standIn(page, over.app, over.mode);
}

type Rect = { left: number; right: number; top: number; bottom: number };

/** Two boxes meet. */
const meets = (a: Rect, b: Rect) =>
  a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom;

async function boxes(page: Page, selectors: string[]): Promise<Rect[][]> {
  return page.evaluate(
    (list) =>
      list.map((selector) =>
        [...document.querySelectorAll(selector)].map((element) => {
          const box = element.getBoundingClientRect();
          return {
            left: box.left,
            right: box.right,
            top: box.top,
            bottom: box.bottom,
          };
        }),
      ),
    selectors,
  );
}

/** Where the stand-in app shows words: each text's own box. */
async function words(page: Page): Promise<Rect[]> {
  return page.evaluate(() => {
    const found: Rect[] = [];
    const walker = document.createTreeWalker(
      document.querySelector('.review-app')!,
      NodeFilter.SHOW_TEXT,
    );
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.textContent?.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(node);
      for (const box of range.getClientRects())
        if (box.width && box.height)
          found.push({
            left: box.left,
            right: box.right,
            top: box.top,
            bottom: box.bottom,
          });
    }
    return found;
  });
}

test.beforeEach(() => {
  test.skip(
    !test.info().project.name.endsWith('-desktop'),
    'The stage is a desktop window',
  );
});

for (const mode of ['light', 'dark'] as const) {
  test(`Buddy points, types, teaches and leaves cards on the stage in ${mode}`, async ({
    page,
  }, testInfo) => {
    await appearance(page, mode);
    const sheet = { app: 'sheet' as const, mode };

    // About to click: Buddy perched beside the cell says what comes next; the spark and ring are on it.
    await stage(page, 'sheet', 2, sheet);
    await expect(page.locator('.stage-spark')).toBeVisible();
    await expect(page.locator('.stage-target')).toBeVisible();
    await expect(
      page.locator('.stage-buddy .buddy-avatar-frame'),
    ).toBeVisible();
    await expect(page.locator('.stage-bubble')).toHaveText('Clicking "D14"');
    // Click-through: nothing of the stage takes the pointer, not even Buddy or the spark.
    const takes = await page.evaluate(() =>
      ['.stage-spark', '.stage-buddy', '.stage-bubble'].some((selector) => {
        const box = document.querySelector(selector)!.getBoundingClientRect();
        const hit = document.elementFromPoint(
          box.x + box.width / 2,
          box.y + box.height / 2,
        );
        return Boolean(hit?.closest('.buddy-stage'));
      }),
    );
    expect(takes).toBe(false);
    const [[buddy], [ring]] = await boxes(page, [
      '.stage-buddy',
      '.stage-target',
    ]);
    expect(meets(buddy, ring)).toBe(false);
    await screenshot(page, testInfo, `stage-pointing-${mode}`);

    // Landed: the same place, in the past tense; the spark fades into the ring, so the cell's value reads.
    await stage(page, 'sheet', 3, sheet);
    await expect(page.locator('.stage-bubble')).toHaveText('Clicked "D14"');
    await expect(page.locator('.stage-spark[data-landed]')).toHaveCSS(
      'opacity',
      '0',
    );
    await expect(page.locator('.stage-target')).toBeVisible();
    await screenshot(page, testInfo, `stage-clicked-${mode}`);

    // Typing, then a note: the words about to go in beside the cell, the note clear of both.
    await stage(page, 'sheet', 5, sheet);
    await expect(page.locator('.stage-ghost')).toContainText('=SUM(D2:D13)');
    await expect(page.locator('.stage-caption')).toHaveText(
      'Row 13 (December) was left out',
    );
    await expect(page.locator('.stage-buddy')).toBeVisible();
    const [[ghost], [note], [target], [buddyNow]] = await boxes(page, [
      '.stage-ghost',
      '.stage-caption',
      '.stage-target',
      '.stage-buddy',
    ]);
    for (const [a, b] of [
      [ghost, note],
      [ghost, target],
      [note, target],
      [buddyNow, ghost],
      [buddyNow, note],
    ])
      expect(meets(a, b)).toBe(false);
    // In empty cells: neither covers a word of the sheet ("Total", the "Bonus month" note).
    for (const word of await words(page)) {
      expect(meets(ghost, word)).toBe(false);
      expect(meets(note, word)).toBe(false);
    }
    await screenshot(page, testInfo, `stage-typing-${mode}`);

    // Waiting on the person: the amber ring on Send, Buddy beside it.
    await stage(page, 'approval', 3, { app: 'reply', mode });
    await expect(page.locator('.stage-waiting')).toBeVisible();
    await expect(page.locator('.stage-bubble')).toHaveText(
      'Waiting for your OK',
    );
    await screenshot(page, testInfo, `stage-waiting-${mode}`);

    // Cards beside the window, under a header naming it, each numbered with its message;
    // no line crosses the mail until a card is pointed at.
    await stage(page, 'cards', 5, { app: 'outlook', mode });
    await expect(page.locator('.stage-card')).toHaveCount(3);
    await expect(page.locator('.stage-cards-head')).toHaveText(
      'From Outlook · 3 notes',
    );
    await expect(page.locator('.stage-source')).toHaveCount(3);
    await expect(page.locator('.stage-card-number')).toHaveText([
      '1',
      '2',
      '3',
    ]);
    await expect(page.locator('.stage-badge')).toHaveText(['1', '2', '3']);
    await expect(page.locator('.stage-link path')).toHaveCount(0);
    await page.locator('.stage-card').nth(2).hover();
    await expect(page.locator('.stage-link path')).toHaveCount(1);
    await screenshot(page, testInfo, `stage-cards-pointed-${mode}`);
    await page.mouse.move(4, 4);
    await expect(page.locator('.stage-link path')).toHaveCount(0);
    const [[cards], [window]] = await boxes(page, [
      '.stage-cards',
      '.review-app',
    ]);
    expect(cards.left).toBeGreaterThanOrEqual(window.right);
    await screenshot(page, testInfo, `stage-cards-${mode}`);
    // Done: each card has Dismiss, and it works.
    await page.getByRole('button', { name: 'Dismiss Payroll' }).click();
    await expect(page.locator('.stage-card')).toHaveCount(2);

    // Teach mode: numbered marker strokes that point, never a click; labels clear of every mark.
    await stage(page, 'teach', 4, { app: 'settings', mode });
    await expect(page.locator('.stage-circle')).toBeVisible();
    await expect(page.locator('.stage-arrow')).toBeVisible();
    await expect(page.locator('.stage-box')).toBeVisible();
    await expect(page.locator('.stage-spark')).toHaveCount(0);
    // Buddy says the step it is on, its number a badge as on the mark; another step's words
    // show only in empty space beside it (here there is none, so its badge stands for it).
    await expect(page.locator('.stage-bubble')).toHaveText(
      '2Choose Dark under Theme',
    );
    await expect(page.locator('.stage-bubble .stage-step')).toHaveText('2');
    await expect(page.locator('.stage-badge')).toHaveText(['1', '2']);
    const [labels, marks] = await boxes(page, [
      '.stage-annotate, .stage-bubble',
      '.stage-mark-group',
    ]);
    for (const label of labels)
      for (const mark of marks) expect(meets(label, mark)).toBe(false);
    const [notes] = await boxes(page, ['.stage-annotate']);
    for (const word of await words(page))
      for (const label of notes) expect(meets(label, word)).toBe(false);
    await screenshot(page, testInfo, `stage-teach-${mode}`);

    // After the run: Show again walks the steps from the first.
    await stage(page, 'teach', 5, { app: 'settings', mode });
    await page.getByRole('button', { name: 'Show again' }).click();
    await expect(page.locator('.stage-bubble-words')).toHaveText(
      '1Open Appearance in the sidebar',
    );
    await expect(page.locator('.stage-bubble-words')).toHaveText(
      '2Choose Dark under Theme',
    );
    await expect(
      page.getByRole('button', { name: 'Show again' }),
    ).toBeVisible();
    await screenshot(page, testInfo, `stage-teach-done-${mode}`);

    // Their window changed: no mark is left, and Show again stays up with why it didn't work.
    await stage(page, 'lapsed', 7, { app: 'settings', mode });
    await expect(page.locator('.stage-bubble-words')).toHaveText(
      'The Microsoft Edge window is closed.',
    );
    await expect(
      page.locator('.stage-mark-group, .stage-annotate'),
    ).toHaveCount(0);
    await page.waitForTimeout(1500); // Longer than a finished stage takes to fade.
    await expect(page.locator('.buddy-stage')).toHaveCSS('opacity', '1');
    await expect(
      page.getByRole('button', { name: 'Show again' }),
    ).toBeVisible();
    await screenshot(page, testInfo, `stage-teach-lapsed-${mode}`);
  });

  test(`Buddy's stage holds still under reduced motion in ${mode}`, async ({
    page,
  }, testInfo) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await appearance(page, mode);
    // No glide and no trail: the spark is on its corner at once.
    await stage(page, 'sheet', 5, { app: 'sheet', mode });
    await expect(page.locator('.buddy-stage')).toHaveAttribute(
      'data-reduced',
      'true',
    );
    await expect(page.locator('.stage-trail')).toHaveCount(0);
    await expect(page.locator('.stage-ghost')).toBeVisible();
    await screenshot(page, testInfo, `stage-reduced-typing-${mode}`);
    // Teach marks drawn whole, not stroked on.
    await stage(page, 'teach', 4, { app: 'settings', mode });
    await expect(page.locator('.stage-circle')).toBeVisible();
    const animated = await page.evaluate(() =>
      [...document.querySelectorAll('.stage-mark, .stage-badge')].some(
        (element) =>
          getComputedStyle(element).animationName !== 'none' &&
          parseFloat(getComputedStyle(element).animationDuration) > 0.01,
      ),
    );
    expect(animated).toBe(false);
    await screenshot(page, testInfo, `stage-reduced-teach-${mode}`);
  });

  test(`Buddy's pill says what Row-Bot is doing, asks in place and stops it in ${mode}`, async ({
    page,
  }, testInfo) => {
    await appearance(page, mode);
    await page.setViewportSize({ width: 480, height: 64 });
    for (const [name, upTo, state] of [
      ['sheet', 1, 'acting'],
      ['approval', 3, 'waiting'],
      ['paused', 3, 'paused'],
    ] as const) {
      await page.goto(
        `/app-v2/buddy-overlay?surface=pill&display=${DISPLAY}&storyboard=${name}&upTo=${upTo}`,
      );
      const pill = page.getByRole('status');
      await expect(pill).toHaveAttribute('data-state', state);
      const stop = page.getByRole('button', { name: 'Stop' });
      await expect(stop).toBeVisible();
      // One solid red Stop in both themes, white square.
      await expect(stop).toHaveCSS('background-color', 'rgb(217, 45, 32)');
      await expect(stop).toHaveCSS('color', 'rgb(255, 255, 255)');
      // The overlay has no app button styles: none may keep the browser's own.
      for (const button of await pill.getByRole('button').all()) {
        await expect(button).toHaveCSS('border-style', 'solid');
        await expect(button).not.toHaveCSS('border-radius', '0px');
        await expect(button).toHaveCSS('font-weight', '500');
        expect((await button.boundingBox())!.height).toBe(30);
      }
      if (state === 'waiting') {
        await expect(pill).toContainText('Send from Outlook?');
        await expect(
          page.getByRole('button', { name: 'Approve' }),
        ).toBeVisible();
        await expect(page.getByRole('button', { name: 'Deny' })).toBeVisible();
      }
      // Buddy itself, drawn (living or its still), before the picture.
      await expect(page.locator('.pill-buddy > *').first()).toBeVisible();
      const fits = await page.evaluate(() => {
        const root = document.documentElement;
        return (
          root.scrollWidth <= innerWidth && root.scrollHeight <= innerHeight
        );
      });
      expect(fits).toBe(true);
      await screenshot(page, testInfo, `pill-${state}-${mode}`);
    }
    await accessibility(page, testInfo, `pill-axe-${mode}`);
  });

  test(`Buddy's pill grows to show a whole request with Approve and Deny; one too long keeps Deny in ${mode}`, async ({
    page,
  }, testInfo) => {
    await appearance(page, mode);
    const open = async (name: string, display = DISPLAY) => {
      // On a display at 150%, Windows opens the window narrower than it is a moment later.
      await page.setViewportSize({ width: 320, height: 64 });
      await page.goto(
        `/app-v2/buddy-overlay?surface=pill&display=${display}&storyboard=${name}&upTo=3`,
      );
      await expect(page.locator('.pill-buddy > *').first()).toBeVisible();
      await page.setViewportSize({ width: 480, height: 64 });
      return page.locator('.pill-copy').evaluate((copy) => {
        const { height } = copy.getBoundingClientRect();
        return Math.ceil(height);
      });
    };
    const pill = page.getByRole('status');
    const approve = page.getByRole('button', { name: 'Approve' });
    const read = pill.getByText('Read it in Row-Bot to approve');

    // On the low display Send would be under a grown pill at the top, so it sits at the bottom.
    for (const [side, display] of [
      ['top', DISPLAY],
      ['bottom', '0,0,1440,600'],
    ]) {
      const needs = await open('approval-long', display);
      await expect(pill).toHaveAttribute('data-side', side);
      expect(needs).toBeLessThanOrEqual(200);
      // Until its window has grown there is no Approve, and the pill is as it was.
      await expect(read).toBeVisible();
      await expect(approve).toHaveCount(0);
      expect((await pill.boundingBox())!.height).toBe(64);
      // Where the buttons are, from the pill's edge of the screen.
      const place = async (name: string) => {
        const box = (await page.getByRole('button', { name }).boundingBox())!;
        const { height } = page.viewportSize()!;
        return [box.x, side === 'top' ? box.y : height - box.y].map(Math.round);
      };
      const before = [await place('Deny'), await place('Stop')];
      // The host's part: the window it asks for.
      await page.setViewportSize({ width: 480, height: needs });
      await expect(approve).toBeVisible();
      await expect(page.getByRole('button', { name: 'Deny' })).toBeVisible();
      await expect(read).toHaveCount(0);
      await expect(pill).toContainText("can't be unsent.");
      const whole = await pill.evaluate((box) => ({
        height: box.getBoundingClientRect().height,
        cut: [...box.querySelectorAll('.pill-says, button')].filter((part) => {
          const { bottom, right } = part.getBoundingClientRect();
          return (
            bottom > innerHeight ||
            right > innerWidth ||
            part.scrollHeight > part.clientHeight + 1
          );
        }).length,
      }));
      expect(whole).toEqual({ height: needs, cut: 0 });
      // Deny and Stop stay under the pointer as it grows.
      const after = [await place('Deny'), await place('Stop')];
      for (const [index, at] of after.entries())
        for (const axis of [0, 1])
          expect(Math.abs(at[axis] - before[index][axis])).toBeLessThanOrEqual(
            1,
          );
      // Narrower, the request needs more than its window has: no Approve until it fits again.
      await page.setViewportSize({ width: 320, height: needs });
      await expect(approve).toHaveCount(0);
      await expect(read).toBeVisible();
      await page.setViewportSize({ width: 480, height: needs });
      await expect(approve).toBeVisible();
      await screenshot(page, testInfo, `pill-grown-${side}-${mode}`);
      await accessibility(page, testInfo, `pill-grown-axe-${side}-${mode}`);
    }

    expect(await open('approval-too-long')).toBeGreaterThan(300);
    await page.setViewportSize({ width: 480, height: 300 });
    await expect(read).toBeVisible();
    await expect(approve).toHaveCount(0);
    await expect(page.getByRole('button', { name: 'Deny' })).toBeVisible();
    await page.setViewportSize({ width: 480, height: 64 });
    await screenshot(page, testInfo, `pill-too-long-${mode}`);
  });
}
