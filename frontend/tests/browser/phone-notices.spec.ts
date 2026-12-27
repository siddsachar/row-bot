import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES, tapPath } from './phone-helpers';
import {
  fixtureHeaders,
  installVisualViewportFixture,
  setVisualViewportHeight,
} from './surface-helpers';
import { composer, newConversation, openConversation } from './unified-helpers';

// A notice comes when it comes, also while a thumb is on its way to a button
// at the foot of the screen: it never lies over what is pressed there, stays
// on the screen and can be read and dismissed, with large text too.

const KEYBOARD = 320;
const notice = (page: Page) => page.locator('.toast');

/** The strip at a phone's foot its system keeps for itself, which no engine here has. */
async function withHomeIndicator(page: Page): Promise<void> {
  await page.route(/\.css(\?|$)/, async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      body: (await response.text()).replace(
        /env\(safe-area-inset-bottom(,[^()]*(\([^()]*\))?[^()]*)?\)/g,
        '34px',
      ),
    });
  });
}

/** A workflow in the background finishes and says so; with nothing said, earlier ones are forgotten. */
async function tell(page: Page, said = true): Promise<number> {
  const posted = await page.request.post('/__notices_fixture/post', {
    headers: fixtureHeaders(),
    data: said
      ? {
          title: 'Weekly launch check finished',
          message: 'Three of four steps are done. The invoice still waits.',
        }
      : {},
  });
  expect(posted.ok()).toBe(true);
  return ((await posted.json()) as { id?: number }).id ?? 0;
}

/** How much of *target* a notice covers, up and down. */
async function covered(page: Page, target: Locator): Promise<number> {
  const over = await notice(page).last().boundingBox();
  const under = await target.boundingBox();
  if (!over || !under) return NaN;
  return Math.max(
    0,
    Math.min(over.y + over.height, under.y + under.height) -
      Math.max(over.y, under.y),
  );
}

/** A notice comes, is wholly on the screen, covers none of *pressed*, and goes when dismissed. */
async function staysClear(
  page: Page,
  info: TestInfo,
  name: string,
  pressed: Locator[],
  foot = page.viewportSize()!.height,
): Promise<void> {
  await tell(page);
  await expect(notice(page)).toHaveCount(1);
  for (const target of pressed)
    await expect.poll(() => covered(page, target)).toBe(0);
  const at = (await notice(page).boundingBox())!;
  expect(at.y).toBeGreaterThanOrEqual(0);
  expect(at.y + at.height).toBeLessThanOrEqual(foot);
  await assertNoOverflow(page);
  await screenshot(page, info, name);
  await notice(page)
    .getByRole('button', { name: 'Dismiss notification' })
    .tap();
  await expect(notice(page)).toHaveCount(0);
}

const largeText = (page: Page) =>
  page.addStyleTag({ content: ':root { font-size: 200% !important }' });

