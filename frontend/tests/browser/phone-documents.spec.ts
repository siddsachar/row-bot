import type { Locator, Page, TestInfo } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';
import { asPairedPhone, onPhone, PHONES } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';

// Knowledge › Documents on a phone (5.6 E2). The list is a stand-in the page
// is given, so no document stays in the server the other specs share; the
// project it is narrowed to is a saved one. Home's Knowledge row also says
// when search needs the person.

/** Garden club, a project with two memories of its own: its id. */
async function gardenClub(
  page: Page,
  state: 'seeded' | 'removed',
): Promise<string> {
  const response = await page.request.post(
    `/__kb2_fixture/knowledge/${state}`,
    { headers: fixtureHeaders() },
  );
  expect(response.ok(), await response.text()).toBe(true);
  return (await response.json()).project_id;
}

const saved = (
  id: string,
  name: string,
  status: string,
  project?: string,
  more: Record<string, unknown> = {},
) => ({
  id,
  name,
  status,
  stage: 'finalize',
  record_state: 'saved',
  index_current: null,
  index_total: null,
  extraction_current: null,
  extraction_total: null,
  updated_at: '2026-01-01T09:00:00+00:00',
  truncated: false,
  searchability: 'unknown',
  projects: project ? [{ id: project, name: 'Garden club' }] : [],
  ...more,
});

/** Answers the document list as the server does, by project and status. */
async function library(page: Page, items: ReturnType<typeof saved>[]) {
  await page.route('**/api/v1/knowledge/documents?*', (route) => {
    const asked = new URL(route.request().url()).searchParams;
    const project = asked.get('project');
    const status = asked.get('status');
    const found = items.filter(
      (item) =>
        (!status || item.status === status) &&
        (!project ||
          (project === 'general'
            ? !item.projects.length
            : item.projects.some(({ id }) => id === project))),
    );
    return route.fulfill({
      json: {
        schema_version: 1,
        revision: 'a'.repeat(64),
        items: found,
        total: found.length,
        next_cursor: null,
        availability: 'available',
      },
    });
  });
}

/** One document's own page (C2), with a summary, sections and a fact. */
async function documentPage(page: Page, item: ReturnType<typeof saved>) {
  const part = (items: object[]) => ({
    schema_version: 1,
    revision: 'a'.repeat(64),
    items,
    total: items.length,
    next_cursor: null,
    availability: 'available',
  });
  await page.route(`**/api/v1/knowledge/documents/${item.id}*`, (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        availability: 'available',
        document: item,
        extension: '.pdf',
        size_bytes: 482_000,
        created_at: '2026-01-01T09:00:00+00:00',
        completed_at: '2026-01-01T09:04:00+00:00',
        read_with: {
          model_ref: 'model:ollama:qwen3.8:27b',
          provider_id: 'ollama',
          execution_location: 'local',
          connection: '',
        },
        summary_id: 'summary-1',
        summary:
          'How the allotments are run: plots, watering, sheds and the yearly seed swap.',
        summary_truncated: false,
        sections: part([
          {
            index: 0,
            summary: 'Who looks after which plot.',
            truncated: false,
          },
          { index: 1, summary: 'When the water is on.', truncated: false },
        ]),
        facts: part([
          {
            id: 'fact-1',
            entity_type: 'fact',
            subject: 'Seed swap',
            description: 'It is held on the first Saturday of March.',
            updated_at: '2026-01-01T09:04:00+00:00',
            truncated: false,
            saved_state: 'saved',
            semantic_state: 'unknown',
          },
        ]),
      },
    }),
  );
}

const documents = (page: Page) =>
  page.getByRole('region', { name: 'Documents', exact: true });
const view = (page: Page, name: string | RegExp) =>
  page
    .getByRole('radiogroup', { name: 'Knowledge view' })
    .getByRole('radio', { name });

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
  await gardenClub(page, 'removed');
});

