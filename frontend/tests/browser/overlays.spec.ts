import type { Locator, Page } from '@playwright/test';
import {
  test,
  expect,
  accessibility,
  assertNoOverflow,
  screenshot,
  writeEvidence,
} from './evidence';
import {
  assertConversationMarker,
  openFixture,
  stableConversationMarker,
  type FixtureWindow,
} from './fixture';
import { commandsDialog, openCommands } from './unified-helpers';

test('workspace command shortcut focuses search and ignores IME composition', async ({
  page,
}, testInfo) => {
  await openFixture(page);
  await stableConversationMarker(page);
  await page.evaluate(() =>
    window.dispatchEvent(
      new KeyboardEvent('keydown', {
        key: 'k',
        ctrlKey: true,
        isComposing: true,
        bubbles: true,
      }),
    ),
  );
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await page.keyboard.press('Control+k');
  // A phone opens its Search (D15).
  const { dialog: commands, field: search } = commandsDialog(page);
  await expect(commands).toBeVisible();
  await expect(search).toBeFocused();
  // Preferences moved from a header dialog to the unified settings route.
  await search.fill('preferences');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/app-v2\/settings\/preferences/);
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(
    page.getByRole('heading', { name: 'Preferences', exact: true }),
  ).toBeVisible();
  await assertConversationMarker(page);
  await screenshot(page, testInfo, 'command-to-preferences');
});

test('workspace commands dialog traps focus, locks background scroll and restores its opener', async ({
  page,
}, testInfo) => {
  await openFixture(page);
  await stableConversationMarker(page);
  // A phone chat opens Search by its shortcut; focus returns to the
  // composer.
  const { dialog, opener } = await openCommands(page);
  await expect(dialog).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(1);
  for (let index = 0; index < 30; index += 1) {
    await page.keyboard.press(index % 2 ? 'Shift+Tab' : 'Tab');
    expect(
      await dialog.evaluate((element) =>
        element.contains(document.activeElement),
      ),
    ).toBe(true);
  }
  expect(
    await page.evaluate(() => getComputedStyle(document.body).overflow),
  ).toBe('hidden');
  await accessibility(page, testInfo, 'commands-focus-axe');
  await assertNoOverflow(page);
  await screenshot(page, testInfo, 'commands-focus-scope');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(opener).toBeFocused();
  await assertConversationMarker(page);
  expect(
    await page.evaluate(() => getComputedStyle(document.body).overflow),
  ).not.toBe('hidden');
});

test('confirmation suspension preserves form draft and Cancel never confirms', async ({
  page,
}, testInfo) => {
  // Reset layout now resets immediately with a notice, so the suspension
  // contract is exercised on the shared task dialog with a confirmation.
  await page.goto('/app-v2/primitives?fixture=normal');
  await page.getByRole('button', { name: 'Open dialog', exact: true }).click();
  const task = page.getByRole('dialog', { name: 'Sample dialog', exact: true });
  const draft = task.getByRole('textbox', {
    name: 'Example name',
    exact: true,
  });
  await draft.fill('Suspended local draft');
  const before = await page.evaluate(() => ({ ...localStorage }));
  const discard = page.getByRole('button', {
    name: 'Discard example',
    exact: true,
  });
  await discard.click();
  const confirmation = page.getByRole('alertdialog', {
    name: 'Discard this example?',
    exact: true,
  });
  await expect(confirmation).toBeVisible();
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await expect(page.getByRole('alertdialog')).toHaveCount(1);
  await expect(
    confirmation.getByRole('button', { name: 'Cancel', exact: true }),
  ).toBeFocused();
  await screenshot(page, testInfo, 'confirmation-cancel-default');
  await accessibility(page, testInfo, 'confirmation-axe');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  await expect(task).toBeVisible();
  await expect(draft).toHaveValue('Suspended local draft');
  await expect(discard).toBeFocused();
  expect(await page.evaluate(() => ({ ...localStorage }))).toEqual(before);
  await discard.click();
  await expect(confirmation).toBeVisible();
  await page.mouse.click(2, 2);
  await expect(page.getByRole('alertdialog')).toHaveCount(0);
  await expect(task).toBeVisible();
  await expect(draft).toHaveValue('Suspended local draft');
  await expect(
    page.getByText('Example discarded', { exact: true }),
  ).toHaveCount(0);
  expect(await page.evaluate(() => ({ ...localStorage }))).toEqual(before);
  expect(
    await page.evaluate(
      () =>
        (window as FixtureWindow).__ROW_BOT_FIXTURE__.transport.counters
          .commands,
    ),
  ).toBe(0);
  await writeEvidence(testInfo, 'cancel-keeps-task-and-form', {
    unchangedStorage: true,
    retainedDraft: 'Suspended local draft',
    commands: 0,
  });
});

