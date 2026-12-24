import type { Locator, Page, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';
import { composer, newConversation } from './unified-helpers';

/*
 * N12-B · Computer use, rebuilt. The real computer tool, service, routes,
 * the chat's step and the approval and question cards run against a fake
 * desktop behind a fake Cua Driver: Edge on HomeCover's site. Nothing touches
 * this computer's screen. Every state at desktop and phone, light and dark.
 */

const PHONE = { width: 390, height: 844 };
const DESKTOP = { width: 1280, height: 900 };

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

async function everywhere(
  page: Page,
  info: TestInfo,
  name: string,
  settle: () => Promise<void> = async () => {},
) {
  await expect(settle).toPass();
  await views(page, info, name);
  await page.setViewportSize(PHONE);
  await expect(settle).toPass();
  await views(page, info, `${name}-phone`);
  await page.setViewportSize(DESKTOP);
}

async function post(page: Page, path: string, data: object = {}) {
  const response = await page.request.post(path, {
    headers: fixtureHeaders(),
    data,
  });
  expect(response.ok()).toBe(true);
}

async function send(page: Page, text: string) {
  await composer(page).fill(text);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
}

function transcript(page: Page) {
  return page.getByRole('log', { name: 'Conversation' });
}

/**
 * The turn's newest activity line, which says what the computer step is
 * doing; the steps it finished sit above it, under the words before them.
 */
function activity(page: Page) {
  return transcript(page)
    .getByRole('group', { name: /^(Tool )?[Aa]ctivity$/ })
    .locator('.activity-summary-text')
    .last();
}

test.beforeEach(async ({ page }) => post(page, '/__n12b_fixture/reset'));
// Other specs see computer use as it was: not set up (S3's screen recording reply needs that).
test.afterEach(async ({ page }) => post(page, '/__n12b_fixture/restore'));

test('a turn using Edge asks once, works live in the chat, then asks before paying', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  const conversation = await newConversation(page);
  await send(page, 'n12b claim fixture');

  const firstUse = page.getByRole('complementary', {
    name: 'Approval required: Let Row-Bot use Microsoft Edge in this chat?',
  });
  await expect(firstUse).toContainText(
    'Row-Bot will use Microsoft Edge with your mouse and keyboard while you watch.',
  );
  await expect(activity(page)).toHaveText('Waiting for your OK');
  await everywhere(page, info, 'computer-first-use', async () => {
    await firstUse.scrollIntoViewIfNeeded();
    await expect(
      firstUse.getByRole('button', { name: 'Approve', exact: true }),
    ).toBeEnabled();
  });
  await firstUse.getByRole('button', { name: 'Approve', exact: true }).click();

  const step = transcript(page).getByRole('region', {
    name: 'Using Microsoft Edge',
  });
  await expect(step).toContainText('Using Microsoft Edge');
  await expect(step).toContainText('HomeCover – Make a claim');
  await expect(step.getByRole('status')).toContainText('Clicked "Leak"');
  await expect(activity(page)).toHaveText('Using Microsoft Edge');
  await expect(
    step.getByRole('img', {
      name: 'The Microsoft Edge window Row-Bot is using',
    }),
  ).toBeVisible();
  await expect(step).toContainText(
    'Press Esc on the computer to stop it at once.',
  );
  await everywhere(page, info, 'computer-step-working', () =>
    step.scrollIntoViewIfNeeded(),
  );

  await post(page, '/__n12b_fixture/release', {
    conversation_id: conversation,
  });
  const pay = page.getByRole('complementary', {
    name: 'Approval required: Pay in Microsoft Edge?',
  });
  await expect(pay).toContainText(
    'Row-Bot will click "Confirm and pay £60" in Microsoft Edge',
  );
  await expect(
    pay.getByRole('img', {
      name: 'The Microsoft Edge window, with where Row-Bot will act',
    }),
  ).toBeVisible();
  await expect(step.getByRole('status')).toContainText('Waiting for your OK');
  await expect(activity(page)).toHaveText('Waiting for your OK');
  await everywhere(page, info, 'computer-pay-approval', () =>
    pay.scrollIntoViewIfNeeded(),
  );
  await pay.getByRole('button', { name: 'Approve', exact: true }).click();
  await expect(
    transcript(page).getByText(/Booked: a plumber comes on Tuesday/),
  ).toBeVisible();
});

