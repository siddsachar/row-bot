import type { Locator, Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import {
  DREAM_RUNS,
  dreams,
  memoryChanges,
} from './knowledge-activity-helpers';
import {
  asPairedPhone,
  onPhone,
  PHONES,
  smallControls,
  tapPath,
} from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';

// Knowledge on a phone (B4, 5.6 E1): Home's Knowledge row, or Settings ›
// Memory & documents, opens a searchable list with icon type chips; a
// tap opens a memory in a sheet, whose Edit opens the editor; the bin deletes
// it. Review holds the clean-up suggestions; Import and Activity (with Dream
// Cycle) are in the ⋯ menu. The graph (E2) is one tap from the list; its
// numbers are in Activity (D1). Earlier specs in the same backend save
// memories too, so nothing here counts them all.

/** Six memories of five kinds, saved afresh ("seeded") or taken away. */
async function memories(page: Page, state: 'seeded' | 'removed') {
  const response = await page.request.post(
    `/__phone_b4_fixture/memories/${state}`,
    { headers: fixtureHeaders() },
  );
  expect(response.ok(), await response.text()).toBe(true);
}

/** One memory learned in this project ("none" takes it away). */
async function learned(page: Page, project: string) {
  const response = await page.request.post(
    `/__phone_e1_fixture/learned/${project}`,
    { headers: fixtureHeaders() },
  );
  expect(response.ok(), await response.text()).toBe(true);
}

/** Scope while everything shows. */
const scopeAll = /^Scope: (All memories|Everything)$/;

const list = (page: Page) => page.getByRole('list', { name: 'Memories' });
const row = (page: Page, subject: string) =>
  list(page).getByRole('button', { name: new RegExp(`^${subject}`) });

/** Home › Settings › Memory & documents › Your memories and documents, counted. */
async function openFromSettings(page: Page): Promise<number> {
  await page.goto('/app-v2/');
  return tapPath(page, [
    page.getByRole('navigation', { name: 'Main' }).getByRole('link', {
      name: 'Settings',
    }),
    page.getByRole('link', { name: 'Memory & documents' }),
    page.getByRole('link', { name: 'Your memories and documents' }),
  ]);
}

/**
 * Garden club, a project with two memories of its own: its id. "unreadable"
 * adds a document's memory while the server can't read which projects
 * documents are in, so it leaves that memory out.
 */
async function gardenClub(
  page: Page,
  state: 'seeded' | 'unreadable' | 'removed',
): Promise<string> {
  const response = await page.request.post(
    `/__kb2_fixture/knowledge/${state}`,
    { headers: fixtureHeaders() },
  );
  expect(response.ok(), await response.text()).toBe(true);
  return (await response.json()).project_id;
}

/** The same place in the light and the dark. */
async function bothLooks(page: Page, info: TestInfo, name: string) {
  for (const look of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: look });
    await expect(page.locator('html')).toHaveAttribute('data-theme', look);
    await assertNoOverflow(page);
    await screenshot(page, info, `${name}-${look}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });
}

test.afterEach(async ({ page }) => {
  await learned(page, 'none');
  await gardenClub(page, 'removed');
  await memories(page, 'removed');
});

for (const phone of PHONES)
  test.describe(phone.name, () => {
    onPhone(phone);
    const width = phone.use.viewport.width;

    test.beforeEach(async ({ page }) => {
      await memories(page, 'seeded');
      await asPairedPhone(page);
    });

    test('Settings › Memory & documents opens a list to search and filter by a type chip', async ({
      page,
    }, info) => {
      expect(await openFromSettings(page)).toBe(3);
      await expect(page).toHaveURL(/\/app-v2\/?\?tab=knowledge$/);
      for (const subject of ['Community workshop', 'Sam Rivera', 'Book Club'])
        await expect(row(page, subject)).toBeVisible();
      await expect(row(page, 'Book Club')).toContainText(
        'Project · Meets on Mondays.',
      );
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-memory-list-${width}`);
      await accessibility(page, info, `phone-memory-list-${width}`);

      // Search: a tap on the field, the words, a tap on the memory.
      const search = page.getByRole('searchbox', { name: 'Search memories' });
      expect(await tapPath(page, [search])).toBe(1);
      await search.fill('book');
      await expect(row(page, 'Book Club')).toBeVisible();
      await expect(row(page, 'Sam Rivera')).toContainText('Runs the Book Club');
      await expect(row(page, 'Community workshop')).toHaveCount(0);
      await screenshot(page, info, `phone-memory-search-${width}`);
      await search.fill('');

      // An icon chip per kind; Projects shows the two projects only.
      const chips = page.getByRole('radiogroup', { name: 'Memory type' });
      await expect(chips.getByRole('radio', { name: 'All' })).toBeChecked();
      expect(
        await tapPath(page, [chips.getByRole('radio', { name: 'Projects' })]),
      ).toBe(1);
      await expect(row(page, 'Book Club')).toBeVisible();
      await expect(row(page, 'Community workshop')).toBeVisible();
      await expect(row(page, 'Sam Rivera')).toHaveCount(0);
      await expect(row(page, 'Launch checklist')).toHaveCount(0);
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-memory-chip-${width}`);
    });

    test('Knowledge starts under one header line, with 44 px for a finger everywhere, at any font size', async ({
      page,
    }, info) => {
      await page.goto('/app-v2/?tab=knowledge');
      await expect(row(page, 'Book Club')).toBeVisible();
      const top = async (part: Locator) => (await part.boundingBox())!.y;
      const title = page.getByRole('heading', { name: 'Knowledge' });
      // Its name, Search, the graph and ⋯ share the header's line with ‹.
      for (const name of ['Search', 'Show as a graph', 'More'])
        expect(
          await top(page.getByRole('button', { name, exact: true })),
        ).toBeLessThan((await top(title)) + 20);
      // Its views, a search model to fetch, the search and the filters: then memories.
      expect(
        await top(list(page).getByRole('listitem').first()),
      ).toBeLessThanOrEqual(260);
      expect(await smallControls(page)).toEqual([]);
      await page.addStyleTag({
        content: ':root { font-size: 140% !important }',
      });
      await assertNoOverflow(page);
      expect(await smallControls(page)).toEqual([]);
      await expect(title).toBeInViewport({ ratio: 1 });
      await screenshot(page, info, `phone-look-knowledge-large-text-${width}`);
    });

    test('Home › Knowledge opens it in one tap, and back returns to Home', async ({
      page,
    }, info) => {
      await page.goto('/app-v2/');
      const open = page.getByRole('button', {
        name: /^Open Knowledge: [\d,]+ memor/,
      });
      await expect(open).toBeVisible();
      await screenshot(page, info, `phone-knowledge-home-row-${width}`);
      expect(await tapPath(page, [open])).toBe(1);
      await expect(page).toHaveURL(/\/app-v2\/?\?tab=knowledge$/);
      await expect(row(page, 'Book Club')).toBeVisible();
      await assertNoOverflow(page);
      await tapPath(page, [
        page.locator('.phone-place').getByRole('link', { name: 'Home' }),
      ]);
      await expect(page).toHaveURL(/\/app-v2\/?$/);
    });

    test('a memory opens in a sheet that Back closes, and its Edit changes it; its bin deletes it after the usual confirmation', async ({
      page,
    }, info) => {
      await openFromSettings(page);
      expect(await tapPath(page, [row(page, 'Book Club')])).toBe(1);
      const sheet = page.getByRole('dialog', { name: 'Book Club' });
      await expect(sheet).toContainText('Meets on Mondays.');
      await expect(
        sheet.getByRole('region', { name: 'Where it was used' }),
      ).toBeVisible();
      await assertNoOverflow(page);
      expect(await smallControls(page)).toEqual([]);
      // Close is beside its name, in line with the end of the words.
      const edge = async (part: Locator) => {
        const { x, width: across } = (await part.boundingBox())!;
        return x + across;
      };
      const close = sheet.getByRole('button', { name: 'Close dialog' });
      const end = await edge(
        sheet.getByRole('group', { name: 'Memory actions' }),
      );
      expect(Math.abs((await edge(close)) - 6 - end)).toBeLessThanOrEqual(1);
      await screenshot(page, info, `phone-memory-sheet-${width}`);
      await accessibility(page, info, `phone-memory-sheet-${width}`);
      await page.goBack();
      await expect(sheet).toBeHidden();
      await expect(row(page, 'Book Club')).toBeVisible();
      await tapPath(page, [
        row(page, 'Book Club'),
        sheet.getByRole('button', { name: 'Edit' }),
      ]);
      await expect(sheet).toBeHidden();
      const editor = page.getByRole('dialog', { name: 'Edit knowledge' });
      const description = editor.getByRole('textbox', { name: 'Description' });
      await expect(description).toHaveValue('Meets on Mondays.');
      await screenshot(page, info, `phone-memory-editor-${width}`);
      await description.fill('Meets on Tuesdays at the library.');
      expect(await tapPath(page, ['Save knowledge'])).toBe(1);
      await expect(editor.getByText(/^Knowledge saved\./)).toBeVisible();
      await editor.getByRole('button', { name: 'Close', exact: true }).click();
      await expect(editor).toBeHidden();
      await expect(row(page, 'Book Club')).toContainText(
        'Meets on Tuesdays at the library.',
      );

      expect(
        await tapPath(page, [
          list(page).getByRole('button', { name: 'Delete Book Club' }),
        ]),
      ).toBe(1);
      const confirm = page.getByRole('alertdialog', {
        name: "Delete 'Book Club'?",
      });
      await expect(confirm).toContainText('It cannot be undone.');
      await screenshot(page, info, `phone-memory-delete-${width}`);
      expect(await tapPath(page, ['Delete memory'])).toBe(1);
      await expect(
        page.getByText('Book Club deleted.', { exact: true }),
      ).toBeVisible();
      await expect(row(page, 'Book Club')).toHaveCount(0);
      await expect(row(page, 'Community workshop')).toBeVisible();
    });

    test('Scope names a long project whole, looks chosen, and gives one tap out when it is empty', async ({
      page,
    }, info) => {
      const both = async (name: string) => {
        for (const appearance of ['light', 'dark'] as const) {
          await page.emulateMedia({ colorScheme: appearance });
          await expect(page.locator('html')).toHaveAttribute(
            'data-theme',
            appearance,
          );
          await assertNoOverflow(page);
          await screenshot(page, info, `${name}-${width}-${appearance}`);
        }
        await page.emulateMedia({ colorScheme: 'light' });
      };
      const name = `Allotment and kitchen garden plans for next spring ${width}`;
      await page.goto('/app-v2/library');
      await tapPath(page, ['More for Chats']);
      await page.getByRole('menuitem', { name: /^New project/ }).tap();
      const made = page.getByRole('dialog', { name: 'New project' });
      await made.getByRole('textbox', { name: 'Name' }).fill(name);
      await made
        .getByRole('button', { name: 'Create project', exact: true })
        .tap();
      await expect(made).toBeHidden();
      // It opens the project: leaving while that page's code still loads is an error in the console (WebKit).
      await expect(
        page.getByRole('heading', { level: 1, name, exact: true }),
      ).toBeVisible();
      await page.goto('/app-v2/projects');
      await page
        .getByRole('link', { name: new RegExp(`^${name}\\b`) })
        .first()
        .tap();
      await page
        .getByRole('link', { name: 'See what it learned here', exact: true })
        .tap();

      // Nothing learned there yet: it says so, with the way out beside it.
      const empty = page.getByText(`Nothing learned in ${name} yet.`, {
        exact: true,
      });
      await expect(empty).toBeVisible();
      const scope = page.getByRole('button', {
        name: `Scope: ${name}`,
        exact: true,
      });
      const head = page.locator('.phone-header');
      const line = page.getByText(`In ${name}`, { exact: true });
      for (const part of [
        head.getByRole('heading', { name: 'Knowledge' }),
        scope,
        line,
        head.getByRole('button', { name: 'More', exact: true }),
      ])
        await expect(part).toBeInViewport({ ratio: 1 });
      await both('phone-knowledge-scope-empty');
      const project = new URL(page.url()).searchParams.get('project')!;
      await page.getByRole('button', { name: 'Show all', exact: true }).tap();
      await expect(row(page, 'Book Club')).toBeVisible();

      // With a memory of its own: only that one, and the button still says why.
      await learned(page, project);
      await page.goto(`/app-v2/?tab=knowledge&project=${project}`);
      await expect(row(page, 'Raised beds')).toBeVisible();
      await expect(list(page).getByRole('listitem')).toHaveCount(1);
      await expect(scope).toBeInViewport({ ratio: 1 });
      await both('phone-knowledge-scope-long');
      await accessibility(page, info, `phone-knowledge-scope-long-${width}`);
      await page
        .getByRole('button', { name: 'Show everything', exact: true })
        .tap();
      await expect(line).toHaveCount(0);
      await expect(page.getByRole('button', { name: scopeAll })).toBeVisible();
      await expect(row(page, 'Book Club')).toBeVisible();
    });

    test('import and Activity open from the ⋯ menu, and Review holds the clean-up', async ({
      page,
    }, info) => {
      await page.goto('/app-v2/?tab=knowledge');
      await expect(row(page, 'Book Club')).toBeVisible();
      const more = page.getByRole('button', { name: 'More', exact: true });
      const choose = (name: string) =>
        tapPath(page, [more, page.getByRole('menuitem', { name })]);
      await more.tap();
      await expect(page.getByRole('menu')).toBeVisible();
      expect(await smallControls(page)).toEqual([]);
      await page.goBack();
      await expect(page.getByRole('menu')).toHaveCount(0);
      await choose('Import memories');
      const importing = page.getByRole('dialog', { name: 'Import memories' });
      await expect(
        importing.getByRole('heading', { name: 'Where from?' }),
      ).toBeVisible();
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-memory-import-${width}`);
      await page.goBack();
      await expect(importing).toBeHidden();
      await tapPath(page, [page.getByRole('radio', { name: /^Review/ })]);
      await expect(
        page.getByRole('region', { name: 'Clean-up suggestions' }),
      ).toBeVisible();
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-memory-cleanup-${width}`);
      await choose('Activity');
      await expect(list(page)).toHaveCount(0);
      await expect(
        page
          .getByRole('region', { name: 'Dream Cycle' })
          .getByRole('button', { name: 'Run Dream Cycle' }),
      ).toBeEnabled();
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-memory-activity-${width}`);
      await tapPath(page, [page.getByRole('radio', { name: 'Memories' })]);
      await expect(row(page, 'Book Club')).toBeVisible();
    });

    for (const outcome of ['finished', 'unchanged', 'failed'] as const)
      test(`Activity runs Dream Cycle from the phone and shows a ${outcome} run`, async ({
        page,
      }, info) => {
        await dreams(page, outcome);
        await memoryChanges(page);
        await page.goto('/app-v2/?tab=knowledge');
        await expect(row(page, 'Book Club')).toBeVisible();
        await tapPath(page, [
          page.getByRole('button', { name: 'More', exact: true }),
          page.getByRole('menuitem', { name: 'Activity' }),
        ]);
        const cycle = page.getByRole('region', { name: 'Dream Cycle' });
        const run = cycle.getByRole('button', { name: 'Run Dream Cycle' });
        await expect(run).toBeEnabled();
        await expect(cycle).toContainText('Dream Cycle has not run yet.');
        const runs = cycle.getByRole('list', { name: 'Dream Cycle runs' });
        await expect(runs).toHaveCount(0);
        if (outcome === 'finished')
          await bothLooks(page, info, `phone-activity-none-yet-${width}`);

        await tapPath(page, [
          run,
          page
            .getByRole('alertdialog', { name: 'Run Dream Cycle now?' })
            .getByRole('button', { name: 'Run Dream Cycle' }),
        ]);
        await expect(runs.getByRole('listitem')).toHaveCount(2);
        const failed = outcome === 'failed';
        const { title, what } = {
          finished: { title: 'Tidied up', what: '1 merge · 1 new link' },
          unchanged: { title: 'Nothing to tidy', what: '' },
          failed: {
            title: "Couldn't finish",
            what: "Your memories couldn't be backed up first.",
          },
        }[outcome];
        // Announced, and shown once: as the first run in the list.
        await expect(
          page
            .getByRole(failed ? 'alert' : 'status')
            .filter({ hasText: title }),
        ).toHaveClass('visually-hidden');
        await expect(runs.getByRole('listitem').first()).toContainText(title);
        await expect(runs.getByRole('listitem').first()).toContainText(what);
        await expect(runs.getByRole('listitem').nth(1)).toContainText(
          'Nothing to tidy',
        );
        await expect(
          cycle.getByRole('button', {
            name: failed ? 'Retry Dream' : 'Dream again',
          }),
        ).toBeEnabled();
        // The stored words are for support, on request.
        await expect(runs).not.toContainText(DREAM_RUNS[outcome].summary);
        const changes = page.getByRole('region', { name: 'Memory changes' });
        await expect(changes).toContainText('You undid a review');
        await expect(changes).not.toContainText(/user.modified|authority/i);
        await bothLooks(page, info, `phone-activity-${outcome}-${width}`);
      });

    test('the graph opens on the person’s own links; a tap opens a memory and Show more takes in more', async ({
      page,
    }, info) => {
      const seed = (state: 'seeded' | 'removed') =>
        page.request.post(`/__phone_e2_fixture/graph/${state}`, {
          headers: fixtureHeaders(),
        });
      expect((await seed('seeded')).ok()).toBe(true);
      try {
        await page.goto('/app-v2/?tab=knowledge');
        await tapPath(page, ['Show as a graph']);
        const graph = page.locator('.knowledge-network-shell');
        const noWebgl = page.getByText('This phone can’t draw the graph');
        await expect(
          graph.and(page.locator('[data-layout="settled"]')).or(noWebgl),
        ).toBeVisible({ timeout: 30_000 });
        test.skip(await noWebgl.isVisible(), 'No WebGL in this browser');
        await expect(page.getByText(/^Showing 150 of 3\d\d mem/)).toBeVisible();
        await bothLooks(page, info, `phone-memory-graph-${width}`);

        // The pointer turns to a hand over a memory: tap there.
        const canvas = page.locator('.knowledge-network-canvas');
        const box = (await canvas.boundingBox())!;
        let spot: { x: number; y: number } | null = null;
        for (let radius = 0; radius < 140 && !spot; radius += 14)
          for (let turn = 0; turn < 12 && !spot; turn += 1) {
            const at = {
              x: box.x + box.width / 2 + Math.cos(turn / 1.91) * radius,
              y: box.y + box.height / 2 + Math.sin(turn / 1.91) * radius,
            };
            await page.mouse.move(at.x, at.y);
            if (
              await canvas.evaluate(
                (element) =>
                  (element as HTMLElement).style.cursor === 'pointer',
              )
            )
              spot = at;
          }
        expect(spot).not.toBeNull();
        await page.touchscreen.tap(spot!.x, spot!.y);
        const sheet = page.getByRole('dialog', { name: /^(User|Graph note)/ });
        // Loaded, a memory with many links is taller than the sheet: its
        // actions are still a scroll away.
        await expect(
          sheet.getByRole('region', { name: 'Where it was used' }),
        ).toBeVisible();
        await bothLooks(page, info, `phone-memory-graph-sheet-${width}`);
        const last = sheet.getByRole('button', { name: 'Delete', exact: true });
        await last.scrollIntoViewIfNeeded();
        for (const name of ['Edit', 'Links and replacement', 'Archive'])
          await expect(
            sheet.getByRole('button', { name, exact: true }),
          ).toBeInViewport({ ratio: 1 });
        await expect(last).toBeInViewport({ ratio: 1 });
        await bothLooks(page, info, `phone-memory-graph-sheet-end-${width}`);
        await page.goBack();
        await expect(sheet).toBeHidden();

        const count = page.locator('.phone-memory-graph-count');
        const before = await count.innerText();
        await tapPath(page, ['Show more']);
        await expect(count).not.toHaveText(before);
        await tapPath(page, ['Show as a list']);
        await expect(list(page)).toBeVisible();
      } finally {
        await seed('removed');
      }
    });

    test('the graph of a library too large to load counts every memory, and Show more goes on past the loaded ones', async ({
      page,
    }, info) => {
      const seed = (state: 'seeded' | 'removed') =>
        page.request.post(`/__phone_e2_fixture/graph/${state}`, {
          headers: fixtureHeaders(),
        });
      expect((await seed('seeded')).ok()).toBe(true);
      try {
        // The memories loaded are real ones; the library around them is only counted.
        const limits: number[] = [];
        await page.route('**/api/v1/knowledge/graph?*', async (route) => {
          const asked = new URL(route.request().url()).searchParams;
          limits.push(Number(asked.get('limit')));
          const response = await route.fetch();
          await route.fulfill({
            response,
            json: {
              ...(await response.json()),
              total_entities: 6500,
              saved_entities: 6500,
              truncated: true,
            },
          });
        });
        await page.goto('/app-v2/?tab=knowledge');
        await tapPath(page, ['Show as a graph']);
        const settled = page
          .locator('.knowledge-network-shell')
          .and(page.locator('[data-layout="settled"]'));
        const noWebgl = page.getByText('This phone can’t draw the graph');
        await expect(settled.or(noWebgl)).toBeVisible({ timeout: 30_000 });
        test.skip(await noWebgl.isVisible(), 'No WebGL in this browser');
        const count = page.locator('.phone-memory-graph-count');
        await expect(count).toContainText('Showing 150 of 6,500 memories');
        await bothLooks(page, info, `phone-memory-graph-large-${width}`);
        await tapPath(page, ['Show more']);
        await expect(count).toContainText('Showing 300 of 6,500 memories');
        // The new memories spread out from the ones they link to first.
        await expect(page.locator('.knowledge-network-shell')).toHaveAttribute(
          'data-layout',
          'settling',
        );
        await expect(settled).toBeVisible({ timeout: 30_000 });
        await bothLooks(page, info, `phone-memory-graph-large-more-${width}`);
        // Every loaded memory is drawn: the next tap reads more of the library.
        await tapPath(page, ['Show more']);
        await expect(count).toContainText(/Showing 3\d\d of 6,500 memories/);
        expect(new Set(limits).size).toBe(1);
        await tapPath(page, ['Show more']);
        await expect.poll(() => Math.max(...limits)).toBeGreaterThan(limits[0]);
      } finally {
        await seed('removed');
      }
    });

    test('the graph waits behind its button, and its numbers are in Activity, where their old link leads (D1)', async ({
      page,
    }, info) => {
      await page.goto('/app-v2/?tab=knowledge');
      await expect(row(page, 'Book Club')).toBeVisible();
      await expect(page.locator('.knowledge-network-shell')).toHaveCount(0);
      for (const name of ['Filters', 'Refresh knowledge'])
        await expect(page.getByRole('button', { name })).toHaveCount(0);

      await page.goto('/app-v2/settings/knowledge');
      // The computer's page: only switches, and one row to what Row-Bot knows.
      await expect(
        page.getByRole('link', { name: 'Your memories and documents' }),
      ).toBeVisible();
      await expect(
        page.getByRole('combobox', { name: 'Read documents with' }),
      ).toBeVisible();
      // The row keeps its space inside its card.
      const words = page.getByText('Your memories and documents', {
        exact: true,
      });
      const card = page.getByRole('region', { name: 'In Knowledge' });
      expect(
        (await words.boundingBox())!.y - (await card.boundingBox())!.y,
      ).toBeGreaterThanOrEqual(10);
      await bothLooks(page, info, `phone-memory-settings-${width}`);
      await accessibility(page, info, `phone-memory-settings-${width}`);

      await page.goto('/app-v2/settings/knowledge#memory-graph');
      await expect(page).toHaveURL(/\?tab=knowledge&view=activity$/);
      const links = page.getByRole('region', {
        name: 'How your memories link',
      });
      await expect(links).toContainText(/\d+ memories · \d+ links?/);
      await links.scrollIntoViewIfNeeded();
      await bothLooks(page, info, `phone-memory-links-${width}`);
    });

    test('says what stops search, only when there is something to do (A2)', async ({
      page,
    }, info) => {
      const action = (label: string, anchor: string) => ({
        kind: label.toLowerCase(),
        label,
        href: `/settings/models#${anchor}`,
      });
      const HEALTH = {
        ready: ['ready', 'Search ready · on this computer', null],
        'model-missing': [
          'needs_model',
          'Search needs its model (671 MB).',
          action('Download', 'search-model-files'),
        ],
        rebuild: [
          'needs_rebuild',
          'Search model changed: rebuild 1,312 memories and 114 documents.',
          action('Rebuild', 'search-index'),
        ],
      } as const;
      let health: keyof typeof HEALTH = 'rebuild';
      await page.route('**/api/v1/knowledge/search-health', (route) => {
        const [state, line, fix] = HEALTH[health];
        return route.fulfill({
          json: {
            schema_version: 1,
            state,
            line,
            detail: '',
            percent: null,
            action: fix,
          },
        });
      });
      for (health of ['rebuild', 'model-missing'] as const) {
        const [, line, fix] = HEALTH[health];
        await page.goto('/app-v2/?tab=knowledge');
        await expect(page.getByText(line)).toBeInViewport();
        const link = page.getByRole('link', { name: fix.label, exact: true });
        const box = await link.boundingBox();
        expect(box!.height).toBeGreaterThanOrEqual(44);
        await assertNoOverflow(page);
        for (const appearance of ['light', 'dark'] as const) {
          await page.emulateMedia({ colorScheme: appearance });
          await screenshot(
            page,
            info,
            `phone-search-${health}-${width}-${appearance}`,
          );
        }
      }
      // In a project whose list leaves a memory out, both lines leave room for the list.
      health = 'rebuild';
      const project = await gardenClub(page, 'unreadable');
      await page.goto(`/app-v2/?tab=knowledge&project=${project}`);
      const fix = page.getByRole('link', { name: 'Rebuild', exact: true });
      // Earlier specs' document memories count too.
      const leftOut = page.getByText(/^\d+ memor(y|ies) left out:/);
      for (const part of [
        fix,
        leftOut,
        row(page, 'Spring planting'),
        row(page, 'Tomatoes by the fence'),
      ])
        await expect(part).toBeInViewport({ ratio: 1 });
      expect((await fix.boundingBox())!.y).toBeLessThan(
        (await leftOut.boundingBox())!.y,
      );
      await bothLooks(page, info, `phone-search-left-out-${width}`);

      // A paired phone gets the Download itself, not a word about the computer.
      health = 'model-missing';
      await page.goto('/app-v2/?tab=knowledge');
      await page.getByRole('link', { name: 'Download', exact: true }).click();
      await expect(page).toHaveURL(
        /\/app-v2\/settings\/models#search-model-files$/,
      );

      health = 'ready';
      const read = page.waitForResponse('**/api/v1/knowledge/search-health');
      await page.goto('/app-v2/?tab=knowledge');
      await read;
      await expect(list(page)).toBeVisible();
      await expect(page.getByText(HEALTH.ready[1])).toHaveCount(0);
      await screenshot(page, info, `phone-search-ready-${width}`);
    });
  });

