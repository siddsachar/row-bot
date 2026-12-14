import type { Page } from '@playwright/test';
import { accessibility, expect, screenshot, test } from './evidence';

// Buddy's stage and pill (WP2–WP5) from the fake presence driver's
// storyboards, over a drawn stand-in for the app Row-Bot works in. The
// stage fills a 1440×900 display; the pill is its own 480×64 window.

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

/** A desktop and an app window under the transparent stage (screens only). */
async function backdrop(page: Page, mode: 'light' | 'dark') {
  await page.addStyleTag({
    content: `
      html[data-surface] { background: ${mode === 'dark' ? '#1d2430' : '#c9d6e8'} !important; }
      .review-app { position: fixed; left: 115px; top: 108px; width: 893px; height: 666px;
        border-radius: 10px; background: ${mode === 'dark' ? '#262b33' : '#fff'};
        box-shadow: 0 12px 40px rgb(0 0 0 / .3); overflow: hidden; z-index: -1;
        background-image: linear-gradient(${mode === 'dark' ? '#3a404a' : '#e3e6ea'} 1px, transparent 1px),
          linear-gradient(90deg, ${mode === 'dark' ? '#3a404a' : '#e3e6ea'} 1px, transparent 1px);
        background-size: 115px 32px; }
      .review-app::before { content: ''; display: block; height: 36px;
        background: ${mode === 'dark' ? '#323843' : '#f3f4f6'}; }`,
  });
  await page.evaluate(() => {
    const app = document.createElement('div');
    app.className = 'review-app';
    document.body.prepend(app);
  });
}

async function stage(page: Page, name: string, upTo: number) {
  await page.goto(
    `/app-v2/buddy-overlay?surface=stage&display=${DISPLAY}&storyboard=${name}&upTo=${upTo}`,
  );
  await expect(page.locator('.buddy-stage')).toBeVisible();
}

test.beforeEach(({}, testInfo) => {
  test.skip(
    !testInfo.project.name.endsWith('-desktop'),
    'The stage is a desktop window',
  );
});

for (const mode of ['light', 'dark'] as const) {
  test(`Buddy's stage points, shows typing, cards and teach marks in ${mode}`, async ({
    page,
  }, testInfo) => {
    await appearance(page, mode);

    // Pointing: the spark on the cell, its ring and why.
    await stage(page, 'sheet', 2);
    await backdrop(page, mode);
    await expect(page.locator('.stage-spark')).toBeVisible();
    await expect(page.locator('.stage-target')).toBeVisible();
    await expect(page.locator('.stage-chip')).toHaveText('Clicked "D14"');
    // Click-through: nothing of the stage takes the pointer, not even the spark.
    const takes = await page.evaluate(() => {
      const spark = document
        .querySelector('.stage-spark')!
        .getBoundingClientRect();
      const hit = document.elementFromPoint(
        spark.x + spark.width / 2,
        spark.y + spark.height / 2,
      );
      return Boolean(hit?.closest('.buddy-stage'));
    });
    expect(takes).toBe(false);
    await screenshot(page, testInfo, `stage-pointing-${mode}`);

    // Typing: the words about to go in, beside the field.
    await stage(page, 'sheet', 4);
    await backdrop(page, mode);
    await expect(page.locator('.stage-ghost')).toContainText('=SUM(D2:D13)');
    await expect(page.locator('.stage-caption')).toHaveText(
      'Row 13 was left out',
    );
    await screenshot(page, testInfo, `stage-typing-${mode}`);

    // Waiting on the person: the amber ring on Send.
    await stage(page, 'approval', 3);
    await backdrop(page, mode);
    await expect(page.locator('.stage-waiting')).toBeVisible();
    await screenshot(page, testInfo, `stage-waiting-${mode}`);

    // Cards beside the window, newest last, never over it.
    await stage(page, 'cards', 4);
    await backdrop(page, mode);
    await expect(page.locator('.stage-card')).toHaveCount(3);
    const [cards, window] = await page.evaluate(() =>
      [
        document.querySelector('.stage-cards')!.getBoundingClientRect(),
        document.querySelector('.review-app')!.getBoundingClientRect(),
      ].map((box) => [box.left, box.right]),
    );
    expect(cards[0]).toBeGreaterThanOrEqual(window[1]);
    await screenshot(page, testInfo, `stage-cards-${mode}`);

    // Teach mode: marks that point, never a click.
    await stage(page, 'teach', 4);
    await backdrop(page, mode);
    await expect(page.locator('.stage-circle')).toBeVisible();
    await expect(page.locator('.stage-arrow')).toBeVisible();
    await expect(page.locator('.stage-spark')).toHaveCount(0);
    await screenshot(page, testInfo, `stage-teach-${mode}`);
  });

  test(`Buddy's pill says what Row-Bot is doing and stops it in ${mode}`, async ({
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
      await expect(page.getByRole('button', { name: 'Stop' })).toBeVisible();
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

test("Buddy's stage costs next to nothing once its spark has landed", async ({
  page,
  browserName,
}) => {
  test.skip(browserName !== 'chromium', "Chromium's own task timings");
  // The stage sits over the whole desktop for the length of a run: at rest it must not keep drawing.
  await stage(page, 'sheet', 2);
  await expect(page.locator('.stage-target')).toBeVisible();
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  const busy = async () => {
    const { metrics } = await cdp.send('Performance.getMetrics');
    return metrics.find((metric) => metric.name === 'TaskDuration')!.value;
  };
  await page.waitForTimeout(1000); // the glide and the ring's entrance end
  const before = await busy();
  await page.waitForTimeout(2000);
  const spent = (await busy()) - before;
  // Under 3% of one core over two seconds.
  expect(spent).toBeLessThan(0.06);
});