test('using the computer yourself pauses Row-Bot, which goes on by itself once you stop', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  const conversation = await newConversation(page);
  await send(page, 'n12b keeps going fixture');

  const step = transcript(page).getByRole('region', {
    name: 'Using Microsoft Edge',
  });
  await expect(step.getByRole('status')).toContainText(
    'Paused while you use it',
  );
  await expect(activity(page)).toHaveText('Paused while you use the computer');
  // No "Carry on?": nothing in the chat waits on the person.
  await expect(
    page.getByRole('complementary', { name: 'Row-Bot has a question' }),
  ).toHaveCount(0);
  await everywhere(page, info, 'computer-paused', () =>
    step.scrollIntoViewIfNeeded(),
  );

  await post(page, '/__n12b_fixture/release', {
    conversation_id: conversation,
  });
  await expect(
    transcript(page).getByText(/Your claim form is open/),
  ).toBeVisible();

  // Once it went on, the step it took after the pause says so (R24).
  const trace = transcript(page)
    .getByRole('group', { name: 'Tool activity' })
    .last();
  await trace.locator('summary.activity-summary').click();
  const paused = trace.getByText(
    // The pause in your words; this step did nothing after it, and the model's words about that stay out.
    /^Paused \d+ s while you used the computer$/,
  );
  await expect(paused).toHaveCount(1);
  await everywhere(page, info, 'computer-paused-after', () =>
    paused.scrollIntoViewIfNeeded(),
  );
});

test('when computer use isn’t set up, the chat shows its setup steps right there', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await send(page, 'n12b not set up fixture');

  // Setup is the person's to finish, so its own steps sit in the chat (CU-MAC-GRANTS), not a link away.
  const step = transcript(page).locator('.computer-step[data-setup]');
  const problem = step.getByRole('alert');
  await expect(problem).toContainText("Computer use isn't set up yet.");
  await expect(problem).toContainText(
    'Only you can do these steps, here or in Settings › System.',
  );
  await expect(
    step.getByRole('list', { name: 'Set up computer use' }),
  ).toBeVisible();
  await everywhere(page, info, 'computer-not-set-up', () =>
    step.scrollIntoViewIfNeeded(),
  );
});

test('Settings › Browser and computer use, with computer use on', async ({
  page,
}, info) => {
  await post(page, '/__n12b_fixture/settings');
  await page.setViewportSize(DESKTOP);
  await page.goto('/app-v2/settings/system');
  const item = page.locator('[data-setting-anchor="browser-computer-use"]');
  await item.getByRole('button', { name: 'Set up…' }).click();
  const dialog = page.getByRole('dialog', { name: 'Browser and computer use' });
  await expect(dialog).toContainText(
    'Computer use works in apps on this computer, with your mouse and keyboard, while you watch.',
  );
  // Set up and ready: the switch and a test, with no steps left to show.
  await expect(
    dialog.getByRole('switch', { name: 'Computer use' }),
  ).toBeChecked();
  await expect(
    dialog.getByRole('list', { name: 'Set up computer use' }),
  ).toHaveCount(0);
  await everywhere(page, info, 'settings-computer-use', () =>
    dialog
      .getByRole('button', { name: 'Test with Calculator' })
      .scrollIntoViewIfNeeded(),
  );
});

