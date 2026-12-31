import type { Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { dreams, memoryChanges } from './knowledge-activity-helpers';
import { asPairedPhone, onPhone, PHONES } from './phone-helpers';

// Home › Knowledge's header and views (5.6 B2), end to end on the fixture
// app: + Add › Memory saves a memory, Review settles one Row-Bot was unsure
// about beside the clean-up suggestions, and Scope narrows Knowledge to one
// project's memories or to general memory. Synthetic memories only.

async function knowledge(page: Page, state: 'seeded' | 'removed') {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  const base = process.env.ROW_BOT_BROWSER_BASE_URL;
  if (!token || !base) throw new Error('Use the isolated browser runner');
  const response = await page.request.post(
    `/__kb2_fixture/knowledge/${state}`,
    {
      headers: { 'X-Fixture-Token': token, Origin: new URL(base).origin },
    },
  );
  expect(response.ok(), await response.text()).toBe(true);
}

const phone = (info: TestInfo) =>
  (info.project.use.viewport?.width ?? 1440) < 700;

const rows = (page: Page) =>
  page
    .getByRole('table', { name: 'Knowledge entities' })
    .getByRole('rowgroup')
    .nth(1)
    .getByRole('button');

test.afterEach(async ({ page }) => {
  await knowledge(page, 'removed');
});

for (const appearance of ['light', 'dark'] as const) {
  test(`Knowledge adds a memory, reviews one and switches scope (${appearance})`, async ({
    page,
  }, info) => {
    await knowledge(page, 'seeded');
    await page.emulateMedia({ colorScheme: appearance });
    await page.goto('/app-v2/?tab=knowledge');
    if (phone(info)) {
      // The phone keeps its memory list (B4); its Knowledge is track E's.
      await expect(
        page.getByRole('list', { name: 'Memories' }).getByRole('button', {
          name: /^Spring planting/,
        }),
      ).toBeVisible();
      await expect(
        page.getByRole('button', { name: 'Add', exact: true }),
      ).toHaveCount(0);
      await assertNoOverflow(page);
      await screenshot(page, info, `knowledge-header-phone-${appearance}`);
      return;
    }

    // One header: scope, search, + Add and ⋯, over the labelled views.
    const views = page.getByRole('radiogroup', { name: 'Knowledge view' });
    await expect(views.getByRole('radio', { name: 'Memories' })).toBeChecked();
    for (const name of ['Add', 'More Knowledge actions', 'Filters'])
      await expect(
        page.getByRole('button', { name, exact: true }),
      ).toBeVisible();
    await expect(page.getByRole('combobox', { name: 'Scope' })).toBeVisible();
    await page
      .getByRole('radiogroup', { name: 'Show memories as' })
      .getByRole('radio', { name: 'List' })
      .click();
    await expect(rows(page).first()).toBeVisible();
    await assertNoOverflow(page);
    await screenshot(page, info, `knowledge-header-list-${appearance}`);
    await accessibility(page, info, `knowledge-header-${appearance}`);

    // + Add › Memory opens a blank editor; the saved memory joins the list.
    await page.getByRole('button', { name: 'Add', exact: true }).click();
    const menu = page.getByRole('menu');
    await expect(
      menu.getByRole('menuitem', { name: 'Import from another assistant' }),
    ).toBeVisible();
    await screenshot(page, info, `knowledge-header-add-${appearance}`);
    await menu.getByRole('menuitem', { name: 'Memory', exact: true }).click();
    const adding = page.getByRole('dialog', { name: 'Add memory' });
    await adding
      .getByRole('textbox', { name: 'Subject' })
      .fill('Seed swap on Saturday');
    await adding
      .getByRole('textbox', { name: 'Description' })
      .fill('Bring the spare runner bean seeds.');
    await adding.getByRole('button', { name: 'Save', exact: true }).click();
    await expect(
      rows(page).filter({ hasText: 'Seed swap on Saturday' }),
    ).toBeVisible({ timeout: 15_000 });
    // Saving a new memory closes the editor.
    await expect(adding).toHaveCount(0);

    // Review: the memory Row-Bot was unsure about, beside the clean-up.
    const review = views.getByRole('radio', { name: 'Review' });
    await expect(review).toHaveAccessibleDescription(/needs? review$/);
    await review.click();
    const unsure = page.getByRole('group', { name: 'Ana Ruiz' });
    await expect(unsure).toBeVisible();
    const cleanUp = page.getByRole('region', { name: 'Clean-up suggestions' });
    await expect(
      cleanUp.getByRole('button', { name: 'Start review' }),
    ).toBeVisible();
    await assertNoOverflow(page);
    await screenshot(page, info, `knowledge-header-review-${appearance}`);
    await unsure.getByRole('button', { name: 'Mark as reviewed' }).click();
    await expect(unsure).toHaveCount(0);

    // Activity holds Dream Cycle with its runs.
    await views.getByRole('radio', { name: 'Activity' }).click();
    await expect(
      page.getByRole('region', { name: 'Dream Cycle' }),
    ).toBeVisible();
    await screenshot(page, info, `knowledge-header-activity-${appearance}`);

    // Scope: one project's memories, general memory, then everything.
    await views.getByRole('radio', { name: 'Memories' }).click();
    const scope = page.getByRole('combobox', { name: 'Scope' });
    await scope.selectOption({ label: 'Garden club · 2 memories' });
    await expect(rows(page)).toHaveText([
      /Spring planting|Tomatoes by the fence/,
      /Spring planting|Tomatoes by the fence/,
    ]);
    await expect(page.getByLabel('Knowledge statistics')).toContainText(
      'learned in Garden club',
    );
    await screenshot(page, info, `knowledge-header-scope-${appearance}`);
    await scope.selectOption({ label: 'General, no project' });
    await expect(
      rows(page).filter({ hasText: 'Prefers seed catalogues' }),
    ).toBeVisible();
    await expect(rows(page).filter({ hasText: 'Spring planting' })).toHaveCount(
      0,
    );
    await scope.selectOption({ label: 'Everything' });
    await expect(
      rows(page).filter({ hasText: 'Spring planting' }),
    ).toBeVisible();

    // The view chosen last opens next time.
    await page.reload();
    await expect(
      page
        .getByRole('radiogroup', { name: 'Show memories as' })
        .getByRole('radio', { name: 'List' }),
    ).toBeChecked();
  });
}

const EDITED = 'Seed swap on Saturday';

/** Writes *words* as the open memory's description and saves; the window closes. */
async function correct(page: Page, words: string) {
  const editor = page.getByRole('dialog', { name: 'Edit memory' });
  const box = editor.getByRole('textbox', { name: 'Description' });
  await expect(box).toBeEnabled();
  // What was said of the save before is not said of this one.
  await expect(editor.getByText(/^Saved\./)).toHaveCount(0);
  await box.fill(words);
  await editor.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(editor).toHaveCount(0);
}

/** The memory changed under an open editor: why nothing was saved is read beside Save. */
async function refused(page: Page, info: TestInfo, name: string) {
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature:
        'Failed to load resource: the server responded with a status of 409 (Conflict)',
      count: 1,
      owner: 'knowledge-header',
      fixture: 'The memory is saved anew while its editor is open',
    }),
  });
  const editor = page.getByRole('dialog', { name: 'Edit memory' });
  const box = editor.getByRole('textbox', { name: 'Description' });
  await expect(box).toHaveValue('Sow the beans after the last frost.');
  await box.fill('Sow the beans in May.');
  await knowledge(page, 'seeded');
  const save = editor.getByRole('button', { name: 'Save', exact: true });
  await save.click();
  const why = editor.getByRole('alert');
  await expect(why).toContainText('This memory changed meanwhile');
  await expect(why).toBeInViewport({ ratio: 1 });
  await expect(save).toBeInViewport({ ratio: 1 });
  const [said, button] = [await why.boundingBox(), await save.boundingBox()];
  expect(button!.y - (said!.y + said!.height)).toBeGreaterThanOrEqual(0);
  expect(button!.y - (said!.y + said!.height)).toBeLessThan(40);
  await expect(box).toHaveValue('Sow the beans in May.');
  await assertNoOverflow(page);
  await screenshot(page, info, name);
}