for (const phone of PHONES)
  test.describe(phone.name, () => {
    onPhone(phone);
    const { width, height } = phone.use.viewport;

    test.beforeEach(async ({ page }) => {
      await asPairedPhone(page);
      await withHomeIndicator(page);
      await tell(page, false);
    });

    test('Home’s Ask box: + and Start chat stay in reach, also over the keyboard', async ({
      page,
    }, info) => {
      await installVisualViewportFixture(page);
      await page.goto('/app-v2/');
      const field = page.getByRole('textbox', { name: 'Ask Row-Bot' });
      await expect(field).toBeInViewport();
      const box = page.locator('.phone-ask');
      await staysClear(page, info, `notice-home-${width}`, [box]);
      await field.fill('Plan the launch');
      await field.focus();
      await setVisualViewportHeight(page, height - KEYBOARD);
      await expect(page.locator('html')).toHaveAttribute(
        'data-virtual-keyboard',
      );
      await staysClear(
        page,
        info,
        `notice-home-keyboard-${width}`,
        [box],
        height - KEYBOARD,
      );
      await largeText(page);
      await staysClear(
        page,
        info,
        `notice-home-keyboard-large-${width}`,
        [box],
        height - KEYBOARD,
      );
    });

    test('a page’s decisions: Send to Row-Bot stays in reach', async ({
      page,
    }, info) => {
      const reset = await page.request.post('/__n5_fixture/reset', {
        headers: fixtureHeaders(),
      });
      expect(reset.ok()).toBe(true);
      await newConversation(page);
      await composer(page).fill(
        'Make me a beta launch plan I can approve step by step',
      );
      await page.getByRole('button', { name: 'Send', exact: true }).tap();
      await page
        .getByRole('log', { name: 'Conversation' })
        .getByRole('group', { name: 'Beta launch plan · page' })
        .getByRole('button', { name: 'Open' })
        .tap();
      await page
        .frameLocator('iframe.page-frame')
        .getByRole('group', { name: 'Your choice on Draft the announcement' })
        .getByRole('button', { name: 'Approve' })
        .click();
      const footer = page.getByRole('region', { name: 'Decisions' });
      const buttons = [
        footer.getByRole('button', { name: 'Send to Row-Bot' }),
        footer.getByRole('button', { name: '1 decision' }),
      ];
      await expect(buttons[0]).toBeEnabled();
      await staysClear(page, info, `notice-page-${width}`, buttons);
      await largeText(page);
      await staysClear(page, info, `notice-page-large-${width}`, buttons);
    });

    test('a design’s page controls stay in reach', async ({ page }, info) => {
      const seeded = await page.request.post('/__a2_fixture/seed', {
        headers: fixtureHeaders(),
      });
      expect(seeded.ok()).toBe(true);
      await openConversation(page, 'a2-design-chat');
      await tapPath(page, [page.getByRole('button', { name: /^Working on / })]);
      const panel = page.getByRole('region', {
        name: 'Design preview',
        exact: true,
      });
      await expect(panel.locator('iframe.design-frame')).toBeVisible();
      const dock = panel.getByRole('toolbar', {
        name: 'Design preview controls',
      });
      await expect(dock).toBeInViewport();
      await staysClear(page, info, `notice-design-${width}`, [dock]);
      await largeText(page);
      await staysClear(page, info, `notice-design-large-${width}`, [dock]);
    });

    test('what Buddy brings up keeps its buttons in reach', async ({
      page,
    }, info) => {
      await page.route('**/api/v1/proactive/settings', async (route) => {
        const response = await route.fetch();
        await route.fulfill({
          response,
          json: { ...(await response.json()), introduced: true },
        });
      });
      await page.route('**/api/v1/proactive/moments', async (route) => {
        const response = await route.fetch();
        await route.fulfill({
          response,
          json: {
            ...(await response.json()),
            items: [
              {
                moment_id: '0123456789abcdef',
                kind: 'follow_up',
                title: 'No reply from Priya Shah · Q3 numbers',
                body: '',
                urgency: 'normal',
                state: 'shown',
                surface: 'buddy',
                created_at: new Date().toISOString(),
                due_at: '',
                expires_at: '',
                shown_at: new Date().toISOString(),
                actions: [{ id: 'open_draft', label: 'Review draft' }],
                prepared_ref: 'fedcba9876543210',
                evidence_count: 1,
              },
            ],
          },
        });
      });
      await page.goto('/app-v2/');
      const strip = page.getByRole('dialog', { name: /Priya Shah/ });
      await expect(strip).toBeVisible({ timeout: 20_000 });
      // Read, so it stays.
      await strip.getByRole('button', { name: 'Review draft' }).focus();
      await staysClear(page, info, `notice-buddy-${width}`, [strip]);
      await largeText(page);
      await staysClear(page, info, `notice-buddy-large-${width}`, [strip]);
    });

    for (const [name, text, answer] of [
      ['approval', 'c1 long approval fixture', 'Deny'],
      ['question', 'n4 question fixture', 'Skip'],
    ])
      test(`an ${name === 'approval' ? 'approval' : 'open question'} is read and answered whole: a notice waits for it`, async ({
        page,
      }, info) => {
        await newConversation(page);
        await composer(page).fill(text);
        await page.getByRole('button', { name: 'Send', exact: true }).tap();
        const card = page
          .getByRole('log', { name: 'Conversation' })
          .locator('.approval-card')
          .last();
        const button = card.getByRole('button', { name: answer, exact: true });
        await expect(button).toBeInViewport();
        const id = await tell(page);
        // It has come, and waits.
        await expect
          .poll(() =>
            page.evaluate(
              () =>
                (
                  JSON.parse(
                    localStorage.getItem('row-bot.notices.v1') ?? '{}',
                  ) as { after?: number }
                ).after,
            ),
          )
          .toBe(id);
        await expect(notice(page)).toHaveCount(0);
        await screenshot(page, info, `notice-${name}-${width}`);
        await button.tap();
        await expect(notice(page)).toBeVisible();
      });
  });
