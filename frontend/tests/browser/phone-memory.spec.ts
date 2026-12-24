import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { asPairedPhone, onPhone, PHONES, tapPath } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';

// Knowledge on a phone (B4, 5.6 E1): Home's Knowledge row, or Settings ›
// Memory › Your memories, opens a searchable list with labelled type chips; a
// tap opens a memory in a sheet, whose Edit opens the editor; the bin deletes
// it. Review holds the clean-up suggestions; Import and Activity (with Dream
// Cycle) are in the ⋯ menu. The graph stays on the computer, and a link to its
// numbers says so. Earlier specs in the same backend save memories too, so nothing here counts them all.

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

/** Home › Settings › Memory › Your memories, counted. */
async function openFromSettings(page: Page): Promise<number> {
  await page.goto('/app-v2/');
  return tapPath(page, [
    page.getByRole('navigation', { name: 'Main' }).getByRole('link', {
      name: 'Settings',
    }),
    page.getByRole('link', { name: /^Memory/ }),
    page.getByRole('link', { name: /^Your memories \(\d+\)$/ }),
  ]);
}

const HOUR = 3_600_000;

/** Dream Cycle's runs, newest first, as Monitor's journal keeps them. */
const EARLIER_RUN = {
  summary: '0 merge(s), 0 enrichment(s), 0 inference(s), in 9s',
  merges: [],
  enrichments: [],
  inferred_relations: [],
  errors: [],
};
const RUNS = {
  finished: {
    ...EARLIER_RUN,
    summary: '1 merge(s), 0 enrichment(s), 1 inference(s), in 42s',
    merges: [
      {
        duplicate_subject: 'The book club',
        survivor_subject: 'Book Club',
        score: 0.94,
      },
    ],
    inferred_relations: [
      {
        source_subject: 'Sam Rivera',
        target_subject: 'Book Club',
        relation_type: 'runs',
        confidence: 0.9,
        evidence: 'Runs the Book Club.',
      },
    ],
  },
  failed: {
    ...EARLIER_RUN,
    summary: '0 merge(s), 0 enrichment(s), 0 inference(s), 1 error(s), in 4s',
    errors: [
      'Skipped: memory could not be backed up before the first whole-graph cycle',
    ],
  },
};

/**
 * Dream Cycle without a model: no run yet, then one started here that ends
 * this way, with last night's before it. The rest of Monitor is the server's.
 */
