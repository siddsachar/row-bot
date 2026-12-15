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

    // Landed: the same place, in the past tense.
    await stage(page, 'sheet', 3, sheet);
    await expect(page.locator('.stage-bubble')).toHaveText('Clicked "D14"');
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
    await screenshot(page, testInfo, `stage-typing-${mode}`);

    // Waiting on the person: the amber ring on Send, Buddy beside it.
    await stage(page, 'approval', 3, { app: 'reply', mode });
    await expect(page.locator('.stage-waiting')).toBeVisible();
    await expect(page.locator('.stage-bubble')).toHaveText(
      'Waiting for your OK',
    );
    await screenshot(page, testInfo, `stage-waiting-${mode}`);

    // Cards beside the window, under a header naming it, each linked to its message.
    await stage(page, 'cards', 5, { app: 'outlook', mode });
    await expect(page.locator('.stage-card')).toHaveCount(3);
    await expect(page.locator('.stage-cards-head')).toHaveText(
      'From Outlook · 3 notes',
    );
    await expect(page.locator('.stage-link')).toHaveCount(3);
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
    // Buddy says the step it is on beside that mark; the others keep their numbered labels.
    await expect(page.locator('.stage-annotate')).toHaveText([
      '1Open Appearance in the sidebar',
    ]);
    await expect(page.locator('.stage-bubble')).toHaveText(
      '2. Choose Dark under Theme',
    );
    const [labels, marks] = await boxes(page, [
      '.stage-annotate, .stage-bubble',
      '.stage-mark-group',
    ]);
    for (const label of labels)
      for (const mark of marks) expect(meets(label, mark)).toBe(false);
    await screenshot(page, testInfo, `stage-teach-${mode}`);

    // After the run: Show again walks the steps from the first.
    await stage(page, 'teach', 5, { app: 'settings', mode });
    await page.getByRole('button', { name: 'Show again' }).click();
    await expect(page.locator('.stage-bubble-words')).toHaveText(
      '1. Open Appearance in the sidebar',
    );
    await expect(page.locator('.stage-bubble-words')).toHaveText(
      '2. Choose Dark under Theme',
    );
    await expect(
      page.getByRole('button', { name: 'Show again' }),
    ).toBeVisible();
    await screenshot(page, testInfo, `stage-teach-done-${mode}`);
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
      const [background, colour] = await stop.evaluate((element) => {
        const style = getComputedStyle(element);
        return [style.backgroundColor, style.color];
      });
      expect(background).toBe('rgb(217, 45, 32)');
      expect(colour).toBe('rgb(255, 255, 255)');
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
}

test("Buddy's stage costs little once its spark has landed", async ({
  page,
  browserName,
}) => {
  test.skip(browserName !== 'chromium', "Chromium's own task timings");
  // The stage sits over the whole desktop for the length of a run: at rest it must not keep drawing much.
  await stage(page, 'sheet', 3);
  await expect(page.locator('.stage-target')).toBeVisible();
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  const busy = async () => {
    const { metrics } = await cdp.send('Performance.getMetrics');
    return metrics.find((metric) => metric.name === 'TaskDuration')!.value;
  };
  await page.waitForTimeout(1500); // the glide, the ring's entrance and Buddy's reach end
  const before = await busy();
  await page.waitForTimeout(2000);
  const spent = (await busy()) - before;
  console.log(`stage at rest: ${((spent / 2) * 100).toFixed(1)}% of a core`);
  // Buddy breathes and blinks at rest: under 8% of one core over two seconds.
  expect(spent).toBeLessThan(0.16);
});
