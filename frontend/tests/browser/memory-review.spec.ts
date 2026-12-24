import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';

// Knowledge › Review's clean-up suggestions, end to end on the fixture app: synthetic
// memories shaped like a long-used profile's are reviewed, the suggestions
// are approved in a list, memory is backed up, and the review is undone. The
// default chat model is the Python tests' fake; no provider is called.

async function fixture(page: Page, path: string) {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser runner');
  const response = await page.request.post(path, {
    headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
  });
  expect(response.ok(), await response.text()).toBe(true);
}

const phone = (info: TestInfo) =>
  (info.project.use.viewport?.width ?? 1440) < 700;

async function shoot(
  page: Page,
  info: TestInfo,
  name: string,
  appearance: 'light' | 'dark',
) {
  await assertNoOverflow(page);
  await screenshot(page, info, `${name}-desktop-${appearance}`);
}

for (const appearance of ['light', 'dark'] as const) {
  test(`memory is reviewed, approved in a list, backed up and undone (${appearance})`, async ({
    page,
  }, info) => {
    await fixture(page, '/__mr_fixture/seed');
    await page.emulateMedia({ colorScheme: appearance });
    await page.goto('/app-v2/settings/knowledge');
    const entry = page.getByRole('button', {
      name: 'Review memory',
      exact: true,
    });
    if (phone(info)) {
      // A phone cleans up in Knowledge › Review (5.6 E1), not from here.
      await expect(
        page.getByRole('link', { name: /^Your memories \(/ }),
      ).toBeVisible();
      await expect(entry).toHaveCount(0);
      return;
    }
    // Settings › Memory offers it, above the Dream Cycle's overnight tidy-up.
    await entry.scrollIntoViewIfNeeded();
    await expect(entry).toBeVisible();
    await shoot(page, info, 'p-dream-cycle-entry', appearance);
    // Knowledge › Review holds the same clean-up inline (5.6 plan 3.3).
    await page.goto('/app-v2/?tab=knowledge');
    await page
      .getByRole('radiogroup', { name: 'Knowledge view' })
      .getByRole('radio', { name: 'Review' })
      .click();
    const review = page.getByRole('region', { name: 'Clean-up suggestions' });
    await expect(review).toBeVisible();

    // (a) What a review does, with which model; nothing has run yet.
    await expect(
      review.getByRole('heading', { name: 'Tidy up your memory' }),
    ).toBeVisible();
    await expect(
      review.getByText('Nothing changes until you approve it in a list.'),
    ).toBeVisible();
    await expect(
      review.getByText(/Uses qwen3:8b on this computer/),
    ).toBeVisible();
    await shoot(page, info, 'a-intro', appearance);

    // (c) The suggestions, grouped, each with its reason.
    await review.getByRole('button', { name: 'Start review' }).click();
    const removals = review.getByRole('list', { name: 'Remove suggestions' });
    await expect(removals).toBeVisible();
    await expect(
      removals.getByText('Test data from development'),
    ).toBeVisible();
    await expect(
      removals.getByText('Replaced by a newer memory: “Recording theme now”'),
    ).toBeVisible();
    const rewrites = review.getByRole('list', { name: 'Rewrite suggestions' });
    await expect(
      rewrites.getByText(/Says “next week” without a date/),
    ).toBeVisible();
    await expect(
      review.getByRole('list', { name: 'Merge suggestions' }),
    ).toContainText('Same as “Coffee order”');
    await expect(
      review.getByRole('list', { name: 'Split your own record suggestions' }),
    ).toContainText('Contact details stay on it');
    await removals
      .getByRole('checkbox', { name: 'Weather in Leeds' })
      .uncheck();
    // The queue above doesn't say all is settled while these wait.
    await expect(
      page.getByText('No other memories need review.'),
    ).toBeVisible();
    await expect(page.getByText('Nothing needs review')).toHaveCount(0);
    await shoot(page, info, 'c-suggestions', appearance);
    await accessibility(page, info, `memory-review-list-${appearance}`);

    // Looking at the memories and coming back keeps the review and its ticks.
    const views = page.getByRole('radiogroup', { name: 'Knowledge view' });
    await views.getByRole('radio', { name: 'Memories' }).click();
    await expect(review).toHaveCount(0);
    await views.getByRole('radio', { name: 'Review' }).click();
    await expect(
      removals.getByRole('checkbox', { name: 'Weather in Leeds' }),
    ).not.toBeChecked();

    // So does a window that narrows to a phone's width and widens again.
    const wide = page.viewportSize()!;
    await page.setViewportSize({ width: 375, height: 812 });
    await expect(page.locator('.phone-memory')).toBeVisible();
    await expect(
      page.getByText('No other memories need review.'),
    ).toBeVisible();
    await expect(
      removals.getByRole('checkbox', { name: 'Weather in Leeds' }),
    ).not.toBeChecked();
    await assertNoOverflow(page);
    await screenshot(page, info, `c-suggestions-narrow-${appearance}`);
    await page.setViewportSize(wide);
    await expect(page.locator('.phone-memory')).toHaveCount(0);
    await expect(
      removals.getByRole('checkbox', { name: 'Weather in Leeds' }),
    ).not.toBeChecked();

    // Long records and lessons are kept and marked; none is chosen.
    await review
      .getByRole('combobox', { name: 'Show' })
      .selectOption({ label: 'Long records and lessons' });
    const kept = review.getByRole('list', { name: 'Keep suggestions' });
    await expect(
      kept.getByText(/Kept — long record, check it yourself/),
    ).toBeVisible();
    await expect(kept.getByText('Lesson', { exact: true })).toBeVisible();
    await expect(kept.getByRole('checkbox')).toHaveCount(0);
    await shoot(page, info, 'c-kept', appearance);
    await review
      .getByRole('combobox', { name: 'Show' })
      .selectOption({ label: 'Everything' });

    // (d) Confirm, then (e) done with Undo.
    await review.getByRole('button', { name: /^Review \d+ changes$/ }).click();
    await expect(
      review.getByText(/^\d+ changes; memory is backed up first$/),
    ).toBeVisible();
    await review.getByRole('button', { name: /^Make \d+ changes$/ }).click();
    await expect(
      review.getByRole('heading', { name: 'Memory tidied up' }),
    ).toBeVisible();
    await expect(
      review.getByText(/You can undo this review until/),
    ).toBeVisible();
    await shoot(page, info, 'e-done', appearance);
    await review.getByRole('button', { name: 'Undo review' }).click();
    await expect(
      review.getByRole('heading', { name: 'Review undone' }),
    ).toBeVisible();
    // Done starts afresh, ready for the next review.
    await review.getByRole('button', { name: 'Done' }).click();
    await expect(
      review.getByRole('button', { name: 'Start review' }),
    ).toBeVisible();
  });
}