test.describe('desktop', () => {
  test.use({ viewport: { width: 1440, height: 900 } });

  test('keeps the graph, its labelled controls, + Add and Review; Settings › Memory & documents only has switches', async ({
    page,
  }, info) => {
    await memories(page, 'seeded');
    await page.goto('/app-v2/?tab=knowledge');
    await expect(
      page.getByRole('combobox', { name: 'Search memories and documents' }),
    ).toBeVisible();
    await expect(
      page.getByRole('radiogroup', { name: 'Knowledge view' }),
    ).toBeVisible();
    for (const name of ['Filters', 'Add', 'More Knowledge actions'])
      await expect(
        page.getByRole('button', { name, exact: true }),
      ).toBeVisible();
    await expect(page.getByRole('radio', { name: 'Review' })).toBeVisible();
    await expect(
      page.getByRole('group', { name: 'Memory types' }),
    ).toBeVisible();
    await expect(
      page.getByRole('searchbox', { name: 'Search memories' }),
    ).toHaveCount(0);
    await expect(list(page)).toHaveCount(0);
    await screenshot(page, info, 'phone-memory-desktop-knowledge');

    await page.goto('/app-v2/settings/knowledge');
    await expect(
      page.getByRole('link', { name: 'Your memories and documents' }),
    ).toBeVisible();
    await expect(
      page.getByRole('combobox', { name: 'Read documents with' }),
    ).toBeVisible();
    for (const name of ['Import memories', 'Review memory'])
      await expect(page.getByRole('button', { name })).toHaveCount(0);
    await bothLooks(page, info, 'memory-documents-settings');
    await accessibility(page, info, 'memory-documents-settings');
    const danger = page.locator('.settings-danger-zone details');
    await danger.locator('summary').click();
    await danger.scrollIntoViewIfNeeded();
    await bothLooks(page, info, 'memory-documents-danger');
    await danger.getByRole('link', { name: 'Open Documents' }).click();
    await expect(page).toHaveURL(/\?tab=knowledge&view=documents$/);

    await page.goto('/app-v2/settings/knowledge#memory-graph');
    const links = page.getByRole('region', { name: 'How your memories link' });
    await expect(links).toContainText(/\d+ memories · \d+ links?/);
    await links.scrollIntoViewIfNeeded();
    await bothLooks(page, info, 'memory-links');
  });
});