// A memory just added is corrected without a reload, as often as the person likes (U143).
test('a memory is added, corrected at once and corrected again', async ({
  page,
}, info) => {
  test.skip(phone(info), 'A phone corrects them below');
  await page.setViewportSize({ width: 1280, height: 800 });
  await knowledge(page, 'seeded');
  await page.goto('/app-v2/?tab=knowledge&view=list');
  await page.getByRole('button', { name: 'Add', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Memory', exact: true }).click();
  const adding = page.getByRole('dialog', { name: 'Add memory' });
  await adding.getByRole('textbox', { name: 'Subject' }).fill(EDITED);
  await adding
    .getByRole('textbox', { name: 'Description' })
    .fill('Bring bean seeds.');
  await adding.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(adding).toHaveCount(0);
  for (const words of ['Bring pea seeds.', 'Bring pea and bean seeds.']) {
    const row = rows(page).filter({ hasText: EDITED });
    const edit = page.getByRole('button', { name: 'Edit memory' });
    await expect(row).toBeVisible();
    if (!(await edit.isVisible())) await row.click();
    await edit.click();
    await correct(page, words);
    // The memory's own page beside the list says it.
    await expect(page.getByText(words, { exact: true })).toBeVisible();
  }
  await rows(page).filter({ hasText: 'Spring planting' }).click();
  await page.getByRole('button', { name: 'Edit memory' }).click();
  await refused(page, info, 'knowledge-edit-refused');
});

test.describe('on a phone', () => {
  onPhone(PHONES[0]);
  test('a memory is corrected twice in a row, and a refusal is read beside Save', async ({
    page,
  }, info) => {
    await asPairedPhone(page);
    await knowledge(page, 'seeded');
    await page.goto('/app-v2/?tab=knowledge');
    const open = async (subject: string) => {
      await page
        .getByRole('list', { name: 'Memories' })
        .getByRole('button', { name: new RegExp(`^${subject}`) })
        .tap();
      await page
        .getByRole('dialog', { name: subject })
        .getByRole('button', { name: 'Edit', exact: true })
        .tap();
    };
    for (const words of ['By the south fence.', 'By the south wall.']) {
      await open('Tomatoes by the fence');
      await correct(page, words);
      await expect(
        page.getByRole('list', { name: 'Memories' }).getByText(words),
      ).toBeVisible();
    }
    await open('Spring planting');
    await refused(page, info, 'knowledge-edit-refused-phone');
  });
});

// The search pill (A2) in that header: + Add and ⋯ keep their place whatever it says, and its action opens the
// setting that fixes search.
const HEALTH = [
  {
    name: 'ready',
    state: 'ready',
    line: 'Search ready · on this computer',
    detail: '',
    action: null,
  },
  {
    name: 'model-missing',
    state: 'needs_model',
    line: 'Search needs its model (671 MB).',
    detail:
      "Row-Bot's memory search model isn't downloaded yet. Download it in Settings › Models. Memories are still saved and found by their words.",
    action: {
      kind: 'download',
      label: 'Download',
      href: '/settings/models#search-model-files',
    },
  },
  {
    name: 'indexing',
    state: 'catching_up',
    line: '12 new memories are waiting to be added to search.',
    detail:
      'New memories are waiting to be added to search; Row-Bot will add them when its search model is free.',
    action: null,
  },
  {
    // The longest line there is.
    name: 'rebuild',
    state: 'needs_rebuild',
    line: 'Search model changed: rebuild 1,312 memories and 114 documents.',
    detail:
      'Built with a different search model. Rebuild to search by meaning with the current one.',
    action: {
      kind: 'rebuild',
      label: 'Rebuild',
      href: '/settings/models#search-index',
    },
  },
] as const;

test('Knowledge says whether search works beside + Add (A2)', async ({
  page,
}, info) => {
  test.skip(phone(info), 'The phone has its own Knowledge header (track E)');
  await knowledge(page, 'seeded');
  let health: (typeof HEALTH)[number] = HEALTH[0];
  await page.route('**/api/v1/knowledge/search-health', (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        state: health.state,
        line: health.line,
        detail: health.detail,
        percent: null,
        action: health.action,
      },
    }),
  );
  const header = page.locator('.knowledge-header');
  const add = header.getByRole('button', { name: 'Add', exact: true });
  const scope = header.getByRole('combobox', { name: 'Scope' });
  for (const width of [1440, 1024]) {
    await page.setViewportSize({ width, height: 900 });
    for (health of HEALTH) {
      await page.goto('/app-v2/?tab=knowledge&view=list');
      await expect(header).toContainText(health.line);
      // + Add stays on the header's first line, at its end.
      const [first, added, row] = await Promise.all([
        scope.boundingBox(),
        add.boundingBox(),
        header.boundingBox(),
      ]);
      expect(Math.abs(added!.y - first!.y)).toBeLessThan(24);
      expect(added!.x + added!.width).toBeGreaterThan(row!.x + row!.width - 90);
      // Two lines at most, beside the widest Scope there is.
      const pill = header.locator('.search-health');
      const widen = (width: string) =>
        scope.evaluate((node, to) => {
          (node as HTMLElement).style.width = to;
        }, width);
      await widen('240px');
      expect((await pill.boundingBox())!.height).toBeLessThan(52);
      await widen('');
      await assertNoOverflow(page);
      for (const appearance of ['light', 'dark'] as const) {
        await page.emulateMedia({ colorScheme: appearance });
        await screenshot(
          page,
          info,
          `knowledge-search-${health.name}-${width}-${appearance}`,
        );
      }
    }
  }
  health = HEALTH[1];
  await page.goto('/app-v2/?tab=knowledge');
  await header.getByRole('link', { name: 'Download', exact: true }).click();
  await expect(page).toHaveURL(
    /\/app-v2\/settings\/models#search-model-files$/,
  );
});

