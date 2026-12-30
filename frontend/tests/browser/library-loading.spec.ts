import type { Locator, Page, Route, TestInfo } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';
import { dismissNotices } from './unified-helpers';

/*
 * The Conversation library and the phone's Chats tab while they load: rows in
 * the list's own shape, then the rows in their place with nothing moving
 * (PR "Library and Chats open fast"). Chats the window already knows from the
 * sidebar show at once instead, while the whole list is read. The reads are
 * held so each state can be seen; nothing leaves the machine.
 */

/**
 * Holds the requests `matches` picks until the returned function lets them
 * go: on to the backend, or answered with `answer`.
 */
async function hold(
  page: Page,
  matches: (url: URL) => boolean,
  answer?: unknown,
): Promise<() => void> {
  let release!: () => void;
  const released = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(
    (url) => matches(url),
    async (route: Route) => {
      await released;
      await (
        answer === undefined
          ? route.continue()
          : route.fulfill({ json: answer })
      ).catch(() => undefined);
    },
  );
  return release;
}
/** Every read of the chats: the sidebar's and the Library's. */
const chatsRead = (url: URL) => url.pathname.endsWith('/api/v1/conversations');
/** The Library's own read: its largest pages, not the sidebar's first. */
const libraryRead = (url: URL) =>
  chatsRead(url) && url.searchParams.get('limit') === '200';

/**
 * The window knows no chat: the sidebar's first read failed. (The app opens only
 * once that read has ended, so holding it would show no list at all.)
 */
async function knowNoChat(page: Page, info: TestInfo): Promise<void> {
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature:
        'Failed to load resource: the server responded with a status of 503 (Service Unavailable)',
      count: 1,
      owner: 'library-loading.spec.ts',
      fixture: 'the sidebar read answered with 503',
    }),
  });
  await page.route(
    (url) => chatsRead(url) && !libraryRead(url),
    (route: Route) =>
      route.fulfill({
        status: 503,
        contentType: 'application/problem+json',
        body: JSON.stringify({
          type: 'about:blank',
          title: 'Unavailable',
          status: 503,
          code: 'dependency_unavailable',
          request_id: '00000000-0000-4000-8000-000000000503',
        }),
      }),
    { times: 1 },
  );
}

/**
 * The window knows the first two chats and that there are more, as with a
 * long list. Which two is the server's order: one that another spec pinned
 * comes before the newest. The sidebar's own next page never comes.
 */
async function knowTwoChats(page: Page): Promise<void> {
  await page.route(
    (url) => chatsRead(url) && !libraryRead(url),
    async (route: Route) => {
      if (new URL(route.request().url()).searchParams.has('cursor')) return;
      const answer = await route.fetch();
      const body = await answer.json();
      await route.fulfill({
        response: answer,
        json: {
          ...body,
          items: body.items.slice(0, 2),
          has_more: true,
          next_cursor: 'stand-in',
        },
      });
    },
  );
}

async function seed(page: Page, info: TestInfo, who: string): Promise<void> {
  for (const title of [
    'Loading spec packing list',
    'Loading spec trip plans',
    'Loading spec budget',
  ])
    expect(
      (
        await page.request.post(
          `/__p3_fixture/named-conversation/${encodeURIComponent(`${title} ${who} ${info.project.name} ${info.retry}`)}`,
          { headers: fixtureHeaders() },
        )
      ).ok(),
    ).toBe(true);
}
/**
 * A sound for Files to list, answered in place of the backend's outputs list
 * so that other specs' media counts stay their own.
 */
const recording = (who: string) => {
  const at = new Date().toISOString().replace(/\.\d+Z$/, 'Z');
  const version = {
    ref: 'loading-spec:00000000-0000-4000-8000-000000000001',
    version: 1,
    role: 'final',
    file_name: `Loading spec ${who}.wav`,
    mime_type: 'audio/wav',
    size: 16_000,
    created_at: at,
  };
  return {
    items: [
      {
        ...version,
        id: '0'.repeat(24),
        conversation_id: 'loading-spec',
        conversation_title: 'Loading spec recordings',
        name: `Loading spec ${who}`,
        kind: 'audio',
        versions: [version],
        version_count: 1,
        working_count: 0,
        updated_at: at,
        tags: [],
      },
    ],
  };
};