for (const phone of PHONES)
  test.describe(phone.name, () => {
    onPhone(phone);
    const width = phone.use.viewport.width;

    test.beforeEach(async ({ page }) => {
      await asPairedPhone(page);
    });

    test('Documents are one tap from Memories, follow Scope, and one that needs the person leads there from Review', async ({
      page,
    }, info) => {
      const project = await gardenClub(page, 'seeded');
      await library(page, [
        saved('doc-1', 'Allotment handbook 2026.pdf', 'completed', project),
        saved('doc-2', 'Seed swap minutes.docx', 'completed', project),
        saved('doc-3', 'Boiler manual.pdf', 'completed'),
        saved('doc-4', 'Old lease scan.pdf', 'failed', undefined, {
          error_code: 'parse_failed',
        }),
      ]);
      await page.goto('/app-v2/?tab=knowledge');
      await view(page, 'Documents').tap();
      const shown = documents(page);
      for (const name of [
        'Allotment handbook 2026.pdf',
        'Boiler manual.pdf',
        'Old lease scan.pdf',
      ])
        await expect(shown.getByText(name, { exact: true })).toBeVisible();
      // Adding more is one line, so the documents come first.
      const add = shown.locator('.document-dropzone');
      expect((await add.boundingBox())!.height).toBeLessThanOrEqual(64);
      await expect(shown.getByText('4 documents')).toBeVisible();
      await expect(
        shown.getByText('Seed swap minutes.docx', { exact: true }),
      ).toBeInViewport({ ratio: 1 });
      const picker = page.waitForEvent('filechooser');
      await add.tap();
      await picker;
      await bothLooks(page, info, `phone-documents-${width}`);
      await shown
        .getByRole('button', { name: 'Remove all documents…' })
        .scrollIntoViewIfNeeded();
      // One that couldn't be read: Retry and its bin on one line, under its words.
      const box = async (part: Locator) => (await part.boundingBox())!;
      const words = await box(shown.getByText(/^Row-Bot couldn't read this/));
      const retry = await box(
        shown.getByRole('button', { name: 'Retry Old lease scan.pdf' }),
      );
      const bin = await box(
        shown.getByRole('button', { name: 'Remove Old lease scan.pdf' }),
      );
      const middle = ({ y, height }: typeof bin) => y + height / 2;
      expect(retry.y).toBeGreaterThanOrEqual(words.y + words.height);
      expect(Math.abs(middle(retry) - middle(bin))).toBeLessThanOrEqual(2);
      expect(retry.x + retry.width).toBeLessThanOrEqual(bin.x);
      await bothLooks(page, info, `phone-documents-end-${width}`);

      // A project's documents only.
      await page.getByRole('button', { name: /^Scope: / }).tap();
      await page
        .getByRole('menuitem', { name: 'Garden club' })
        .or(page.getByRole('menuitemradio', { name: 'Garden club' }))
        .tap();
      await expect(shown.getByText('Documents in Garden club')).toBeVisible();
      await expect(
        shown.getByText('Seed swap minutes.docx', { exact: true }),
      ).toBeVisible();
      await expect(
        shown.getByText('Boiler manual.pdf', { exact: true }),
      ).toHaveCount(0);
      // It removes the whole library's, so it isn't under one project's.
      await expect(
        shown.getByRole('button', { name: 'Remove all documents…' }),
      ).toHaveCount(0);
      await bothLooks(page, info, `phone-documents-project-${width}`);

      // Review names the one that couldn't be read, whatever the project.
      await view(page, /^Review/).tap();
      // A memory's name has its line; its type and time are under it.
      const unsure = page.getByRole('group', { name: 'Ana Ruiz' });
      const name = (await unsure
        .getByText('Ana Ruiz', { exact: true })
        .boundingBox())!;
      const kind = (await unsure.getByText(/^Person · /).boundingBox())!;
      expect(kind.y).toBeGreaterThanOrEqual(name.y + name.height);
      const needs = page.getByRole('region', {
        name: 'Documents that need you',
      });
      await expect(needs).toContainText('Old lease scan.pdf');
      await needs.scrollIntoViewIfNeeded();
      await bothLooks(page, info, `phone-documents-review-${width}`);
      await needs.getByRole('button', { name: 'Open Documents' }).tap();
      await expect(view(page, 'Documents')).toBeChecked();
      await expect(
        shown.getByText('Seed swap minutes.docx', { exact: true }),
      ).toBeVisible();
      await accessibility(page, info, `phone-documents-${width}`);
    });

    test('A document’s page fills the phone, and the bar above it is the one way back to its row', async ({
      page,
    }, info) => {
      const project = await gardenClub(page, 'seeded');
      const handbook = saved(
        'doc-1',
        'Allotment handbook 2026.pdf',
        'completed',
        project,
      );
      await library(page, [
        ...Array.from({ length: 12 }, (_, index) =>
          saved(`other-${index}`, `Minutes ${index + 1}.docx`, 'completed'),
        ),
        handbook,
      ]);
      await documentPage(page, handbook);
      await page.goto('/app-v2/?tab=knowledge&view=documents');
      const row = documents(page).getByRole('link', {
        name: handbook.name,
        exact: true,
      });
      await row.scrollIntoViewIfNeeded();
      await row.tap();
      await expect(page).toHaveURL(/[?&]doc=doc-1/);
      const opened = page.getByRole('region', {
        name: handbook.name,
        exact: true,
      });
      // It starts at its top, however far down the list its row was.
      await expect(
        opened.getByRole('heading', { name: handbook.name, exact: true }),
      ).toBeInViewport({ ratio: 1 });
      await expect(
        opened.getByText(/^How the allotments are run/),
      ).toBeVisible();
      await expect(
        page.getByRole('radiogroup', { name: 'Knowledge view' }),
      ).toHaveCount(0);
      // The tab bar's Home is not a way back; the bar above has just the one.
      await expect(page.locator('.phone-home-back')).toHaveText('Documents');
      const back = page.getByRole('button', { name: 'Documents', exact: true });
      await expect(back).toHaveCount(1);
      expect((await back.boundingBox())!.height).toBeGreaterThanOrEqual(44);
      await bothLooks(page, info, `phone-document-page-${width}`);
      await accessibility(page, info, `phone-document-page-${width}`);
      await back.tap();
      await expect(page).not.toHaveURL(/[?&]doc=/);
      await expect(row).toBeInViewport({ ratio: 1 });
      // The phone's own Back closes it too.
      await row.tap();
      await expect(opened).toBeVisible();
      await page.goBack();
      await expect(row).toBeVisible();
      await expect(opened).toHaveCount(0);
    });

    test('Home’s Knowledge row says when search needs its model, in full, and still opens Knowledge', async ({
      page,
    }, info) => {
      const search = {
        schema_version: 1,
        state: 'needs_model',
        line: 'Search needs the rest of its model (671 MB in all).',
        detail: '',
        percent: null,
        action: {
          kind: 'download',
          label: 'Download',
          href: '/settings/models#search-model-files',
        },
      };
      // Home's row reads it with the counts; Knowledge's own header by itself.
      await page.route('**/api/v1/knowledge/at-a-glance', async (route) => {
        const response = await route.fetch();
        const glance = await response.json();
        await route.fulfill({ response, json: { ...glance, search } });
      });
      await page.route('**/api/v1/knowledge/search-health', (route) =>
        route.fulfill({ json: search }),
      );
      await page.goto('/app-v2/');
      const row = page.getByRole('button', {
        name: /^Open Knowledge: .*Search needs the rest of its model \(671 MB in all\)$/,
      });
      await row.scrollIntoViewIfNeeded();
      await bothLooks(page, info, `phone-home-search-${width}`);
      await row.tap();
      await expect(page).toHaveURL(/tab=knowledge/);
      await expect(
        page.getByRole('link', { name: 'Download', exact: true }),
      ).toBeVisible();
    });

    test('With nothing saved yet, Add documents opens the file picker over what documents are for', async ({
      page,
    }, info) => {
      await library(page, []);
      await page.route('**/api/v1/knowledge/graph?*', async (route) => {
        const response = await route.fetch();
        const graph = await response.json();
        await route.fulfill({
          response,
          json: {
            ...graph,
            nodes: [],
            edges: [],
            total_entities: 0,
            saved_entities: 0,
          },
        });
      });
      await page.goto('/app-v2/?tab=knowledge');
      const picker = page.waitForEvent('filechooser');
      await page.getByRole('button', { name: 'Add documents' }).tap();
      await picker;
      await expect(
        documents(page).getByRole('list', { name: 'Ways to use documents' }),
      ).toBeVisible();
      await bothLooks(page, info, `phone-documents-empty-${width}`);
    });
  });
