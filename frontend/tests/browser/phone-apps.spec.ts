import type { Page } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { asPairedPhone, onPhone, PHONES, smallControls } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';

/*
 * Apps and Skills on a phone, in the approved phone look: one header line that names the page, a search field with
 * its filters inside and + beside it, plain rows, and an app's page whose maker, warnings and access need no tap.
 */

const header = (page: Page) => page.locator('.settings-shell-header');
const textSize = (page: Page, percent: number) =>
  page.addStyleTag({
    content: `:root { font-size: ${percent}% !important }`,
  });

/** The person's larger text on a narrow phone: a finger still fits, no line runs into the next, and no name, label or button is cut. */
async function readableLarger(page: Page) {
  const size = page.viewportSize()!;
  await page.setViewportSize({ width: 360, height: 740 });
  for (const percent of [140, 200]) {
    await textSize(page, percent);
    await expect
      .poll(() => smallControls(page), { message: `${percent}%` })
      .toEqual([]);
    await assertNoOverflow(page);
    await expect
      .poll(
        () =>
          page.locator('.settings-shell').evaluate((shell) =>
            [
              ...shell.querySelectorAll<HTMLElement>(
                'p, span, strong, small, h1, h2, h3, h4, dt, dd, button',
              ),
            ]
              // Seen, not what only a screen reader is told.
              .filter((node) => node.checkVisibility() && node.clientWidth > 1)
              .filter((node) => {
                const { fontSize, lineHeight } = getComputedStyle(node);
                return (
                  parseFloat(lineHeight) < parseFloat(fontSize) ||
                  (node.matches(
                    'button, strong, .status-indicator-label, .app-label, .app-publisher, .app-chip, [aria-checked="true"]',
                  ) &&
                    node.scrollWidth > node.clientWidth + 1) ||
                  (node.matches('h1, strong') &&
                    node.scrollHeight > node.clientHeight + 2)
                );
              })
              .map((node) => node.textContent?.slice(0, 40)),
          ),
        { message: `${percent}%, whole` },
      )
      .toEqual([]);
  }
  await page.setViewportSize(size);
}

/** One heading names the page, on one line with ‹ and the page's own buttons. */
async function oneHeaderLine(page: Page, name: string) {
  const heading = page.getByRole('heading', { level: 1 });
  await expect(heading).toHaveText(name);
  const box = (await header(page).boundingBox())!;
  expect(box.height).toBeLessThanOrEqual(56);
  // Past ‹, its name starts where every other page's in Settings does.
  expect((await heading.boundingBox())!.x).toBeLessThanOrEqual(52);
  const middle = box.y + box.height / 2;
  for (const part of [
    heading,
    header(page).getByRole('button', { name: 'Search', exact: true }),
  ]) {
    const at = (await part.boundingBox())!;
    expect(Math.abs(at.y + at.height / 2 - middle)).toBeLessThanOrEqual(2);
  }
}

async function comfortable(page: Page) {
  await assertNoOverflow(page);
  expect(await smallControls(page)).toEqual([]);
}