for (const appearance of ['light', 'dark'] as const) {
  test(`Activity says what a Dream Cycle run and each change did (${appearance})`, async ({
    page,
  }, info) => {
    test.skip(phone(info), 'phone-memory.spec.ts covers the phone.');
    await knowledge(page, 'seeded');
    await dreams(page, 'finished');
    await memoryChanges(page);
    await page.emulateMedia({ colorScheme: appearance });
    await page.goto('/app-v2/?tab=knowledge&view=activity');
    const cycle = page.getByRole('region', { name: 'Dream Cycle' });
    await cycle.getByRole('button', { name: 'Run Dream Cycle' }).click();
    await page
      .getByRole('alertdialog', { name: 'Run Dream Cycle now?' })
      .getByRole('button', { name: 'Run Dream Cycle' })
      .click();
    const runs = cycle.getByRole('list', { name: 'Dream Cycle runs' });
    await expect(runs.getByRole('listitem')).toHaveText([
      /^Tidied up.*1 merge · 1 new link$/,
      /^Nothing to tidy/,
    ]);
    // Announced, and shown once: as the first run in the list.
    await expect(
      page.getByRole('status').filter({ hasText: 'Tidied up' }),
    ).toHaveClass('visually-hidden');
    const changes = page.getByRole('region', { name: 'Memory changes' });
    await expect(changes.getByRole('listitem')).toHaveText([
      /^You undid a review/,
      /^You added or changed this/,
      /^Waiting for your review/,
      /^Dream Cycle replaced this with a newer memory/,
      /^You forgot what a document taught.*10 memories$/,
    ]);
    await assertNoOverflow(page);
    await screenshot(page, info, `knowledge-activity-words-${appearance}`);
    await accessibility(page, info, `knowledge-activity-${appearance}`);

    // The stored values are there for support, on request.
    await expect(changes).not.toContainText('user_modified');
    await changes
      .getByRole('button', { name: 'Details of Memory changes' })
      .click();
    await expect(changes).toContainText('user_modified · by manual');
    await screenshot(page, info, `knowledge-activity-details-${appearance}`);
  });
}