test('settings aliases route to retained unified settings', async ({
  page,
}, testInfo) => {
  await page.goto('/app-v2/settings/preferences?fixture=normal');
  const sections = page.getByRole('navigation', {
    name: 'Settings sections',
    exact: true,
  });
  // Accounts are apps: the Google account row opens Google's app page. A
  // phone finds it with the header's Search (D7: no second search field).
  if (page.viewportSize()!.width < 768) {
    await page.getByRole('button', { name: 'Search', exact: true }).click();
    const search = page.getByRole('dialog', { name: 'Search' });
    await search
      .getByRole('searchbox', { name: 'Search chats, files and settings' })
      .fill('gmail');
    await search
      .getByRole('group', { name: 'Settings' })
      .getByRole('option', { name: /^Connect Google/ })
      .click();
  } else {
    await page
      .getByRole('searchbox', { name: 'Find a setting', exact: true })
      .fill('gmail');
    await sections
      .getByRole('list', { name: 'Matching settings', exact: true })
      .getByRole('link', { name: 'Google account', exact: true })
      .click();
  }
  await expect(page).toHaveURL(/\/app-v2\/settings\/apps\/google$/);
  // A phone's page has its way back to the list of pages (D6); a tablet's
  // compact Settings name the current page in the section picker.
  if (page.viewportSize()!.width < 768)
    await expect(
      page.getByRole('link', { name: 'Back to Settings', exact: true }),
    ).toBeVisible();
  else if (page.viewportSize()!.width < 900)
    await expect(
      page.getByRole('combobox', { name: 'Settings section', exact: true }),
    ).toHaveValue('apps');
  else
    await expect(
      sections.getByRole('link', { name: 'Apps', exact: true }),
    ).toHaveAttribute('aria-current', 'page');
  // The client's mock data has no apps; the route and its section are what this checks.
  // A phone names the page once, in its header row (D7).
  await expect(
    page.getByRole('heading', {
      name: 'Apps',
      exact: true,
      level: page.viewportSize()!.width < 768 ? 1 : 2,
    }),
  ).toBeVisible();
  await assertNoOverflow(page);
  await screenshot(page, testInfo, 'accounts-setting-retained');
});

// A desktop window whose bridge is lost: every call answers that its proof
// lapsed, so the window keeps binding again in the background.
const lostBridge = () => {
  if (window !== window.top) return;
  Object.assign(window, {
    __ROW_BOT_NATIVE_CLIENT__: {
      dispatch: async () => ({
        status: 'unavailable',
        reason: 'native_proof_required',
      }),
    },
  });
};
// Something the person asked for that needs the desktop bridge.
const chooseFolder = (page: import('@playwright/test').Page) =>
  page.evaluate(() => {
    void (window as FixtureWindow).__ROW_BOT_FIXTURE__.platform.selectFolder(
      undefined,
      {
        intentId: '11111111-1111-4111-8111-111111111111',
        intent: 'workspace',
        conversationId: 'conversation-a',
        destination: 'workspace',
      },
    );
  });

test('a reload or refocus binds the desktop bridge again without the reconnecting pill (B406)', async ({
  page,
}, testInfo) => {
  await page.addInitScript(lostBridge);
  await page.goto('/app-v2/?fixture=normal');
  await page.waitForFunction(
    () => !!(window as FixtureWindow).__ROW_BOT_FIXTURE__,
  );
  const status = page.locator('.desktop-reconnecting');
  const pill = page.getByText('Desktop features are reconnecting…', {
    exact: true,
  });
  // Binding again in the background never shows the pill, however long it
  // takes: after loading, after a reload, and on refocus.
  await page.waitForTimeout(3000);
  await expect(status).toBeEmpty();
  await page.reload();
  await page.waitForFunction(
    () => !!(window as FixtureWindow).__ROW_BOT_FIXTURE__,
  );
  await page.evaluate(() => {
    window.dispatchEvent(new Event('blur'));
    window.dispatchEvent(new Event('focus'));
    document.dispatchEvent(new Event('visibilitychange'));
  });
  await page.waitForTimeout(3000);
  await expect(status).toBeEmpty();
  await expect(pill).toHaveCount(0);
  await screenshot(page, testInfo, 'desktop-reload-no-pill');
  // The person's own action waits on the bridge, and says so after a moment.
  await chooseFolder(page);
  await expect(pill).toBeVisible();
  await writeEvidence(testInfo, 'desktop-reload-no-pill', {
    pillAfterReload: false,
    pillWhileThePersonWaits: true,
  });
});

