import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { openSeedConversation } from './surface-helpers';

/*
 * V17 · A key pasted into a chat never reaches its history, memory or the
 * model: the person's message keeps a "key removed" chip and a quiet line under it
 * says which key it was, with where it goes. A synthetic key; the model is the
 * fixture's script.
 */

const PHONE = { width: 390, height: 844 };
const KEY = `sk-or-v1-${'0123456789abcdef'.repeat(4)}`;

async function views(page: Page, info: TestInfo, name: string) {
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}-${appearance}`);
  }
  await accessibility(page, info, name);
  await page.emulateMedia({ colorScheme: 'light' });
}

test('a pasted key is kept out of the chat, and the chat says where it goes', async ({
  page,
}, info) => {
  await openSeedConversation(page);
  await page
    .getByRole('textbox', { name: 'Message', exact: true })
    .fill(`My OpenRouter key is ${KEY} kept out fixture`);
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const message = page
    .getByRole('article', { name: 'You message' })
    .filter({ hasText: 'kept out fixture' })
    .last();
  // A quiet chip where the key was; the line under the message says the rest.
  await expect(message).toContainText(
    'My OpenRouter key is OpenRouter key removed kept out fixture',
  );
  await expect(
    message.getByTitle('Row-Bot kept it out of this chat'),
  ).toHaveText('OpenRouter key removed');
  const chip = message.getByText('OpenRouter key kept out of this chat');
  await expect(chip).toBeVisible();
  await expect(
    message.getByRole('link', { name: 'Add it in Settings' }),
  ).toHaveAttribute('href', /\/settings\/models\?provider=openrouter$/);
  await expect(
    page.getByText(/Thanks: add it in Settings and I.ll use it\./),
  ).toBeVisible();
  await expect(page.getByText(KEY)).toHaveCount(0);
  await message.scrollIntoViewIfNeeded();
  await views(page, info, 'pasted-key');
  await page.setViewportSize(PHONE);
  await message.scrollIntoViewIfNeeded();
  await views(page, info, 'pasted-key-phone');
});
