import fs from 'node:fs';
import type { Page, TestInfo } from '@playwright/test';
import { expect, test } from './evidence';
import { openFixture } from './fixture';
import { dismissNotices } from './unified-helpers';

/*
 * Pixel baselines for surfaces whose content is fully synthetic: the
 * component gallery and the in-browser fixture conversation (fixture data),
 * and the Setup Center on the fixture server (its sidebar masked).
 * Fonts are bundled, the clock is frozen and animations are finished, so the
 * pixels repeat between runs on one platform and engine. Baselines exist for
 * Chromium on the platform that recorded them; elsewhere these tests skip
 * (font rasterisation differs by OS and engine) unless the run records new
 * ones with --update-snapshots.
 */
const FROZEN = new Date('2026-09-26T09:30:00Z');
const OPTIONS = {
  animations: 'disabled',
  caret: 'hide',
  // A pass is not proof the baseline is current. Playwright's per-pixel
  // threshold (0.2) and this ratio let a faint change through: #1848's voice
  // buttons losing their boxes on the dark composer moved no pixel by more
  // than ~0.09, and still passed at 0.1. After a style change, re-record and
  // look at the shot.
  maxDiffPixelRatio: 0.002,
  // Full-page captures of the long gallery can take over 10s under load.
  timeout: 30_000,
} as const;

test.beforeEach(async ({ page }, info) => {
  test.skip(
    !['chromium-desktop', 'chromium-phone'].includes(info.project.name),
    'Pixel baselines are recorded for Chromium desktop and phone only.',
  );
  await page.clock.setFixedTime(FROZEN);
});

/**
 * The workspace's sidebar as it is once loaded: no section still loading (the
 * Projects row's placeholder), the agents counted, and Buddy ready. A busy
 * machine can otherwise shoot it mid-load. A phone keeps the sidebar closed.
 */
async function sidebarSettled(page: Page) {
  const nav = page.getByRole('navigation', {
    name: 'Workspace navigation',
    exact: true,
  });
  if (!(await nav.isVisible())) return;
  await expect(nav.locator('[aria-busy="true"]')).toHaveCount(0);
  await expect(
    nav.getByRole('button', { name: /^All agents \(\d+\)/ }),
  ).toBeVisible();
  const buddy = page.getByLabel('Buddy companion', { exact: true });
  await expect(buddy).not.toHaveAttribute('aria-busy', 'true');
  await expect(buddy).toContainText('Ready');
}

function baseline(info: TestInfo, name: string) {
  const recording = ['all', 'changed'].includes(info.config.updateSnapshots);
  test.skip(
    !recording && !fs.existsSync(info.snapshotPath(name)),
    `No ${name} baseline for ${process.platform}; record one with --update-snapshots.`,
  );
  return name;
}

for (const appearance of ['light', 'dark'] as const) {
  test(`component gallery pixels hold in ${appearance}`, async ({
    page,
  }, info) => {
    const name = baseline(info, `gallery-${appearance}.png`);
    await page.emulateMedia({
      colorScheme: appearance,
      reducedMotion: 'reduce',
    });
    await page.goto('/app-v2/primitives?fixture=normal');
    await expect(
      page.getByRole('heading', { name: 'Component gallery' }),
    ).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    await expect(page).toHaveScreenshot(name, OPTIONS);
  });
}

test('fixture conversation header and composer pixels hold', async ({
  page,
}, info) => {
  const name = baseline(info, 'conversation-dark.png');
  await page.emulateMedia({ colorScheme: 'dark', reducedMotion: 'reduce' });
  await openFixture(page);
  await expect(page.getByRole('textbox', { name: 'Message' })).toBeVisible();
  await sidebarSettled(page);
  await page.evaluate(() => document.fonts.ready);
  await page.mouse.move(0, 0);
  await expect(page).toHaveScreenshot(name, OPTIONS);
});

test('Setup Center pixels hold on the fixture server', async ({
  page,
}, info) => {
  const name = baseline(info, 'setup-light.png');
  await page.emulateMedia({ colorScheme: 'light', reducedMotion: 'reduce' });
  await page.goto('/app-v2/setup');
  await expect(
    page.getByRole('heading', { name: 'Setup Center', exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel('Loading setup progress')).toHaveCount(0);
  await page.evaluate(() => document.fonts.ready);
  // The fixture server is shared by the run: another spec's workflow run can
  // leave a background notice (a reminder) for new windows; close it.
  await dismissNotices(page);
  await expect(
    page.getByRole('button', { name: 'Dismiss notification', exact: true }),
  ).toHaveCount(0);
  // Other specs also add conversations to the sidebar, so it is masked.
  await expect(page).toHaveScreenshot(name, {
    ...OPTIONS,
    mask: [
      page.getByRole('navigation', {
        name: 'Workspace navigation',
        exact: true,
      }),
    ],
  });
});