test('the desktop reconnecting pill never covers a floating notice (B231)', async ({
  page,
}, testInfo) => {
  await page.addInitScript(lostBridge);
  await page.goto('/app-v2/primitives?fixture=normal');
  await page.waitForFunction(
    () => !!(window as FixtureWindow).__ROW_BOT_FIXTURE__,
  );
  const pill = page.getByText('Desktop features are reconnecting…', {
    exact: true,
  });
  // Only something the person asked for, waiting on the bridge, shows it.
  await chooseFolder(page);
  await expect(pill).toBeVisible();
  await page.getByRole('button', { name: 'Show toast', exact: true }).click();
  const notice = page
    .locator('.toast')
    .filter({ hasText: 'Your example preference is saved' });
  await expect(notice).toBeVisible();
  await notice.evaluate((element) =>
    Promise.all(element.getAnimations().map((motion) => motion.finished)),
  );
  const above = (await pill.boundingBox())!;
  const below = (await notice.boundingBox())!;
  expect(above.y + above.height).toBeLessThanOrEqual(below.y);
  // Notices sit at the bottom centre, never over the page's header.
  const viewport = page.viewportSize()!;
  expect(below.y + below.height).toBeGreaterThan(viewport.height * 0.75);
  expect(
    Math.abs(below.x + below.width / 2 - viewport.width / 2),
  ).toBeLessThanOrEqual(12);
  await assertNoOverflow(page);
  await screenshot(page, testInfo, 'desktop-reconnecting-above-notice');
  await writeEvidence(testInfo, 'desktop-reconnecting-above-notice', {
    pillBottom: above.y + above.height,
    noticeTop: below.y,
  });
});

/** The windows a button opens, and what takes the focus inside. */
const WINDOWS = [
  {
    opener: 'Open dialog',
    role: 'dialog',
    name: 'Sample dialog',
    first: 'Close dialog',
  },
  {
    opener: 'Open sheet',
    role: 'dialog',
    name: 'Sample sheet',
    first: 'Close dialog',
  },
  {
    opener: 'Open alert dialog',
    role: 'alertdialog',
    name: 'Confirm sample action?',
    first: 'Cancel',
  },
] as const;

async function openGallery(page: Page): Promise<Locator> {
  await page.goto('/app-v2/primitives?fixture=normal');
  const textBox = page.getByRole('textbox', { name: 'Find a command' });
  await expect(textBox).toBeVisible();
  return textBox;
}

/** Whether a keyboard's focus ring is drawn on it. */
const ring = (locator: Locator) =>
  locator.evaluate((element) => {
    const { outlineStyle, outlineWidth } = getComputedStyle(element);
    return (
      element.matches(':focus-visible') &&
      outlineStyle !== 'none' &&
      parseFloat(outlineWidth) > 0
    );
  });

test('a window opened with a press draws no focus ring, and closing it goes back to its button', async ({
  page,
}, testInfo) => {
  const textBox = await openGallery(page);
  const press = (locator: Locator) =>
    testInfo.project.use.hasTouch ? locator.tap() : locator.click();
  for (const { opener, role, name, first } of WINDOWS)
    for (const from of ['nothing', 'a text box']) {
      await test.step(`${opener}, from ${from}`, async () => {
        await textBox.focus();
        if (from === 'nothing') await textBox.blur();
        const button = page.getByRole('button', { name: opener, exact: true });
        await press(button);
        const shown = page.getByRole(role, { name, exact: true });
        const inside = shown.getByRole('button', { name: first, exact: true });
        await expect(inside).toBeFocused();
        expect(await ring(inside)).toBe(false);
        await press(inside);
        await expect(shown).toHaveCount(0);
        await expect(button).toBeFocused();
        expect(await ring(button)).toBe(false);
      });
    }
});

test('by keyboard the focus ring shows on the button, in its window and back again, also after a press', async ({
  page,
}) => {
  await openGallery(page);
  for (const { opener, role, name, first } of WINDOWS)
    await test.step(opener, async () => {
      const button = page.getByRole('button', { name: opener, exact: true });
      const shown = page.getByRole(role, { name, exact: true });
      const inside = shown.getByRole('button', { name: first, exact: true });
      // A press first: the keyboard's ring comes back after it.
      await button.click();
      await inside.click();
      await expect(button).toBeFocused();
      await page.keyboard.press('Shift+Tab');
      await page.keyboard.press('Tab');
      await expect(button).toBeFocused();
      expect(await ring(button)).toBe(true);
      await page.keyboard.press('Enter');
      await expect(inside).toBeFocused();
      expect(await ring(inside)).toBe(true);
      await page.keyboard.press('Escape');
      await expect(shown).toHaveCount(0);
      await expect(button).toBeFocused();
      expect(await ring(button)).toBe(true);
    });
});
