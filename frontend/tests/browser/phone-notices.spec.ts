import type { Locator, Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { asPairedPhone, onPhone, PHONES, tapPath } from './phone-helpers';
import {
  fixtureHeaders,
  installVisualViewportFixture,
  offerInstall,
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

/** How much of *target* the notice, or what else is *above* it, covers, up and down. */
async function covered(
  page: Page,
  target: Locator,
  above = notice(page).last(),
): Promise<number> {
  const over = await above.boundingBox();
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
  // Under the pointer it stays, however slow the machine.
  await notice(page).hover();
  for (const target of pressed)
    await expect.poll(() => covered(page, target)).toBe(0);
  const at = (await notice(page).boundingBox())!;
  expect(at.y).toBeGreaterThanOrEqual(0);
  expect(at.y + at.height).toBeLessThanOrEqual(foot);
  await assertNoOverflow(page);
  await screenshot(page, info, name);
  await notice(page)
    .getByRole('button', { name: 'Dismiss notification' })
    .click();
  await expect(notice(page)).toHaveCount(0);
}

/** *count* workflows finish one after another, each with a notice of two or three lines. */
async function tellMany(page: Page, count: number): Promise<void> {
  await tell(page, false);
  for (let n = 1; n <= count; n += 1) {
    const posted = await page.request.post('/__notices_fixture/post', {
      headers: fixtureHeaders(),
      data: {
        keep: true,
        title: `Launch check ${n} finished`,
        message: 'Three of four steps are done. The invoice still waits.',
      },
    });
    expect(posted.ok()).toBe(true);
  }
}

/**
 * Of the notices up, three at most: the newest is whole on the screen with its Dismiss under a finger; the
 * others are whole too, or a scroll or Tab away; none has its words cut while there is room for them, and none
 * covers *clear*. Then they go when dismissed or, *left* alone, by themselves (which takes 5 s).
 */
async function severalStay(
  page: Page,
  info: TestInfo,
  name: string,
  count: number,
  foot = page.viewportSize()!.height,
  clear?: Locator,
  left = false,
): Promise<void> {
  await tellMany(page, count);
  const up = Math.min(3, count);
  await expect(notice(page)).toHaveCount(up);
  const newest = notice(page).last();
  await expect(newest).toContainText(`Launch check ${count} finished`);
  const whole = async (one: Locator) => {
    const { y, height } = (await one.boundingBox())!;
    return y >= 0 && y + height <= foot;
  };
  await expect.poll(() => whole(newest)).toBe(true);
  // Held under the pointer.
  await newest.hover();
  if (clear)
    for (const one of await notice(page).all())
      await expect.poll(() => covered(page, clear, one)).toBe(0);
  // Words scroll inside a notice only where that notice alone fills the room.
  const squeezed = () =>
    page.evaluate(() => {
      const room = document
        .querySelector('.notification-layer')!
        .getBoundingClientRect().height;
      return [...document.querySelectorAll<HTMLElement>('.toast')].filter(
        (toast) => {
          const words = toast.querySelector('.toast-message')!;
          return (
            words.scrollHeight > words.clientHeight + 1 &&
            toast.getBoundingClientRect().height < room - 1
          );
        },
      ).length;
    });
  await expect.poll(squeezed).toBe(0);
  await screenshot(page, info, name);
  await accessibility(page, info, name);
  for (let at = 0; at < up; at += 1) {
    const one = notice(page).nth(at);
    // Over the keyboard a finger scrolls: the focus stays in the field, or the keyboard would close.
    if (foot < page.viewportSize()!.height) await one.scrollIntoViewIfNeeded();
    else await one.focus();
    await expect.poll(() => whole(one)).toBe(true);
  }
  await newest.getByRole('button', { name: 'Dismiss notification' }).click();
  await expect(
    notice(page).filter({ hasText: `Launch check ${count} finished` }),
  ).toHaveCount(0);
  if (!left)
    for (let others = up - 1; others > 0; others -= 1) {
      await notice(page)
        .last()
        .getByRole('button', { name: 'Dismiss notification' })
        .click();
      await expect(notice(page)).toHaveCount(others - 1);
    }
  await expect(notice(page)).toHaveCount(0, { timeout: 15_000 });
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

    test('several notices at once: the newest is whole, the others in reach, no words squeezed', async ({
      page,
    }, info) => {
      test.setTimeout(120_000);
      await installVisualViewportFixture(page);
      await page.goto('/app-v2/');
      const field = page.getByRole('textbox', { name: 'Ask Row-Bot' });
      const box = page.locator('.phone-ask');
      await expect(field).toBeInViewport();
      for (const count of [2, 3, 5])
        await severalStay(
          page,
          info,
          `several-${count}-${width}`,
          count,
          height,
          box,
          count === 3,
        );
      await field.fill('Plan the launch');
      await field.focus();
      await setVisualViewportHeight(page, height - KEYBOARD);
      const foot = height - KEYBOARD;
      const overKeyboard = async (text: string) => {
        for (const count of [2, 3]) {
          await field.focus();
          await severalStay(
            page,
            info,
            `several-${count}-keyboard${text}-${width}`,
            count,
            foot,
            box,
          );
        }
      };
      await overKeyboard('');
      await largeText(page);
      await overKeyboard('-large');
      await setVisualViewportHeight(page, height);
      for (const count of [2, 3, 5])
        await severalStay(
          page,
          info,
          `several-${count}-large-${width}`,
          count,
          height,
          box,
        );
    });

    test('a notice taller than its room scrolls, and says so to a keyboard', async ({
      page,
    }, info) => {
      await installVisualViewportFixture(page);
      await page.goto('/app-v2/');
      const field = page.getByRole('textbox', { name: 'Ask Row-Bot' });
      await field.fill('Plan the launch');
      await field.focus();
      await largeText(page);
      await setVisualViewportHeight(page, height - KEYBOARD - 120);
      await tell(page);
      await notice(page).hover();
      const words = notice(page).getByRole('group', { name: 'Notice' });
      await expect(words).toBeInViewport({ ratio: 1 });
      await screenshot(page, info, `tall-${width}`);
      await accessibility(page, info, `tall-${width}`);
      // Where it all shows, it is no stop for the keyboard.
      await setVisualViewportHeight(page, height);
      await expect(notice(page)).toBeVisible();
      await expect(words).toHaveCount(0);
      await notice(page)
        .getByRole('button', { name: 'Dismiss notification' })
        .tap();
      await expect(notice(page)).toHaveCount(0);
    });

    test('the offer to install leaves the foot of a page free, and is itself in reach', async ({
      page,
    }, info) => {
      await installVisualViewportFixture(page);
      await page.goto('/app-v2/');
      const box = page.locator('.phone-ask');
      await expect(box).toBeInViewport();
      await offerInstall(page);
      const offer = page.getByTestId('pwa-status');
      const install = offer.getByRole('button', { name: 'Install app' });
      const free = async (name: string) => {
        await expect.poll(() => covered(page, box, offer)).toBe(0);
        for (const button of [
          install,
          box.getByRole('button', { name: /^Add / }),
        ]) {
          await expect(button).toBeInViewport({ ratio: 1 });
          await button.tap({ trial: true });
        }
        await staysClear(page, info, name, [box, offer]);
      };
      await free(`install-home-${width}`);
      const large = await largeText(page);
      await free(`install-home-large-${width}`);
      await large.evaluate((style) => (style as Element).remove());
      const tabs = page.getByRole('navigation', { name: 'Main' });
      for (const tab of ['Chats', 'Workflows', 'Settings']) {
        await tabs.getByRole('link', { name: tab }).tap();
        await expect
          .poll(() => covered(page, page.locator('.workspace-columns'), offer))
          .toBe(0);
        await staysClear(page, info, `install-${tab.toLowerCase()}-${width}`, [
          offer,
        ]);
      }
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
      await offerInstall(page);
      const install = page.getByTestId('pwa-status');
      await expect(install).toBeVisible();
      for (const button of buttons)
        await expect.poll(() => covered(page, button, install)).toBe(0);
      await screenshot(page, info, `install-page-large-${width}`);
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

    test('what Buddy brings up covers nothing at the foot of a page, and keeps its buttons in reach', async ({
      page,
    }, info) => {
      await installVisualViewportFixture(page);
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
      await page.route('**/api/v1/proactive/moments/*/feedback', (route) =>
        route.fulfill({ json: {} }),
      );
      await page.goto('/app-v2/');
      const strip = page.getByRole('dialog', { name: /Priya Shah/ });
      const act = strip.getByRole('button', { name: 'Review draft' });
      const notNow = strip.getByRole('button', { name: 'Not now' });
      await expect(strip).toBeVisible({ timeout: 20_000 });
      // Under the pointer it stays; a notice or a new layout takes the pointer from it.
      const held = () => strip.hover();
      await held();
      const box = page.locator('.phone-ask');
      const field = page.getByRole('textbox', { name: 'Ask Row-Bot' });
      // A finger lands on each of them, not on what lies over it.
      const inReach = async (name: string, more: Locator[]) => {
        await held();
        await expect.poll(() => covered(page, box, strip)).toBe(0);
        for (const button of [act, notNow, ...more]) {
          await expect(button).toBeInViewport({ ratio: 1 });
          await button.tap({ trial: true });
        }
        await assertNoOverflow(page);
        await screenshot(page, info, name);
      };
      const add = box.getByRole('button', { name: /^Add / });
      const start = box.getByRole('button', { name: 'Start chat' });
      await inReach(`buddy-home-${width}`, [field, add]);
      await staysClear(page, info, `notice-buddy-${width}`, [strip, box]);
      await field.fill('Plan the launch');
      await field.focus();
      await setVisualViewportHeight(page, height - KEYBOARD);
      await expect(page.locator('html')).toHaveAttribute(
        'data-virtual-keyboard',
      );
      await inReach(`buddy-keyboard-${width}`, [field, add, start]);
      const large = await largeText(page);
      await inReach(`buddy-keyboard-large-${width}`, [field, add, start]);
      await staysClear(
        page,
        info,
        `notice-buddy-keyboard-large-${width}`,
        [strip, box],
        height - KEYBOARD,
      );
      await held();
      await setVisualViewportHeight(page, height);
      await inReach(`buddy-home-large-${width}`, [field, add, start]);
      // Its lines grow with the text, never into each other.
      expect(
        await strip
          .getByText(/Priya Shah/)
          .first()
          .evaluate((line) => {
            const style = getComputedStyle(line);
            return parseFloat(style.lineHeight) / parseFloat(style.fontSize);
          }),
      ).toBeGreaterThan(1.2);
      await staysClear(page, info, `notice-buddy-large-${width}`, [strip, box]);
      await held();
      await large.evaluate((style) => (style as Element).remove());
      // On its side, the strip gives way to the box while the keyboard is up.
      await page.setViewportSize({ width: 667, height: 375 });
      await setVisualViewportHeight(page, 375);
      await inReach(`buddy-side-${width}`, [field, add, start]);
      await field.focus();
      await setVisualViewportHeight(page, 175);
      await expect(strip).toBeHidden();
      for (const button of [add, start]) {
        await expect(button).toBeInViewport({ ratio: 1 });
        await button.tap({ trial: true });
      }
      await setVisualViewportHeight(page, height);
      await page.setViewportSize({ width, height });
      await held();
      // The other places of the tab bar end above it too.
      for (const tab of ['Chats', 'Workflows', 'Settings']) {
        await page
          .getByRole('navigation', { name: 'Main' })
          .getByRole('link', { name: tab })
          .tap();
        await held();
        await expect
          .poll(() => covered(page, page.locator('.workspace-columns'), strip))
          .toBe(0);
        await screenshot(page, info, `buddy-${tab.toLowerCase()}-${width}`);
      }
      await notNow.tap();
      await expect(strip).toHaveCount(0);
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

test('on a computer several notices at once stay whole too, also zoomed in', async ({
  page,
}, info) => {
  await tell(page, false);
  await newConversation(page);
  for (const count of [2, 3, 5])
    await severalStay(page, info, `several-${count}-computer`, count);
  // A small window at 200%: about what a phone's width leaves.
  await page.setViewportSize({ width: 640, height: 450 });
  await severalStay(page, info, 'several-3-small-window', 3);
  // Less room than one notice needs: its words scroll by keyboard.
  await page.setViewportSize({ width: 320, height: 280 });
  await largeText(page);
  await tell(page);
  await notice(page).hover();
  const words = notice(page).getByRole('group', { name: 'Notice' });
  await expect(words).toBeInViewport({ ratio: 1 });
  await screenshot(page, info, 'tall-small-window');
  await words.focus();
  await page.keyboard.press('End');
  await expect
    .poll(() =>
      words.evaluate(
        (node) => node.scrollHeight - node.clientHeight - node.scrollTop,
      ),
    )
    .toBeLessThan(2);
});

test('on a computer a notice leaves an approval’s buttons free, also beside an open panel', async ({
  page,
}, info) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await tell(page, false);
  await newConversation(page);
  await composer(page).fill('c1 long approval fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page
    .getByRole('log', { name: 'Conversation' })
    .locator('.approval-card')
    .last();
  const deny = card.getByRole('button', { name: 'Deny', exact: true });
  await expect(deny).toBeInViewport();
  for (const width of [1280, 800]) {
    await page.setViewportSize({ width, height: 800 });
    await deny.scrollIntoViewIfNeeded();
    await staysClear(page, info, `notice-beside-approval-${width}`, [deny]);
  }
  await deny.click();
  // Answered, the next one is at the foot again.
  await tell(page);
  await expect(notice(page)).toHaveCount(1);
  await expect
    .poll(async () => (await notice(page).boundingBox())!.y)
    .toBeGreaterThan(400);
});