test('Documents joins the header’s views, under the longest search line (C1)', async ({
  page,
}, info) => {
  await knowledge(page, 'seeded');
  const longest = HEALTH.at(-1)!;
  await page.route('**/api/v1/knowledge/search-health', (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        state: longest.state,
        line: longest.line,
        detail: longest.detail,
        percent: null,
        action: longest.action,
      },
    }),
  );
  for (const width of phone(info) ? [390] : [1280, 768]) {
    await page.setViewportSize({ width, height: 844 });
    await page.goto('/app-v2/?tab=knowledge&view=documents');
    const views = page.getByRole('radiogroup', { name: 'Knowledge view' });
    await expect(views.getByRole('radio', { name: 'Documents' })).toBeChecked();
    if (!phone(info))
      for (const name of ['Memories', 'Documents', 'Review', 'Activity'])
        await expect(
          views.getByRole('radio', { name: new RegExp(`^${name}`) }),
        ).toBeInViewport({ ratio: 1 });
    // Said once, with its fix, whichever part of the page says it.
    await expect(page.getByText(longest.line)).toHaveCount(1);
    await expect(
      page.getByRole('link', { name: 'Rebuild', exact: true }),
    ).toBeInViewport({ ratio: 1 });
    await expect(page.getByText('Choose files…')).toBeVisible();
    // This profile has no library yet: it says what documents are for.
    await expect(
      page.getByRole('list', { name: 'Ways to use documents' }),
    ).toBeVisible();
    await assertNoOverflow(page);
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await screenshot(
        page,
        info,
        `knowledge-documents-header-${width}-${appearance}`,
      );
    }
  }
});