/** Light and dark screenshots of what is on screen now. */
async function views(page: Page, info: TestInfo, name: string) {
  await dismissNotices(page);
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

/** The loading rows, shown once a read takes longer than a moment. */
async function loadingRows(page: Page, label: string): Promise<Locator> {
  const loading = page.getByRole('status', { name: label });
  await expect(loading).toHaveAttribute('aria-busy', 'true');
  await expect(loading.locator('.skeleton-row').first()).toBeVisible();
  return loading;
}

const top = async (locator: Locator) => (await locator.boundingBox())!.y;

/** The chats already known show at once; the whole list then arrives around them. */
async function knownThenWhole(
  page: Page,
  info: TestInfo,
  rowClass: string,
  name: string,
): Promise<void> {
  await knowTwoChats(page);
  const release = await hold(page, libraryRead);
  await page.goto('/app-v2/library');
  const library = page.getByRole('region', {
    name: 'Conversation library',
    exact: true,
  });
  const rows = library.locator(rowClass);
  await expect(rows).toHaveCount(2);
  await expect(
    page.getByRole('status', { name: 'Loading all conversations' }),
  ).toHaveCount(0);
  await expect(library.locator('.skeleton-row')).toHaveCount(0);
  // How many there are isn't known yet, so nothing says a number.
  await expect(library.getByText(/\d+ conversations?/)).toHaveCount(0);
  const chats = () =>
    rows.evaluateAll((all) =>
      all.map((row) =>
        (row.closest('a') ?? row.querySelector('a'))?.getAttribute('href'),
      ),
    );
  const places = async () => [await top(rows.first()), await top(rows.nth(1))];
  const known = await chats();
  expect(known).toEqual([
    expect.stringContaining('/conversations/'),
    expect.stringContaining('/conversations/'),
  ]);
  const before = await places();
  await views(page, info, `${name}-known`);

  release();
  await expect(rows.nth(2)).toBeVisible();
  // The same chats, in the same order and the same place.
  expect((await chats()).slice(0, 2)).toEqual(known);
  for (const [n, place] of (await places()).entries())
    expect(Math.abs(place - before[n])).toBeLessThanOrEqual(2);
  await views(page, info, `${name}-known-then-whole`);
}

test('the Conversation library shows rows in its own shape while no chat is known, then its rows in their place', async ({
  page,
}, info) => {
  await seed(page, info, 'desktop');
  await knowNoChat(page, info);
  const release = await hold(page, libraryRead);
  await page.goto('/app-v2/library');
  const loading = await loadingRows(page, 'Loading all conversations');
  await expect(page.getByText('Loading conversations…')).toBeVisible();
  const placeholder = await top(loading.locator('.skeleton-row').first());
  await views(page, info, 'library-loading');

  release();
  const library = page.getByRole('region', {
    name: 'Conversation library',
    exact: true,
  });
  await expect(
    library.getByText(/ conversations · newest first$/),
  ).toBeVisible();
  await expect(loading).toHaveCount(0);
  // The first row takes the first placeholder's place.
  const first = await top(library.locator('.library-row').first());
  expect(Math.abs(first - placeholder)).toBeLessThanOrEqual(2);
  await views(page, info, 'library-loaded');
});

test('the Conversation library shows the chats it knows at once, and the whole list moves nothing', async ({
  page,
}, info) => {
  await seed(page, info, 'desktop known');
  await knownThenWhole(page, info, '.library-row', 'library');
});

for (const phone of PHONES.slice(1))
  test.describe(phone.name, () => {
    onPhone(phone);

    test('Chats shows the chats it knows at once, and the whole list moves nothing', async ({
      page,
    }, info) => {
      await seed(page, info, `${phone.name.replace(' ', '-')} known`);
      await asPairedPhone(page);
      await knownThenWhole(page, info, '.phone-row', 'phone-chats');
    });

    test('Chats and Files show rows in their own shape while they load, then their rows in place', async ({
      page,
    }, info) => {
      const who = phone.name.replace(' ', '-');
      await seed(page, info, who);
      await asPairedPhone(page);
      await knowNoChat(page, info);
      const chats = await hold(page, libraryRead);
      await page.goto('/app-v2/library');
      const loading = await loadingRows(page, 'Loading all conversations');
      const placeholder = await top(loading.locator('.skeleton-row').first());
      await views(page, info, 'phone-chats-loading');

      chats();
      const library = page.getByRole('region', {
        name: 'Conversation library',
        exact: true,
      });
      await expect(library.locator('.phone-row').first()).toBeVisible();
      await expect(loading).toHaveCount(0);
      const first = await top(library.locator('.phone-row').first());
      expect(Math.abs(first - placeholder)).toBeLessThanOrEqual(2);
      await views(page, info, 'phone-chats-loaded');

      const media = await hold(
        page,
        (url) => url.pathname.endsWith('/api/v1/outputs'),
        recording(who),
      );
      await page.getByRole('radio', { name: 'Files' }).click();
      const files = await loadingRows(page, 'Loading files');
      const filePlaceholder = (await files
        .locator('.skeleton-row')
        .first()
        .boundingBox())!;
      await views(page, info, 'phone-files-loading');
      media();
      const firstFile = page
        .getByRole('list', { name: 'Files' })
        .locator('.phone-row')
        .first();
      await expect(firstFile).toBeVisible();
      await expect(files).toHaveCount(0);
      // The first file takes the first placeholder's place, at its height.
      const fileRow = (await firstFile.boundingBox())!;
      expect(Math.abs(fileRow.y - filePlaceholder.y)).toBeLessThanOrEqual(2);
      expect(
        Math.abs(fileRow.height - filePlaceholder.height),
      ).toBeLessThanOrEqual(1);
      await views(page, info, 'phone-files-loaded');
    });
  });
