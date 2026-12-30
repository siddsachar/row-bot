import type { Locator, Page } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES, tapPath } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import {
  conversationState,
  newConversation,
  openAddResource,
  openConversation,
  revealContextControl,
} from './unified-helpers';

// Working on, on a phone (B3, D5 A): a design is previewed and paged through,
// a code folder's Changes and Files are read. Edit, zoom, size, Run and Git
// stay on the computer, and a link that leads to one says so.

/** Once per backend: A2's chats bound to the fixture's deck and code folder. */
async function seed(page: Page): Promise<void> {
  const response = await page.request.post('/__a2_fixture/seed', {
    headers: fixtureHeaders(),
  });
  expect(response.ok(), await response.text()).toBe(true);
}

const preview = (page: Page) =>
  page.getByRole('region', { name: 'Design preview', exact: true });
const inspector = (page: Page) =>
  page.getByRole('region', { name: / inspector$/ });
const workingOn = (page: Page) =>
  page.getByRole('button', { name: /^Working on / });

/** A wider screen opens the chat's design from the header's Open panel menu. */
async function openFromHeader(
  page: Page,
  panel: Locator,
  name: RegExp,
): Promise<void> {
  const menu = page.getByRole('button', { name: 'Open panel', exact: true });
  await expect(panel.or(menu).first()).toBeVisible();
  if (await panel.isVisible()) return;
  await menu.click();
  await page.getByRole('menuitem', { name }).click();
}

/** Brought into view, all of it shows: nothing lies over any of its lines. */
const readable = (target: Locator) =>
  target.evaluate((node) => {
    node.scrollIntoView({ block: 'center' });
    const { left, top, width, height } = node.getBoundingClientRect();
    const shows = (y: number) => {
      const hit = document.elementFromPoint(left + width / 2, y);
      return Boolean(hit && (node.contains(hit) || hit.contains(node)));
    };
    // What is taller than its place is read line by line as it scrolls by.
    const room = node.closest('.dialog-body')!.clientHeight;
    if (height > room) return room > 60 && shows(top + height / 2);
    return shows(top + 3) && shows(top + height / 2) && shows(top + height - 3);
  });

const visibleHeight = (page: Page) =>
  page.evaluate(() => Math.round(window.visualViewport!.height));

/** The phone's keyboard, as the browser reports it: the page keeps its height,
 * and the keyboard goes the moment no field has focus, before a tap's click. */
async function openKeyboard(page: Page, height: number): Promise<void> {
  await page.evaluate((keyboard) => {
    const viewport = window.visualViewport!;
    Object.defineProperty(viewport, 'height', {
      configurable: true,
      get: () =>
        window.innerHeight -
        (document.activeElement?.matches('input, textarea') ? keyboard : 0),
    });
    const resized = () => viewport.dispatchEvent(new Event('resize'));
    document.addEventListener('focusin', resized);
    document.addEventListener('focusout', resized);
    resized();
  }, height);
  await expect(page.locator('html')).toHaveAttribute(
    'data-virtual-keyboard',
    '',
  );
}

async function height(target: Locator): Promise<number> {
  return (await target.boundingBox())!.height;
}

/** The design's desktop tools: none of them shows on a phone. */
async function expectNoEditing(panel: Locator): Promise<void> {
  await expect(
    panel.getByRole('radiogroup', { name: 'Design mode' }),
  ).toHaveCount(0);
  await expect(panel.getByRole('radio', { name: 'Edit' })).toHaveCount(0);
  await expect(
    panel.getByRole('combobox', { name: 'Preview zoom' }),
  ).toHaveCount(0);
  await expect(panel.getByRole('button', { name: /^Size: / })).toHaveCount(0);
  for (const name of ['Undo', 'Redo', 'Versions', 'Inspector'])
    await expect(panel.getByRole('button', { name, exact: true })).toHaveCount(
      0,
    );
}