test('A document’s row keeps its buttons beside it, and its projects outside its own control', async ({
  page,
}, info) => {
  const row = (id: string, name: string, more = {}) => ({
    id,
    name,
    status: 'completed',
    stage: 'finalize',
    record_state: 'saved',
    index_current: null,
    index_total: null,
    extraction_current: null,
    extraction_total: null,
    updated_at: '2026-01-02T10:00:00+00:00',
    truncated: false,
    searchability: 'unknown',
    error_code: null,
    waiting: false,
    projects: [],
    ...more,
  });
  await page.route('**/api/v1/knowledge/documents?**', (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        revision: 'a'.repeat(64),
        availability: 'available',
        total: 3,
        next_cursor: null,
        items: [
          row('shared', 'Garden notes for the whole year.pdf', {
            projects: [
              { id: 'garden', name: 'Garden club' },
              { id: 'shed', name: 'Shed' },
            ],
          }),
          row('failed', 'Boiler manual.pdf', {
            status: 'failed',
            error_code: 'document_unreadable',
            projects: [{ id: 'shed', name: 'Shed' }],
          }),
          row('model', 'Lease.pdf', {
            status: 'failed',
            error_code: 'search_model_missing',
          }),
        ],
      },
    }),
  );
  await page.goto('/app-v2/?tab=knowledge&view=documents');
  // The sidebar links the project too.
  await expect(
    page
      .locator('[data-document-id="shared"]')
      .getByRole('link', { name: 'Garden club' }),
  ).toBeVisible();
  for (const id of ['shared', 'failed', 'model']) {
    const item = page.locator(`[data-document-id="${id}"]`);
    const buttons = item.getByRole('button');
    const boxes = [];
    for (const button of await buttons.all())
      boxes.push((await button.boundingBox())!);
    const name = (await item.locator('summary').boundingBox())!;
    // Its name leads to its page, and is easy to press on a phone.
    const link = item.getByRole('link', { name: /\.pdf$/ });
    await expect(link).toHaveAttribute('href', new RegExp(`[?&]doc=${id}$`));
    if (phone(info))
      expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    // One line of buttons, right of where the name starts.
    expect(boxes.length).toBeGreaterThan(0);
    const middles = boxes.map((box) => box.y + box.height / 2);
    expect(Math.max(...middles) - Math.min(...middles)).toBeLessThan(4);
    expect(Math.min(...boxes.map((box) => box.x))).toBeGreaterThan(name.x);
  }
  // A link in the row's text, not a card of its own.
  const model = page.getByRole('link', { name: 'Get the search model' });
  expect((await model.boundingBox())!.width).toBeLessThan(200);
  await page.setViewportSize({
    width: page.viewportSize()!.width,
    height: 1200,
  });
  await assertNoOverflow(page);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await screenshot(page, info, `knowledge-document-rows-${appearance}`);
    await accessibility(page, info, `knowledge-document-rows-${appearance}`);
  }
});