test('after an update, Settings asks to install the new Cua Driver, with its telemetry off', async ({
  page,
}, info) => {
  await post(page, '/__n12b_fixture/settings?ready=version_mismatch');
  await page.setViewportSize(DESKTOP);
  await page.goto('/app-v2/settings/system');
  const item = page.locator('[data-setting-anchor="browser-computer-use"]');
  await item.getByRole('button', { name: 'Set up…' }).click();
  const dialog = page.getByRole('dialog', { name: 'Browser and computer use' });
  const steps = dialog.getByRole('list', { name: 'Set up computer use' });
  // No notice to accept (S12): what changed, then the one line beside Install.
  await expect(steps).toContainText(
    'Row-Bot now uses a newer Cua Driver. Install it to carry on.',
  );
  await expect(steps).toContainText(
    'Row-Bot runs it with its telemetry and update check off',
  );
  await expect(steps).not.toContainText(/notice/i);
  await expect(
    steps.getByRole('button', { name: 'Install Cua Driver' }),
  ).toBeVisible();
  await everywhere(page, info, 'settings-computer-use-install', () =>
    steps
      .getByRole('button', { name: 'Install Cua Driver' })
      .scrollIntoViewIfNeeded(),
  );
});

test('a Mac permission asks on its own row, and what it says sits under the row', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await send(page, 'n12b not set up fixture');
  const card = transcript(page).locator('.computer-step[data-setup]');
  await expect(card).toBeVisible();
  await post(page, '/__n12b_fixture/mac-permissions');
  await page.reload();
  await asksRowByRow(page, info, card, 'computer-mac-permissions-chat');

  await post(page, '/__n12b_fixture/mac-permissions');
  await page.goto('/app-v2/settings/system');
  await page
    .locator('[data-setting-anchor="browser-computer-use"]')
    .getByRole('button', { name: 'Set up…' })
    .click();
  const dialog = page.getByRole('dialog', { name: 'Browser and computer use' });
  // The sites above load after the dialog opens and push the rows down.
  await expect(
    dialog.getByRole('button', { name: 'Sign out of all…' }),
  ).toBeVisible();
  await asksRowByRow(page, info, dialog, 'computer-mac-permissions-settings');
});

test('a Mac with both permissions on always shows the next step', async ({
  page,
}, info) => {
  await page.setViewportSize(DESKTOP);
  await newConversation(page);
  await send(page, 'n12b not set up fixture');
  const card = transcript(page).locator('.computer-step[data-setup]');
  await expect(card).toBeVisible();
  for (const [on, label] of [
    ['restart', 'Restart Row-Bot to finish'],
    ['check', 'Check setup'],
  ] as const) {
    await post(page, `/__n12b_fixture/mac-permissions?on=${on}`);
    await page.reload();
    const next = card.getByRole('button', { name: label });
    await expect(next).toBeVisible();
    await expect(card.getByRole('button', { name: /^Allow/ })).toHaveCount(0);
    await everywhere(page, info, `computer-mac-both-on-${on}`, () =>
      next.scrollIntoViewIfNeeded(),
    );
  }
});

async function asksRowByRow(
  page: Page,
  info: TestInfo,
  place: Locator,
  name: string,
) {
  const rows = place
    .getByRole('list', { name: 'macOS permissions' })
    .getByRole('listitem');
  await expect(rows).toHaveCount(2);
  for (const [row, permission] of [
    [rows.nth(0), 'Accessibility'],
    [rows.nth(1), 'Screen Recording'],
  ] as const) {
    const allow = row.getByRole('button', { name: `Allow ${permission}` });
    await allow.click();
    await expect(row.getByRole('status')).toContainText('Press Allow again');
    // Denied: still there to ask again, which also opens the permission's settings.
    await allow.click();
    await expect(row.getByRole('status')).toContainText(
      `Opened macOS ${permission} settings.`,
    );
  }
  const settle = async () => {
    await rows.nth(1).scrollIntoViewIfNeeded();
    for (const row of await rows.all()) {
      const words = (await row.locator('.mac-permission-words').boundingBox())!;
      const said = (await row.getByRole('status').boundingBox())!;
      expect(words.width).toBeGreaterThan(120);
      expect(words.height).toBeLessThan(90);
      expect(said.y).toBeGreaterThanOrEqual(words.y + words.height);
      // What it says has room: it sizes to its words, two lines at most.
      expect(said.width).toBeGreaterThan(120);
      expect(said.height).toBeLessThan(60);
    }
  };
  await everywhere(page, info, name, settle);
}
