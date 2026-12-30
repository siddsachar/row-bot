import type { Page } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { fixtureHeaders } from './surface-helpers';

// A model on another computer reads the documents now: whichever way one is
// read again, its question comes first, and nothing is sent before the answer.

async function fixture(page: Page, path: string) {
  const response = await page.request.post(`/__p4_fixture/${path}`, {
    headers: fixtureHeaders(),
  });
  expect(response.ok(), await response.text()).toBe(true);
  return response.json();
}

async function calls(page: Page) {
  const response = await page.request.get('/__p4_fixture/document-processing', {
    headers: fixtureHeaders(),
  });
  const { chats, starts } = await response.json();
  return { chats, starts };
}

test('Retry on a document names the model on another computer, and Home says it waits', async ({
  page,
}, info) => {
  const name = `Shed notes ${info.project.name} ${info.repeatEachIndex}.${info.retry}.md`;
  const { batch_id } = await fixture(
    page,
    `document-asks/on?name=${encodeURIComponent(name)}`,
  );
  try {
    await page.goto('/app-v2/?tab=knowledge&view=documents');
    await page
      .getByRole('button', { name: `Retry ${name}`, exact: true })
      .click();
    const question = page.getByRole('region', { name: 'Document processing' });
    await expect(question).toContainText(
      'Reading them sends their content to Far box.',
    );
    await expect(question).toBeInViewport();
    const words = 'Waits for you: reading sends it to Far box';
    await expect(page.getByText(words)).toBeVisible();
    await expect(page.getByText('Trying again.')).toHaveCount(0);
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await assertNoOverflow(page);
      await screenshot(page, info, `document-asks-${appearance}`);
      await accessibility(page, info, `document-asks-${appearance}`);
    }

    // Left there, Home says so under Needs you and leads back to it.
    await page.goto('/app-v2/?tab=overview');
    const need = page
      .getByRole('list', { name: 'Needs you' })
      .getByRole('listitem')
      .filter({ hasText: `${name} waits for you` });
    await expect(need).toContainText('Reading it sends its text to Far box.');
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await screenshot(page, info, `document-asks-home-${appearance}`);
    }
    expect(await calls(page)).toEqual({ chats: 0, starts: 0 });
    await need
      .getByRole('button', { name: `Open ${name} waits for you` })
      .click();
    await page.getByText(words).scrollIntoViewIfNeeded();
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await screenshot(page, info, `document-asks-row-${appearance}`);
    }

    await page
      .getByRole('button', { name: `Start reading ${name}`, exact: true })
      .click();
    await expect(question).toContainText('Far box');
    expect(await calls(page)).toEqual({ chats: 0, starts: 0 });
    await question
      .getByRole('button', { name: 'Start reading', exact: true })
      .click();
    await expect.poll(() => calls(page)).toEqual({ chats: 0, starts: 1 });
    const { jobs, chats } = await fixture(
      page,
      `document-processing/${batch_id}/run`,
    );
    expect(jobs).toEqual(['completed']);
    expect(chats).toBeGreaterThan(0);
  } finally {
    await fixture(page, 'document-asks/off');
  }
});