test('The uploads line waits until there is something to say, and Refresh sits beside Finished', async ({
  page,
}, info) => {
  let release = () => {};
  const loaded = new Promise<void>((resolve) => (release = resolve));
  await page.route('**/api/v1/documents/queue?**', async (route) => {
    await loaded;
    await route.fulfill({
      json: {
        schema_version: 1,
        revision: 'b'.repeat(64),
        availability: 'available',
        total: 1,
        next_cursor: null,
        items: [
          {
            id: 'client_done',
            batch_id: null,
            name: 'Garden notes.pdf',
            status: 'completed',
            stage: null,
            pause_requested: false,
            cancel_requested: false,
            attempt: null,
            index_current: null,
            index_total: null,
            extraction_current: null,
            extraction_total: null,
            error_code: null,
            revision: 'c'.repeat(64),
            document_count: 1,
            failed_count: 0,
          },
        ],
      },
    });
  });
  const asked = page.waitForRequest('**/api/v1/documents/queue?**');
  await page.goto('/app-v2/?tab=knowledge&view=documents');
  await asked;
  const queue = page.getByRole('region', { name: 'Document ingestion queue' });
  await expect(page.locator('.document-dropzone-input')).toBeAttached();
  await expect(queue).toHaveCount(0);
  release();
  const finished = queue.getByText('Finished · 1');
  await expect(finished).toBeVisible();
  await expect(queue.getByText(/being added/i)).toHaveCount(0);
  const refresh = queue.getByRole('button', { name: 'Refresh queue' });
  // Measured together: the page above it may still be settling.
  const offset = () =>
    queue.evaluate((region) => {
      const middle = (box: DOMRect) => box.y + box.height / 2;
      // The words themselves: the line's box can be taller than they are.
      const words = document.createRange();
      words.selectNodeContents(region.querySelector('summary')!);
      const button = region.querySelector('[aria-label="Refresh queue"]')!;
      return Math.abs(
        middle(words.getBoundingClientRect()) -
          middle(button.getBoundingClientRect()),
      );
    });
  await expect(refresh).toBeVisible();
  expect(await offset()).toBeLessThan(3);
  for (const appearance of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: appearance });
    await assertNoOverflow(page);
    await screenshot(page, info, `knowledge-uploads-finished-${appearance}`);
    await accessibility(page, info, `knowledge-uploads-finished-${appearance}`);
  }
  // Opened, its own buttons stand clear of Refresh.
  await finished.click();
  await expect(queue.getByText('Garden notes.pdf')).toBeVisible();
  expect(await offset()).toBeLessThan(3);
  await screenshot(page, info, 'knowledge-uploads-finished-open');
});