async function dreams(page: Page, outcome: keyof typeof RUNS) {
  let ran = false;
  const run = RUNS[outcome];
  const digest = 'd'.repeat(64);
  await page.route('**/api/v1/monitor', async (route) => {
    const response = await route.fetch();
    const view = await response.json();
    const ago = (hours: number) =>
      new Date(Date.now() - hours * HOUR).toISOString();
    const journal = ran
      ? [
          { ...run, timestamp: ago(0) },
          { ...EARLIER_RUN, timestamp: ago(14) },
        ]
      : [];
    view.dream = {
      ...view.dream,
      availability: 'available',
      enabled: true,
      last_run: journal[0]?.timestamp ?? null,
      last_summary: journal[0]?.summary ?? null,
      recent: [],
    };
    view.dream_journal = journal;
    await route.fulfill({ response, json: view });
  });
  await page.route('**/api/v1/monitor/dream/review', (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        snapshot_revision: route.request().postDataJSON().snapshot_revision,
        effects: ['knowledge_entities', 'knowledge_relations', 'dream_journal'],
        action_digest: digest,
        review_id: 'review-1',
      },
    }),
  );
  await page.route('**/api/v1/monitor/dream/commands', (route) => {
    ran = true;
    return route.fulfill({
      json: {
        command_id: route.request().postDataJSON().command_id,
        status: run.errors.length ? 'partial' : 'completed',
        code: run.errors.length ? 'dream_failed' : null,
        summary: run.summary,
        merges: run.merges.length,
        enrichments: 0,
        inferred_relations: run.inferred_relations.length,
        errors: run.errors.length,
      },
    });
  });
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

    test('Settings › Memory › Your memories opens a list to search and filter by a type chip', async ({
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

      // A labelled chip per kind; Projects shows the two projects only.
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
        page.locator('.phone-home-back').getByRole('link', { name: 'Home' }),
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
      const head = page.locator('.phone-knowledge-head');
      for (const part of [
        head.getByRole('heading', { name: 'Knowledge' }),
        scope,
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
      await scope.tap();
      await page.getByRole('menuitem').first().tap();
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

    for (const outcome of ['finished', 'failed'] as const)
      test(`Activity runs Dream Cycle from the phone and shows a ${outcome} run`, async ({
        page,
      }, info) => {
        await dreams(page, outcome);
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
        // Announced, and shown once: as the first run in the list.
        await expect(
          page.getByRole(failed ? 'alert' : 'status').filter({
            hasText: RUNS[outcome].summary,
          }),
        ).toHaveClass('visually-hidden');
        await expect(runs.getByRole('listitem').first()).toContainText(
          RUNS[outcome].summary,
        );
        await expect(
          cycle.getByRole('button', {
            name: failed ? 'Retry Dream' : 'Dream again',
          }),
        ).toBeEnabled();
        await expect(runs).toContainText(
          failed ? RUNS.failed.errors[0] : '1 merge · 1 new link',
        );
        await bothLooks(page, info, `phone-activity-${outcome}-${width}`);
      });

    test('the graph is not on the phone, and a link to the graph numbers says so', async ({
      page,
    }, info) => {
      await page.goto('/app-v2/?tab=knowledge');
      await expect(row(page, 'Book Club')).toBeVisible();
      await expect(page.locator('.knowledge-network-shell')).toHaveCount(0);
      for (const name of ['Filters', 'Refresh knowledge'])
        await expect(page.getByRole('button', { name })).toHaveCount(0);

      await page.goto('/app-v2/settings/knowledge');
      await expect(
        page.getByRole('link', { name: /^Your memories \(\d+\)$/ }),
      ).toBeVisible();
      for (const name of ['Import memories', 'Review memory'])
        await expect(page.getByRole('button', { name })).toHaveCount(0);
      await expect(page.getByText('Groups of linked memories')).toHaveCount(0);
      await screenshot(page, info, `phone-memory-settings-${width}`);

      // Settings search's "Graph health" leads here.
      await page.goto('/app-v2/settings/knowledge#memory-graph');
      const notice = page.getByRole('region', {
        name: 'How your memories link',
      });
      await expect(notice).toContainText('Open this on your computer');
      await expect(notice).toBeInViewport();
      await assertNoOverflow(page);
      await screenshot(page, info, `phone-memory-notice-${width}`);
      await tapPath(page, [notice.getByRole('link', { name: 'Go to Home' })]);
      await expect(page).toHaveURL(/\/app-v2\/?$/);
    });

    test('says what stops search, only when there is something to do (A2)', async ({
      page,
    }, info) => {
      await asPairedPhone(page);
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
      // A paired phone gets the Download itself, not a word about the computer.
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

  test('keeps the graph, its labelled controls, + Add, Review, and Settings › Memory as they were', async ({
    page,
  }, info) => {
    await memories(page, 'seeded');
    await page.goto('/app-v2/?tab=knowledge');
    await expect(
      page.getByRole('combobox', { name: 'Search memories' }),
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
      page.getByRole('link', { name: 'Your memories', exact: true }),
    ).toBeVisible();
    for (const name of ['Import memories', 'Review memory'])
      await expect(page.getByRole('button', { name })).toBeVisible();
    await expect(page.getByText('Groups of linked memories')).toBeVisible();
    // The phone's row carries the count; the computer's says what Knowledge holds.
    await expect(
      page.getByRole('link', { name: /^Your memories \(/ }),
    ).toHaveCount(0);
    await expect(page.getByText('The graph is on your computer.')).toHaveCount(
      0,
    );
    await screenshot(page, info, 'phone-memory-desktop-settings');
  });
});
