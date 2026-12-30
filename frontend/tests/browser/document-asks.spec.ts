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

test('Retry pressed before the uploads were read runs once they are, and one that can’t run says so on its row', async ({
  page,
}, info) => {
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature: 'Failed to load resource: net::ERR_CONNECTION_REFUSED',
      count: 3,
      upTo: true,
      owner: 'document-asks',
      fixture: 'page.route refuses the first review of a Retry',
    }),
  });
  const name = `Early notes ${info.project.name} ${info.repeatEachIndex}.${info.retry}.md`;
  await fixture(page, `document-asks/on?name=${encodeURIComponent(name)}`);
  try {
    let answer = () => {};
    const held = new Promise<void>((resolve) => (answer = resolve));
    await page.route('**/api/v1/documents/queue?*', async (route) => {
      await held;
      await route.continue();
    });
    let reviews = 0;
    await page.route('**/api/v1/documents/queue/review', async (route) => {
      reviews += 1;
      if (reviews === 1) await route.abort('connectionrefused');
      else await route.continue();
    });
    await page.goto('/app-v2/?tab=knowledge&view=documents');
    const row = page.getByRole('listitem').filter({ hasText: name });
    const retry = row.getByRole('button', { name: `Retry ${name}` });
    await retry.click();
    await expect(retry).toBeDisabled();
    expect(reviews).toBe(0);
    answer();
    await expect(row.getByRole('alert')).toContainText(
      "It wasn't tried again.",
    );
    expect(reviews).toBe(1);
    await row.scrollIntoViewIfNeeded();
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await assertNoOverflow(page);
      await screenshot(page, info, `document-retry-refused-${appearance}`);
      await accessibility(page, info, `document-retry-refused-${appearance}`);
    }
    await retry.click();
    await expect(
      page.getByRole('region', { name: 'Document processing' }),
    ).toContainText('Reading them sends their content to Far box.');
    expect(reviews).toBe(2);
    expect(await calls(page)).toEqual({ chats: 0, starts: 0 });
  } finally {
    await fixture(page, 'document-asks/off');
  }
});
