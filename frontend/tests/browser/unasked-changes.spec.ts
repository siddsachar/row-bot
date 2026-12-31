import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { asPairedPhone, onPhone, PHONES, smallControls } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import {
  leaveDocument,
  openConversation,
  revealContext,
} from './unified-helpers';

// A chat's update of a memory that changed more than the person said (U92):
// Row-Bot says so at that step and on the memory in Knowledge, and one press
// puts the words back, with Undo.

const CHAT = 'unasked-changes-chat';

async function nell(page: Page, state: 'seeded' | 'taught' | 'removed') {
  const response = await page.request.post(`/__unasked_fixture/${state}`, {
    headers: fixtureHeaders(),
  });
  expect(response.ok(), await response.text()).toBe(true);
}

test.afterEach(async ({ page }) => {
  // The page first: it follows the chat that goes.
  await leaveDocument(page, () => page.goto('about:blank'));
  await nell(page, 'removed');
});

async function putsBack(
  page: Page,
  info: TestInfo,
  device: 'desktop' | 'phone',
  appearance: 'light' | 'dark',
) {
  await nell(page, 'seeded');
  await page.emulateMedia({ colorScheme: appearance });
  if (device === 'desktop')
    await page.setViewportSize({ width: 1280, height: 800 });
  await openConversation(page, CHAT);
  const card = page.getByRole('group', { name: 'Updated memory: Nell Harker' });
  await expect(card).toContainText(
    'Changed: Lives in Leeds, now Lives in London',
  );
  await expect(card).toContainText('Left out: Is allergic to penicillin');
  await assertNoOverflow(page);
  await screenshot(page, info, `chat-${device}-${appearance}`);
  await accessibility(page, info, `unasked-chat-${device}-${appearance}`);

  await card
    .getByRole('button', { name: 'Put it back: Lives in Leeds' })
    .click();
  await expect(card.getByText('Put back: Lives in Leeds.')).toBeVisible();
  await expect(card.getByText(/^Changed:/)).toHaveCount(0);
  await screenshot(page, info, `chat-put-back-${device}-${appearance}`);
  await card.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(card.getByText(/^Changed:/)).toBeVisible();

  await leaveDocument(page, () => page.goto('/app-v2/?tab=knowledge'));
  if (device === 'desktop')
    await page.getByRole('radio', { name: 'List' }).click();
  await page.getByRole('button', { name: /^Nell Harker/ }).click();
  const memory = page.getByRole('dialog', { name: 'Nell Harker' });
  await expect(memory.getByText(/^Changed:/)).toBeVisible();
  await screenshot(page, info, `knowledge-${device}-${appearance}`);
  await memory
    .getByRole('button', { name: 'Keep it too: Is allergic to penicillin' })
    .click();
  await expect(
    memory.getByText(/as a sound engineer\. Is allergic to penicillin\./),
  ).toBeVisible();
  await expect(memory.getByText(/^Left out:/)).toHaveCount(0);
  await expect(
    memory.getByText('Kept: Is allergic to penicillin.'),
  ).toBeVisible();
  await screenshot(page, info, `knowledge-kept-${device}-${appearance}`);
  await assertNoOverflow(page);
  if (device === 'phone') {
    const small = await smallControls(page);
    expect(small.filter((control) => !control.startsWith(': '))).toEqual([]);
  }
}

/** The chat's ⋯ › Forget what Row-Bot learned from this chat… */
async function chooseForget(page: Page, device: 'desktop' | 'phone') {
  await openConversation(page, CHAT);
  if (device === 'phone')
    await page
      .getByRole('button', { name: 'Conversation menu', exact: true })
      .click();
  else
    await (
      await revealContext(page)
    )
      .getByRole('button', { name: 'Conversation actions' })
      .click();
  await page
    .getByRole('menuitem', {
      name: 'Forget what Row-Bot learned from this chat…',
    })
    .click();
}