for (const phone of PHONES)
  test.describe(phone.name, () => {
    onPhone(phone);
    const width = phone.use.viewport.width;

    test.beforeEach(async ({ page }) => {
      await seed(page);
      await asPairedPhone(page);
    });

    test('a design opens from its chat and reaches page 2 in two taps, with no Edit, zoom or size and a toolbar that fits', async ({
      page,
    }, info) => {
      await openConversation(page, 'a2-design-chat');
      const panel = preview(page);
      const next = panel.getByRole('button', { name: 'Next slide' });
      expect(await tapPath(page, [workingOn(page)])).toBe(1);
      await expect(panel.locator('iframe.design-frame')).toBeVisible();
      await expectNoEditing(panel);

      // One row each: the name with Share and ⋯, and ‹ 1 / 2 › (G16).
      const dock = panel.getByRole('toolbar', {
        name: 'Design preview controls',
      });
      const pageMenu = dock.getByRole('button', { name: /^Slide 1 of 2/ });
      await expect(pageMenu).toHaveText(/^1 \/ 2/);
      for (const target of [
        panel.getByRole('button', { name: 'Previous slide' }),
        pageMenu,
        next,
      ])
        expect(await height(target)).toBeGreaterThanOrEqual(44);
      expect(await height(dock)).toBeLessThan(60);
      const name = panel.getByRole('textbox', { name: 'Design name' });
      await expect(name).not.toBeEditable();
      const share = panel.getByRole('button', { name: 'Share or export' });
      const more = panel.getByRole('button', { name: 'More design actions' });
      const row = (await name.boundingBox())!;
      for (const action of [share, more]) {
        const box = (await action.boundingBox())!;
        expect(
          Math.abs(box.y + box.height / 2 - (row.y + row.height / 2)),
        ).toBeLessThan(6);
      }
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-panels-design-${width}`);

      expect(await tapPath(page, [next])).toBe(1);
      await expect(
        dock.getByRole('button', { name: /^Slide 2 of 2/ }),
      ).toHaveText(/^2 \/ 2/);
      await expect(next).toBeDisabled();

      // The page menu pages through; adding and deleting pages stays on the
      // computer, as do the inspector's tools in ⋯.
      await dock.getByRole('button', { name: /^Slide 2 of 2/ }).tap();
      const pages = page.getByRole('menu');
      await expect(pages.getByRole('menuitem')).toHaveCount(2);
      await expect(
        pages.getByRole('menuitem', { name: /^Add a / }),
      ).toHaveCount(0);
      await pages.getByRole('menuitem', { name: /^1\. / }).tap();
      await expect(
        dock.getByRole('button', { name: /^Slide 1 of 2/ }),
      ).toBeVisible();
      await more.tap();
      const menu = page.getByRole('menu');
      await expect(
        menu.getByRole('menuitem', { name: 'Delete design…' }),
      ).toBeVisible();
      for (const hidden of [
        'Versions',
        'Inspector',
        'Library',
        'Import document',
        'Search design tools, pages & assets',
      ])
        await expect(
          menu.getByRole('menuitem', { name: hidden, exact: true }),
        ).toHaveCount(0);
      await page.keyboard.press('Escape');

      // Share stays: it is a phone job.
      await share.tap();
      await expect(
        page.getByRole('menuitem', { name: 'Share…', exact: true }),
      ).toBeVisible();
      await page.keyboard.press('Escape');
    });

    test("a code folder's changes open in two taps; only Changes and Files show, read only", async ({
      page,
    }, info) => {
      await openConversation(page, 'a2-code-chat');
      const panel = inspector(page);
      const tabs = panel.getByRole('tablist', { name: 'Developer inspector' });
      expect(
        await tapPath(page, [
          workingOn(page),
          panel.getByRole('tab', { name: /^Changes/ }),
        ]),
      ).toBe(2);
      await expect(
        panel.getByRole('tab', { name: /^Changes/ }),
      ).toHaveAttribute('aria-selected', 'true');
      await expect(tabs.getByRole('tab')).toHaveText([/^Changes/, 'Files']);
      // It points at Files only: Run is not on the phone.
      await expect(panel).toContainText(
        'not a Git repository, so there is no diff to show. Its files are in Files.',
      );
      await screenshot(page, info, `phone-panels-changes-${width}`);

      await tabs.getByRole('tab', { name: 'Files' }).tap();
      await panel
        .getByRole('button', { name: /fixture\.txt/ })
        .first()
        .tap();
      await expect(
        panel
          .getByRole('heading', { name: /fixture\.txt/ })
          .or(panel.getByText('fixture.txt').nth(1)),
      ).toBeVisible();
      await expect(
        panel.getByRole('button', { name: 'Edit file' }),
      ).toHaveCount(0);
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-panels-files-${width}`);
    });

    test('the branch chip, a link to Git, says to open it on the computer', async ({
      page,
    }, info) => {
      test.setTimeout(120_000);
      // The folder becomes a repository while the panel may still be listing it:
      // that one read is refused as out of date, and the panel reads again.
      info.annotations.push({
        type: 'expected-console-error',
        description: JSON.stringify({
          owner: 'phone panels',
          fixture: 'the folder changes under the listing',
          signature:
            'Failed to load resource: the server responded with a status of 409 (Conflict)',
          count: 1,
          upTo: true,
        }),
      });
      await newConversation(page);
      await revealContextControl(page, 'Add resource');
      await page
        .getByRole('button', { name: 'Add resource', exact: true })
        .tap();
      const dialog = page.getByRole('dialog', { name: 'Add resource' });
      await dialog.getByRole('radio', { name: 'Code folder' }).tap();
      await dialog
        .getByRole('combobox', { name: 'Folder setup' })
        .selectOption('draft_folder');
      await dialog
        .getByRole('button', { name: 'Create draft code folder' })
        .tap();
      await expect(dialog).toBeHidden();
      const conversation = new URL(page.url()).pathname.split('/').at(-1)!;
      const binding = (await conversationState(page, conversation)).conversation
        .resource_bindings[0];
      const repository = await page.request.post(
        `/__p4_fixture/resources/${binding.resource_id}/repository`,
        { headers: fixtureHeaders() },
      );
      expect(repository.ok()).toBe(true);
      const panel = inspector(page);
      await expect(panel).toBeVisible();
      await panel.getByRole('button', { name: 'Refresh inspector' }).tap();
      const branch = panel.getByRole('button', {
        name: 'Branch main. Open Git',
      });
      await expect(
        panel
          .getByRole('tablist', { name: 'Developer inspector' })
          .getByRole('tab'),
      ).toHaveText([/^Changes/, 'Files']);

      expect(await tapPath(page, [branch])).toBe(1);
      const notice = panel.getByRole('region', { name: 'Git', exact: true });
      await expect(
        notice.getByRole('heading', { name: 'Open this on your computer' }),
      ).toBeVisible();
      await expect(notice).toContainText(
        'Branches, commits and pushes need a bigger screen.',
      );
      await expect(
        notice.getByRole('link', { name: 'Go to Home' }),
      ).toBeVisible();
      await expect(
        page.getByRole('region', { name: 'Developer repository controls' }),
      ).toHaveCount(0);
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-panels-git-notice-${width}`);

      // Changes is one tap back.
      await panel.getByRole('tab', { name: /^Changes/ }).tap();
      await expect(notice).toBeHidden();
    });

    test('Edit chosen on a tablet ends at phone width, and its sheet says where editing lives', async ({
      page,
    }, info) => {
      await page.setViewportSize({ width: 800, height: 1000 });
      await openConversation(page, 'a2-design-chat');
      const panel = preview(page);
      await openFromHeader(page, panel, /Community Workshop Deck/i);
      // The slide itself: a tablet may list its thumbnails beside it too.
      await expect(panel.locator('iframe.design-frame')).toBeVisible();
      await panel.getByRole('radio', { name: 'Edit' }).tap();
      const sheet = panel.getByRole('complementary', {
        name: 'Design inspector',
      });
      await expect(sheet.getByRole('tab', { name: 'Selection' })).toBeVisible();

      await page.setViewportSize(phone.use.viewport);
      await expectNoEditing(panel);
      await expect(panel).toHaveAttribute('data-mode', 'preview');
      const notice = sheet.getByRole('region', { name: 'Editing a design' });
      await expect(
        notice.getByRole('heading', { name: 'Open this on your computer' }),
      ).toBeVisible();
      await expect(sheet.getByRole('tab', { name: 'Selection' })).toHaveCount(
        0,
      );
      await screenshot(page, info, `phone-panels-edit-notice-${width}`);
      await sheet.getByRole('button', { name: 'Close', exact: true }).tap();
      await expect(sheet).toHaveCount(0);
    });
  });

for (const viewport of [
  { width: 360, height: 640 },
  { width: 390, height: 844 },
])
  test.describe(`Add resource at ${viewport.width}`, () => {
    onPhone({ name: 'phone', use: { ...PHONES[0].use, viewport } });
    const { width } = viewport;

    for (const large of [false, true])
      test(`Add resource: every field and its words can be read above the button, over the keyboard too${large ? ', with large text' : ''}`, async ({
        page,
      }, info) => {
        await newConversation(page);
        if (large) {
          await page.addStyleTag({
            content: ':root { font-size: calc(87.5% * 2) !important }',
          });
          await expect(page.locator('html')).toHaveAttribute(
            'data-large-text',
            '',
          );
        }
        await openAddResource(page);
        const dialog = page.getByRole('dialog', { name: 'Add resource' });
        const kind = (name: string) =>
          dialog.getByRole('radio', { name, exact: true });
        const design = [
          dialog.getByRole('combobox', { name: 'Design type' }),
          dialog.getByRole('combobox', { name: 'Template' }),
          dialog.getByRole('textbox', { name: 'Name (optional)' }),
          dialog.getByRole('textbox', { name: 'Brief (optional)' }),
          dialog.getByText(/^Draft it now: /),
        ];
        const folder = [
          dialog.getByRole('combobox', { name: 'Folder setup' }),
          dialog.getByRole('textbox', { name: 'Name (optional)' }),
          dialog.getByText('Tools follow the conversation’s approval policy.'),
        ];
        const check = async (fields: Locator[], button: string) => {
          const foot = await dialog.locator('.dialog-footer').boundingBox();
          // One row, one button: the header's × is the way out.
          await expect(
            dialog.locator('.dialog-footer').getByRole('button'),
          ).toHaveText([button]);
          for (const field of fields)
            expect(await readable(field), String(field)).toBe(true);
          expect(foot!.y + foot!.height).toBeLessThanOrEqual(
            await visibleHeight(page),
          );
        };
        const size = large ? '-large' : '';
        await kind('Design').tap();
        await screenshot(page, info, `phone-add-design${size}-${width}`);
        await check(design, 'Create Deck');
        await kind('Code folder').tap();
        await check(folder, 'Create draft code folder');
        await kind('Document').tap();
        await expect(
          dialog.locator('.dialog-footer').getByRole('button'),
        ).toHaveText(['Cancel', 'Add']);

        await kind('Design').tap();
        await design[2].tap();
        await openKeyboard(page, 300);
        await check(design, 'Create Deck');
        await design[3].scrollIntoViewIfNeeded();
        await screenshot(page, info, `phone-add-keyboard${size}-${width}`);
        await kind('Code folder').tap();
        await folder[1].tap();
        await expect(page.locator('html')).toHaveAttribute(
          'data-virtual-keyboard',
          '',
        );
        await check(folder, 'Create draft code folder');
        await assertNoOverflow(page);
        // One tap, though the keyboard is open; the field is left first, for
        // many save when they are.
        await folder[1].evaluate((field) =>
          field.addEventListener('blur', () => {
            document.documentElement.dataset.left = String(field.isConnected);
          }),
        );
        await dialog
          .getByRole('button', { name: 'Create draft code folder' })
          .tap();
        await expect(dialog).toBeHidden();
        await expect(page.locator('html')).toHaveAttribute('data-left', 'true');
      });
  });

test.describe('desktop keeps every tool', () => {
  test.use({
    viewport: { width: 1440, height: 900 },
    isMobile: false,
    hasTouch: false,
  });

  test('the design keeps Edit, zoom, size and undo; the code folder keeps Run and Git', async ({
    page,
  }, info) => {
    await seed(page);
    await openConversation(page, 'a2-design-chat');
    const panel = preview(page);
    await openFromHeader(page, panel, /Community Workshop Deck/i);
    await expect(panel.locator('iframe.design-frame')).toBeVisible();
    await expect(panel.getByRole('radio', { name: 'Edit' })).toBeVisible();
    await expect(
      panel.getByRole('combobox', { name: 'Preview zoom' }),
    ).toBeVisible();
    await expect(panel.getByRole('button', { name: /^Size: / })).toBeVisible();
    for (const name of ['Undo', 'Redo'])
      await expect(
        panel.getByRole('button', { name, exact: true }),
      ).toBeVisible();
    // The panel beside the chat is narrow: Versions and the inspector wait in ⋯.
    await panel
      .getByRole('button', { name: 'More design actions', exact: true })
      .click();
    for (const name of ['Versions', 'Inspector', 'Library'])
      await expect(
        page.getByRole('menuitem', { name, exact: true }),
      ).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(
      panel.getByRole('textbox', { name: 'Design name' }),
    ).toBeEditable();
    await panel.getByRole('button', { name: /^Slide 1 of 2/ }).click();
    await expect(
      page.getByRole('menuitem', { name: 'Add a slide after this one' }),
    ).toBeVisible();
    await page.keyboard.press('Escape');
    await screenshot(page, info, 'phone-panels-desktop-design');

    await openConversation(page, 'a2-code-chat');
    const code = inspector(page);
    await openFromHeader(page, code, /Phase 1 workspace/i);
    await expect(
      code
        .getByRole('tablist', { name: 'Developer inspector' })
        .getByRole('tab'),
    ).toHaveText([/^Changes/, 'Files', 'Run', 'Git']);
    await code.getByRole('tab', { name: 'Run' }).click();
    await expect(code.getByText('Open this on your computer')).toHaveCount(0);
    await screenshot(page, info, 'phone-panels-desktop-code');
  });
});
