import {
  request,
  type Locator,
  type Page,
  type TestInfo,
} from '@playwright/test';
import {
  assertNoOverflow,
  expect,
  onlyInChromium,
  screenshot,
  test,
} from './evidence';
import { asPairedPhone, onPhone, PHONES, smallControls } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';

/*
 * 5.6 Projects on a phone (P11): what a computer does with a project, a phone
 * does too. The Library filters by project from a button beside its search,
 * a workflow's sheet puts it in a project, and Knowledge's Scope, beside its
 * views, shows one project's memories. Every change goes through the real server.
 */

async function views(page: Page, info: TestInfo, name: string) {
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await expect(page.locator('html')).toHaveAttribute(
      'data-theme',
      appearance,
    );
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}-${appearance}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

/** A thumb can hit it: 44px or more each way. */
async function thumbSized(target: Locator) {
  const box = (await target.boundingBox())!;
  expect(Math.round(box.height)).toBeGreaterThanOrEqual(44);
  expect(Math.round(box.width)).toBeGreaterThanOrEqual(44);
}

test.afterAll(async () => {
  const fixture = await request.newContext({
    baseURL: process.env.ROW_BOT_BROWSER_BASE_URL,
  });
  await fixture.post('/__phone_c2_fixture/reset', {
    headers: fixtureHeaders(),
  });
  await fixture.post('/__phone_b4_fixture/memories/removed', {
    headers: fixtureHeaders(),
  });
  await fixture.dispose();
});