/**
 * A forget names the memory the chat only added to, and leaves it (U121, U122):
 * alone, there is nothing to forget and the memory opens from its name; beside
 * one the chat taught, only that one goes, and the one it replaced is back.
 */
async function forgetsOnlyItsOwn(
  page: Page,
  info: TestInfo,
  device: 'desktop' | 'phone',
  appearance: 'light' | 'dark',
) {
  await nell(page, 'seeded');
  await page.emulateMedia({ colorScheme: appearance });
  if (device === 'desktop')
    await page.setViewportSize({ width: 1280, height: 800 });
  await chooseForget(page, device);
  const nothing = page.getByRole('dialog', {
    name: 'Nothing was learned only in this chat',
  });
  await expect(nothing).toContainText('1 memory stays');
  await assertNoOverflow(page);
  await screenshot(page, info, `forget-nothing-${device}-${appearance}`);
  await accessibility(page, info, `forget-nothing-${device}-${appearance}`);
  await nothing.getByRole('link', { name: 'Nell Harker' }).click();
  const memory = page.getByRole('dialog', { name: 'Nell Harker' });
  await expect(memory.getByText(/^Changed:/)).toBeVisible();
  await expect(nothing).toHaveCount(0);
  await screenshot(page, info, `forget-opened-${device}-${appearance}`);

  // The page first: it may still follow the chat that is made anew.
  await leaveDocument(page, () => page.goto('about:blank'));
  await nell(page, 'taught');
  await chooseForget(page, device);
  const confirm = page.getByRole('alertdialog', {
    name: 'Forget 1 memory Row-Bot learned from this chat?',
  });
  await expect(
    confirm.getByRole('list', { name: 'Memories to forget' }),
  ).toHaveText("Nell's new studio");
  await expect(
    confirm.getByRole('list', { name: 'Memories that stay' }),
  ).toHaveText(
    'Nell Harker (called “Nell” before; earlier words can be put back)',
  );
  await expect(confirm).toContainText("what replaced it goes: Nell's studio.");
  await assertNoOverflow(page);
  await screenshot(page, info, `forget-${device}-${appearance}`);
  await accessibility(page, info, `forget-${device}-${appearance}`);
  if (device === 'phone') expect(await smallControls(page)).toEqual([]);
  await confirm.getByRole('button', { name: 'Forget 1 memory' }).click();
  await expect(
    page.getByText('Forgot 1 memory from this chat.', { exact: true }),
  ).toBeVisible();
  await screenshot(page, info, `forgot-${device}-${appearance}`);

  await leaveDocument(page, () => page.goto('/app-v2/?tab=knowledge'));
  if (device === 'desktop')
    await page.getByRole('radio', { name: 'List' }).click();
  await expect(
    page.getByRole('button', { name: /^Nell Harker/ }),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: /^Nell's studio/ }),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: /^Nell's new studio/ }),
  ).toHaveCount(0);
}

for (const appearance of ['light', 'dark'] as const) {
  test(`what an update changed unasked is put back (${appearance})`, async ({
    page,
  }, info) => {
    await putsBack(page, info, 'desktop', appearance);
  });

  test(`a forget names what stays and takes only its own (${appearance})`, async ({
    page,
  }, info) => {
    await forgetsOnlyItsOwn(page, info, 'desktop', appearance);
  });
}

test.describe('on a phone', () => {
  onPhone(PHONES[1]);
  for (const appearance of ['light', 'dark'] as const) {
    test(`what an update changed unasked is put back (${appearance})`, async ({
      page,
    }, info) => {
      await asPairedPhone(page);
      await putsBack(page, info, 'phone', appearance);
    });

    test(`a forget names what stays and takes only its own (${appearance})`, async ({
      page,
    }, info) => {
      await asPairedPhone(page);
      await forgetsOnlyItsOwn(page, info, 'phone', appearance);
    });
  }
});
