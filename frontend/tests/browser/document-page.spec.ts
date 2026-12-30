import type { Page } from '@playwright/test';
import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
} from './evidence';

// A document's own page (5.6 C2) in each of its states: read in full, being
// read, removed and failed. Synthetic documents only, served by the test.

const base = {
  id: 'guide',
  name: 'Coastal bird guide.pdf',
  status: 'completed',
  stage: 'finalize',
  record_state: 'saved',
  index_current: 41,
  index_total: 41,
  extraction_current: 9,
  extraction_total: 9,
  updated_at: '2026-01-02T09:00:00+00:00',
  truncated: false,
  searchability: 'unknown',
  error_code: null,
  projects: [{ id: 'garden', name: 'Garden club' }],
  waiting: false,
  batch_id: null,
};
const list = (items: object[], total = items.length) => ({
  schema_version: 1,
  revision: 'r'.repeat(64),
  items,
  total,
  next_cursor: null,
  availability: 'available',
});
const SECTIONS = [
  'How the guide is arranged: birds of the shore first, then the marshes, then the hills behind them.',
  'Waders of the shore. Oystercatchers and redshanks feed as the tide goes out, and roost together at high water.',
  'Herons and egrets. Grey herons nest in tall trees from February, often in the same nests each year.',
  'Where to watch: the north hide faces the morning sun, so the light is better after noon.',
].map((summary, index) => ({ index, summary, truncated: false }));
const FACTS = [
  ['Grey heron', 'Nests in tall trees from February, often in the same nest.'],
  ['Oystercatcher', 'Feeds on mussels and cockles as the tide goes out.'],
  ['Redshank', 'Roosts with other waders at high water.'],
  ['North hide', 'Faces the morning sun; the light is better after noon.'],
  ['Little egret', 'Has nested on this coast since 1996.'],
].map(([subject, description], index) => ({
  id: `fact-${index}`,
  entity_type: 'fact',
  subject,
  description,
  updated_at: '',
  truncated: false,
  saved_state: 'saved',
  semantic_state: 'unknown',
}));
const read = {
  schema_version: 1,
  availability: 'available',
  document: base,
  extension: '.pdf',
  size_bytes: 2_400_000,
  created_at: '2026-01-02T08:40:00+00:00',
  completed_at: '2026-01-02T09:00:00+00:00',
  read_with: {
    model_ref: 'model:ollama:qwen3.8:27b',
    provider_id: 'ollama',
    execution_location: 'local',
    connection: '',
  },
  summary_id: 'guide-summary',
  summary:
    'A field guide to the birds of one stretch of coast, from the shore to the hills behind it. It describes 64 species with where and when each is seen, what it eats and how to tell it from its neighbours.\n\nThe last chapter lists the hides and paths, with the best time of day and state of the tide for each.',
  summary_truncated: false,
  sections: list(SECTIONS),
  facts: list(FACTS),
};
const nothing = {
  read_with: null,
  summary_id: '',
  summary: '',
  sections: list([]),
  facts: list([]),
};
const STATES = {
  read,
  reading: {
    ...read,
    document: { ...base, status: 'extracting', extraction_current: 3 },
    completed_at: '',
    summary_id: '',
    summary: '',
    read_with: null,
    sections: list(SECTIONS.slice(0, 3)),
    facts: list([]),
  },
  removed: {
    ...read,
    ...nothing,
    document: { ...base, record_state: 'removed', projects: [] },
  },
  failed: {
    ...read,
    ...nothing,
    document: { ...base, status: 'failed', error_code: 'parse_failed' },
    completed_at: '',
  },
};

async function open(page: Page, state: keyof typeof STATES) {
  await page.route(/\/knowledge\/documents\/guide(\?|$)/, (route) =>
    route.fulfill({ json: STATES[state] }),
  );
  await page.goto('/app-v2/?tab=knowledge&view=documents&doc=guide');
  const document = page.getByRole('region', { name: base.name, exact: true });
  await expect(
    document.getByRole('heading', { name: base.name, exact: true }),
  ).toBeVisible();
  return document;
}

for (const state of ['read', 'reading', 'removed', 'failed'] as const)
  test(`A document's page: ${state}`, async ({ page }, info) => {
    const width = page.viewportSize()!.width;
    await page.setViewportSize({ width, height: width < 700 ? 1700 : 1300 });
    const document = await open(page, state);
    const sections = document.getByRole('region', { name: /^Sections/ });
    const facts = document.getByRole('region', { name: /^Facts found/ });
    if (state === 'read') {
      await expect(
        document.getByText('Read with qwen3.8:27b on this computer'),
      ).toBeVisible();
      await expect(sections.getByRole('listitem')).toHaveCount(4);
      await expect(facts.getByRole('listitem')).toHaveCount(5);
    } else await expect(facts).toHaveCount(0);
    if (state === 'reading') {
      await expect(
        document.getByText('Finding knowledge 3 of 9'),
      ).toBeVisible();
      await expect(sections.getByRole('listitem')).toHaveCount(3);
    }
    if (state === 'removed') {
      await expect(
        document.getByText('Removed', { exact: true }),
      ).toBeVisible();
      await expect(sections).toHaveCount(0);
      await expect(document.getByRole('toolbar')).toBeHidden();
    }
    if (state === 'failed')
      await expect(document.getByText(/couldn't read this file/)).toBeVisible();
    // The page sits just under its one way back, Home's bar, with no empty band.
    if (width < 700) {
      const back = page.getByRole('button', { name: 'Documents', exact: true });
      await expect(back).toHaveCount(1);
      const bar = (await back.boundingBox())!;
      const heading = (await document
        .getByRole('heading', { name: base.name, exact: true })
        .boundingBox())!;
      expect(heading.y - bar.y - bar.height).toBeLessThan(24);
    }
    for (const appearance of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: appearance });
      await assertNoOverflow(page);
      await screenshot(page, info, `document-page-${state}-${appearance}`);
      await accessibility(page, info, `document-page-${state}-${appearance}`);
    }
  });