for (const phone of PHONES)
  test.describe(phone.name, () => {
    onPhone(phone);
    const { width, height } = phone.use.viewport;

    test.beforeEach(async ({ page }) => {
      await asPairedPhone(page);
      const seeded = await page.request.post('/__p5_fixture/apps', {
        headers: fixtureHeaders(),
      });
      expect(seeded.ok(), await seeded.text()).toBe(true);
    });

    test('Apps: icons where labels were, sliders only for filters, Advanced behind ⋯', async ({
      page,
    }, info) => {
      await page.goto('/app-v2/settings/apps');
      await expect(
        page.getByRole('heading', { name: 'Featured' }),
      ).toBeVisible();
      await oneHeaderLine(page, 'Apps');
      // Plain rows, one under the other, from the first screen's top half on.
      const rows = page.locator('.apps-library .app-card');
      const first = (await rows.nth(0).boundingBox())!;
      const second = (await rows.nth(1).boundingBox())!;
      expect(first.y).toBeLessThan(height / 2);
      expect(first.height).toBeLessThanOrEqual(80);
      expect(second.x).toBe(first.x);
      await comfortable(page);
      await screenshot(page, info, `phone-look-apps-${width}`);
      await accessibility(page, info, `phone-look-apps-${width}`);

      // A category is an icon with its name for a screen reader, and shows the name once chosen.
      const categories = page.getByRole('radiogroup', { name: 'Categories' });
      // One row that scrolls sideways, not Settings' own choices, which wrap in a box.
      const boxes = await categories
        .getByRole('radio')
        .evaluateAll((options) =>
          options.map((option) => option.getBoundingClientRect().toJSON()),
        );
      expect(new Set(boxes.map(({ y }) => Math.round(y))).size).toBe(1);
      expect(Math.round(boxes[1].width)).toBe(44);
      const chat = categories.getByRole('radio', { name: 'Chat apps' });
      await chat.tap();
      await expect(page).toHaveURL(/category=chat/);
      await expect(chat).toBeChecked();
      await categories.getByRole('radio', { name: 'All', exact: true }).tap();
      await expect(page).not.toHaveURL(/category=/);

      // Filters open from inside the search field; what is on shows, and one tap clears it.
      const field = page.getByRole('searchbox', { name: 'Search apps' });
      await field.fill('email');
      const filters = page.getByRole('button', { name: /^Filters/ });
      await expect(filters).toBeVisible();
      const box = (await field.boundingBox())!;
      const inside = (await filters.boundingBox())!;
      expect(inside.x + inside.width).toBeLessThanOrEqual(box.x + box.width);
      expect(
        Math.abs(inside.y + inside.height / 2 - box.y - box.height / 2),
      ).toBeLessThanOrEqual(2);
      await comfortable(page);
      await screenshot(page, info, `phone-look-apps-search-${width}`);
      await filters.tap();
      const sheet = page.getByRole('dialog', { name: 'Filters' });
      await sheet.getByRole('switch', { name: 'No sign-in needed' }).tap();
      await sheet.getByRole('button', { name: /^Show / }).tap();
      await expect(sheet).toHaveCount(0);
      const clear = page.getByRole('button', { name: 'Clear filters' });
      await expect(clear).toBeVisible();
      await clear.tap();
      await expect(clear).toHaveCount(0);

      // The header's ⋯ holds the rest.
      const more = header(page).getByRole('button', { name: 'More for Apps' });
      await more.tap();
      const menu = page.getByRole('menu');
      await expect(
        menu.getByRole('menuitem', { name: 'Refresh catalogs' }),
      ).toHaveAccessibleDescription(/What you typed isn’t sent/);
      await screenshot(page, info, `phone-look-apps-more-${width}`);
      await menu.getByRole('menuitem', { name: 'Advanced' }).tap();
      await expect(page).toHaveURL(/view=advanced/);
      await expect(
        page.getByRole('button', { name: 'Update all', exact: true }),
      ).toBeVisible();
      await oneHeaderLine(page, 'Advanced');
      // Each catalog's button or switch is beside its words.
      const composio = page
        .getByRole('listitem')
        .filter({ hasText: 'Composio' });
      expect((await composio.boundingBox())!.height).toBeLessThanOrEqual(72);
      await comfortable(page);
      await screenshot(page, info, `phone-look-apps-advanced-${width}`);
      await header(page).getByRole('button', { name: 'Back' }).tap();
      await oneHeaderLine(page, 'Apps');

      await readableLarger(page);
      await page.goto('/app-v2/settings/apps');
      await expect(rows.first()).toBeVisible();
      await readableLarger(page);
      await screenshot(page, info, `phone-look-apps-large-text-${width}`);
    });

    test('turning the phone sideways keeps what is typed, and the field stays in use', async ({
      page,
    }) => {
      await page.goto('/app-v2/settings/apps');
      const field = page.getByRole('searchbox', { name: 'Search apps' });
      await field.tap();
      await field.pressSequentially('ema');
      // Held as an element, so a field drawn afresh is not mistaken for it.
      const same = (await field.elementHandle())!;
      for (const size of [
        { width: height, height: width },
        { width, height },
      ]) {
        await page.setViewportSize(size);
        await expect(header(page)).toHaveCount(1);
        await expect(field).toHaveValue('ema');
        await expect(field).toBeFocused();
        expect(await same.evaluate((node) => node.isConnected)).toBe(true);
      }
      await field.pressSequentially('il');
      await expect(page).toHaveURL(/q=email/);
    });

    test('an app says who made it, that it is out of date and where what you ask goes, without a tap', async ({
      page,
    }, info) => {
      await page.route(
        (url) => url.pathname.endsWith('/integrations/detail'),
        async (route) => {
          const response = await route.fetch();
          const view = await response.json();
          view.entry.upkeep = {
            state: 'deprecated',
            note: 'Old server; its maker says to use the hosted one.',
            since: '',
            no_fixes: true,
          };
          await route.fulfill({ response, json: view });
        },
      );
      await page.goto('/app-v2/settings/apps?q=linear');
      await page
        .getByRole('link', { name: /^Linear/ })
        .first()
        .tap();
      const app = page.getByRole('article', { name: 'Linear', exact: true });
      await expect(app).toBeVisible();
      await oneHeaderLine(page, 'Linear');
      for (const said of [
        app.getByText('Official', { exact: true }),
        app.getByText('Deprecated', { exact: true }),
        app.getByRole('note').filter({ hasText: 'no more security fixes' }),
        app.getByText(/What you ask goes to mcp\.linear\.app/),
        app.getByRole('button', { name: 'Connect', exact: true }),
      ])
        await expect(said.first()).toBeInViewport();
      await comfortable(page);
      await screenshot(page, info, `phone-look-app-${width}`);
      await accessibility(page, info, `phone-look-app-${width}`);
      await readableLarger(page);
      await screenshot(page, info, `phone-look-app-large-text-${width}`);
      await header(page).getByRole('button', { name: 'Back' }).tap();
      await expect(page).toHaveURL(/\/settings\/apps/);
    });

    test('Skills: + makes one, or adds one from a link', async ({
      page,
    }, info) => {
      await page.goto('/app-v2/settings/skills');
      await expect(
        page.getByRole('heading', { name: 'Featured' }),
      ).toBeVisible();
      await oneHeaderLine(page, 'Skills');
      await comfortable(page);
      await screenshot(page, info, `phone-look-skills-${width}`);
      const add = page.getByRole('button', { name: 'Add a skill' });
      await add.tap();
      await page.getByRole('menuitem', { name: 'Add from link or file' }).tap();
      const dialog = page.getByRole('dialog');
      await expect(dialog).toBeVisible();
      await page.goBack();
      await expect(dialog).toHaveCount(0);
      await add.tap();
      await page.getByRole('menuitem', { name: 'Create a skill' }).tap();
      await expect(page).toHaveURL(/\/settings\/skills\/new/);
    });
  });