for (const phone of PHONES)
  test.describe(phone.name, () => {
    onPhone(phone);
    const width = phone.use.viewport.width;

    test('chats stay where they are when the projects arrive after them', async ({
      page,
    }, info) => {
      onlyInChromium(
        'Touch gestures go through a CDP session, which only Chromium has',
      );
      const name = `Orchard ${width} ${info.project.name}`;
      const chat = `Pruning ${width} ${info.project.name}`;
      const named = await page.request.post(
        `/__p3_fixture/named-conversation/${encodeURIComponent(chat)}`,
        { headers: fixtureHeaders() },
      );
      expect(named.ok(), await named.text()).toBe(true);
      await page.goto('/app-v2/library');
      await page
        .getByRole('button', { name: 'More for Chats', exact: true })
        .tap();
      await page.getByRole('menuitem', { name: /^New project/ }).tap();
      const made = page.getByRole('dialog', { name: 'New project' });
      await made.getByRole('textbox', { name: 'Name' }).fill(name);
      await made
        .getByRole('button', { name: 'Create project', exact: true })
        .tap();
      await expect(
        page.getByRole('heading', { level: 1, name, exact: true }),
      ).toBeVisible();

      let answer = () => {};
      await page.route('**/api/v1/projects?*', async (route) => {
        await new Promise<void>((resolve) => (answer = resolve));
        await route.continue();
      });
      const row = page
        .getByRole('region', { name: 'Conversation library', exact: true })
        .getByRole('link', { name: new RegExp(`^${chat}\\b`) });
      const strip = page.getByRole('navigation', { name: 'Projects' });
      // This phone has seen projects: the chats show at once, and hold still.
      await page.goto('/app-v2/library');
      await expect(row).toBeVisible();
      await expect(strip).toHaveCount(0);
      const before = (await row.boundingBox())!.y;
      answer();
      await expect(strip).toBeVisible();
      expect((await row.boundingBox())!.y).toBe(before);
      await screenshot(page, info, `phone-chats-projects-${width}`);

      // Slow projects don't keep the chats away, nor move one under a finger.
      await page.evaluate(() => localStorage.clear());
      await page.reload();
      await expect(row).toBeVisible();
      await screenshot(page, info, `phone-chats-no-projects-${width}`);
      const box = (await row.boundingBox())!;
      const touch = await page.context().newCDPSession(page);
      await touch.send('Input.dispatchTouchEvent', {
        type: 'touchStart',
        touchPoints: [{ x: box.x + 60, y: box.y + box.height / 2 }],
      });
      answer();
      await expect(
        page.getByRole('menu').getByRole('menuitem', { name: /Pin/ }),
      ).toBeVisible();
      // Behind the menu now, which hides the page from a screen reader.
      const pressed = page.locator('.phone-row-main', { hasText: chat });
      expect((await pressed.boundingBox())!.y).toBe(box.y);
      await touch.send('Input.dispatchTouchEvent', {
        type: 'touchEnd',
        touchPoints: [],
      });
      await page.keyboard.press('Escape');
      await expect(strip).toBeVisible();
    });

    test('filters the Library and Knowledge by project, and puts a workflow in one, all from a phone (P11)', async ({
      page,
    }, info) => {
      await asPairedPhone(page);
      const seeded = await page.request.post('/__phone_c2_fixture/workflows', {
        headers: fixtureHeaders(),
      });
      expect(seeded.ok(), await seeded.text()).toBe(true);
      // General memories, so Knowledge has a list to filter.
      const remembered = await page.request.post(
        '/__phone_b4_fixture/memories/seeded',
        { headers: fixtureHeaders() },
      );
      expect(remembered.ok(), await remembered.text()).toBe(true);
      await page.emulateMedia({ reducedMotion: 'reduce' });
      // Its own name in each screen project, so both can run on one server.
      const name = `Allotment ${width} ${info.project.name}`;

      // A project, made on the phone from Chats ⋯.
      await page.goto('/app-v2/library');
      await page
        .getByRole('button', { name: 'More for Chats', exact: true })
        .tap();
      await page.getByRole('menuitem', { name: /^New project/ }).tap();
      const made = page.getByRole('dialog', { name: 'New project' });
      await made.getByRole('textbox', { name: 'Name' }).fill(name);
      await made
        .getByRole('button', { name: 'Create project', exact: true })
        .tap();
      await expect(made).toHaveCount(0);
      // It opens the project: leaving while that page's code still loads is an error in the console (WebKit).
      await expect(
        page.getByRole('heading', { level: 1, name, exact: true }),
      ).toBeVisible();

      // The Library: a button beside the search, the line above to clear it.
      await page.goto('/app-v2/library');
      const filter = page.getByRole('button', {
        name: 'Project: All projects',
        exact: true,
      });
      await thumbSized(filter);
      // It's in the search field's middle, also when large text makes that taller.
      const search = page.getByRole('searchbox', {
        name: 'Search titles and messages',
      });
      const offCentre = async () => {
        const [button, field] = [
          (await filter.boundingBox())!,
          (await search.boundingBox())!,
        ];
        return Math.abs(
          button.y + button.height / 2 - field.y - field.height / 2,
        );
      };
      expect(await offCentre()).toBeLessThanOrEqual(1);
      await page.evaluate(() =>
        document.documentElement.style.setProperty('font-size', '175%'),
      );
      expect((await search.boundingBox())!.height).toBeGreaterThan(50);
      expect(await offCentre()).toBeLessThanOrEqual(1);
      await page.evaluate(() =>
        document.documentElement.style.removeProperty('font-size'),
      );
      await filter.tap();
      const menu = page.getByRole('menu');
      await expect(
        menu.getByRole('menuitem', { name: 'All projects', exact: true }),
      ).toBeVisible();
      await expect(
        menu.getByRole('menuitem', { name: 'No project', exact: true }),
      ).toBeVisible();
      await views(page, info, `phone-library-project-filter-${width}`);
      await menu.getByRole('menuitem', { name, exact: true }).tap();
      await expect(page.getByText(`In ${name}`, { exact: true })).toBeVisible();
      await expect(
        page.getByRole('button', { name: `Project: ${name}`, exact: true }),
      ).toBeVisible();
      await views(page, info, `phone-library-in-project-${width}`);
      await page
        .getByRole('button', { name: 'Show every chat', exact: true })
        .tap();
      await expect(
        page.getByRole('button', {
          name: 'Project: All projects',
          exact: true,
        }),
      ).toBeVisible();

      // A workflow's sheet puts it in the project, saved with the tick.
      const openBrief = async () => {
        await page.goto('/app-v2/?tab=workflows');
        await page
          .getByRole('list', { name: 'Workflows' })
          .getByRole('listitem')
          .filter({ hasText: 'Morning Brief' })
          .getByRole('button', { name: /^Morning Brief/ })
          .tap();
        return page.getByRole('dialog', { name: 'Morning Brief' });
      };
      const sheet = await openBrief();
      await sheet
        .getByRole('button', { name: 'Project: No project', exact: true })
        .tap();
      await page.getByRole('menuitem', { name, exact: true }).tap();
      const save = sheet.getByRole('button', {
        name: 'Save Project',
        exact: true,
      });
      await thumbSized(save);
      await views(page, info, `phone-workflow-project-${width}`);
      await save.tap();
      await expect(save).toHaveCount(0);
      await expect(
        sheet.getByRole('button', { name: `Project: ${name}`, exact: true }),
      ).toBeVisible();
      // Saved on the server: the sheet reads it back when opened again.
      await expect(
        (await openBrief()).getByRole('button', {
          name: `Project: ${name}`,
          exact: true,
        }),
      ).toBeVisible();

      // Knowledge from the project's Memory part: filtered to it, and the
      // button beside its views chooses another.
      await page.goto('/app-v2/projects');
      // A row is named with its chats and when it was last used.
      await page
        .getByRole('link', { name: new RegExp(`^${name}\\b`) })
        .first()
        .tap();
      await page
        .getByRole('link', { name: 'See what it learned here', exact: true })
        .tap();
      // It taught nothing yet, but other memories exist: it says so.
      await expect(
        page.getByText(`Nothing learned in ${name} yet.`, { exact: true }),
      ).toBeVisible();
      const memories = page.getByRole('button', {
        name: `Scope: ${name}`,
        exact: true,
      });
      await thumbSized(memories);
      await memories.tap();
      const choices = page.getByRole('menu');
      for (const choice of ['Everything', 'General, no project', name])
        await expect(
          choices.getByRole('menuitem', { name: choice, exact: true }),
        ).toBeVisible();
      await views(page, info, `phone-knowledge-project-filter-${width}`);
      await choices
        .getByRole('menuitem', { name: 'Everything', exact: true })
        .tap();
      // Every memory again, and the button no longer names the project.
      await expect(memories).toHaveCount(0);
      await expect(
        page.getByRole('button', { name: 'Scope: Everything', exact: true }),
      ).toBeVisible();
      await expect(
        page.getByRole('list', { name: 'Memories' }).getByRole('listitem'),
      ).not.toHaveCount(0);
    });

    test('Projects and a project’s page say their name once, in the header, with 44 px for a finger everywhere', async ({
      page,
    }, info) => {
      await asPairedPhone(page);
      const made = async (name: string) => {
        await page
          .getByRole('button', { name: 'New project', exact: true })
          .or(page.getByRole('button', { name: 'New project', exact: false }))
          .first()
          .tap();
        const dialog = page.getByRole('dialog', { name: 'New project' });
        await dialog.getByRole('textbox', { name: 'Name' }).fill(name);
        await dialog
          .getByRole('button', { name: 'Create project', exact: true })
          .tap();
        await expect(dialog).toHaveCount(0);
      };
      const name = `Community allotments and seed swaps ${width} ${info.project.name}`;
      await page.goto('/app-v2/projects');
      await made(name);
      await page.goto('/app-v2/projects');
      const row = page
        .getByRole('list', { name: 'Projects', exact: true })
        .getByRole('link', { name: new RegExp(`^${name}\\b`) })
        .first();
      await expect(row).toBeVisible();
      await expect(
        page.getByText('Projects', { exact: true }).filter({ visible: true }),
      ).toHaveCount(1);
      expect(await smallControls(page)).toEqual([]);
      await views(page, info, `phone-look-projects-${width}`);

      await row.tap();
      const header = page.locator('.phone-header');
      const title = header.getByRole('heading', { level: 1, name });
      await expect(title).toBeInViewport({ ratio: 1 });
      await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1);
      await expect(
        page.getByRole('region', { name: 'Memory', exact: true }),
      ).toBeVisible();
      expect(await smallControls(page)).toEqual([]);
      await views(page, info, `phone-look-project-${width}`);
      // What a computer shows as buttons is in the menu: Edit and Run from one chat.
      await header
        .getByRole('button', { name: 'Project actions', exact: true })
        .tap();
      await expect(
        page.getByRole('menuitem', { name: /^Run from one chat/ }),
      ).toBeVisible();
      await page.getByRole('menuitem', { name: 'Edit…', exact: true }).tap();
      const editor = page.getByRole('dialog');
      await expect(editor.getByRole('textbox', { name: 'Name' })).toHaveValue(
        name,
      );
      await page.goBack();
      await expect(editor).toHaveCount(0);

      await page.addStyleTag({
        content: ':root { font-size: 140% !important }',
      });
      await assertNoOverflow(page);
      expect(await smallControls(page)).toEqual([]);
      await screenshot(page, info, `phone-look-project-large-text-${width}`);
      await header.getByRole('button', { name: 'Back', exact: true }).tap();
      await expect(page).toHaveURL(/\/app-v2\/projects$/);

      // Delete is in the menu too; the specs after this one find no more projects than before.
      await row.tap();
      await header
        .getByRole('button', { name: 'Project actions', exact: true })
        .tap();
      await page.getByRole('menuitem', { name: 'Delete…', exact: true }).tap();
      await page
        .getByRole('dialog', { name: `Delete '${name}'?` })
        .getByRole('button', { name: /^Delete/ })
        .last()
        .tap();
      await expect(page).toHaveURL(/\/app-v2\/projects$/);
      await expect(row).toHaveCount(0);
    });
  });
