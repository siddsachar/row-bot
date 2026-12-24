import type { Page } from '@playwright/test';

// Knowledge › Activity's stand-ins: Dream Cycle without a model, and one
// change of each common kind in the memory log. Synthetic memories only.

const HOUR = 3_600_000;

/** Dream Cycle's runs, newest first, as Monitor's journal keeps them. */
const EARLIER_RUN = {
  summary: '0 merge(s), 0 enrichment(s), 0 inference(s), in 9s',
  merges: [],
  enrichments: [],
  inferred_relations: [],
  errors: [],
};
export const DREAM_RUNS = {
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
  unchanged: {
    ...EARLIER_RUN,
    summary: '0 merge(s), 0 enrichment(s), 0 inference(s), in 6s',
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
export async function dreams(page: Page, outcome: keyof typeof DREAM_RUNS) {
  let ran = false;
  const run = DREAM_RUNS[outcome];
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

/** The memory log, as the server sends what it stores, newest first. */
export async function memoryChanges(page: Page) {
  const change = (hours: number, over: Record<string, unknown>) => ({
    timestamp: new Date(Date.now() - hours * HOUR).toISOString(),
    action: 'user_modified',
    actor: 'manual',
    old_status: '',
    new_status: 'active',
    subjects: ['Book Club'],
    additional_subjects: 0,
    reason: 'high_authority_update',
    ...over,
  });
  await page.route('**/api/v1/knowledge/change-log', (route) =>
    route.fulfill({
      json: {
        schema_version: 1,
        availability: 'available',
        items: [
          change(1, {
            action: 'review_undo',
            actor: 'review',
            new_status: '',
            additional_subjects: 4,
            reason: 'The review was undone',
          }),
          change(2, {}),
          change(5, {
            action: 'set_status',
            actor: 'extraction',
            old_status: 'active',
            new_status: 'needs_review',
            subjects: ['Ana Ruiz'],
            reason: 'Two chats named a different organiser.',
          }),
          change(14, {
            action: 'supersede',
            actor: 'dream_cycle',
            old_status: 'active',
            new_status: 'superseded',
            subjects: ['Old garden plan', 'New garden plan'],
            reason: 'A newer memory changes this one (Dream Cycle)',
          }),
          change(30, {
            action: 'forgotten_by_source',
            new_status: '',
            subjects: ['Saved memory', 'Saved memory', 'Saved memory'],
            additional_subjects: 7,
            reason: 'Forgot what Row-Bot learned from this document',
          }),
        ],
      },
    }),
  );
}
