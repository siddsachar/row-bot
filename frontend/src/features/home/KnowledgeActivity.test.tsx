import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import type { KnowledgeMemoryChange } from '../../api/types';
import type { KnowledgeDreamRun } from './activity-words';
import KnowledgeActivity from './KnowledgeActivity';

const run = (changes: Partial<KnowledgeDreamRun> = {}): KnowledgeDreamRun => ({
  timestamp: '2026-12-22T03:00:00Z',
  summary: '0 merge(s), 0 enrichment(s), 0 inference(s), in 9s',
  merges: [],
  enrichments: [],
  inferred_relations: [],
  errors: [],
  ...changes,
});
const merge = {
  survivor_subject: 'User',
  duplicate_subject: 'Me',
  score: 0.9,
};
const link = {
  source_subject: 'User',
  target_subject: 'Alpha project',
  relation_type: 'works_on',
  confidence: 0.8,
  evidence: 'Said so in chat',
};
/** Two hours ago, whatever day it is: one case below looks for "ago". */
const recently = new Date(Date.now() - 2 * 3_600_000).toISOString();
const change = (
  changes: Partial<KnowledgeMemoryChange> = {},
): KnowledgeMemoryChange => ({
  timestamp: recently,
  action: 'user_modified',
  actor: 'manual',
  old_status: '',
  new_status: 'active',
  subjects: ['Alpha project'],
  additional_subjects: 0,
  reason: 'high_authority_update',
  ...changes,
});

function show({
  runs = [],
  changes = [],
}: {
  runs?: KnowledgeDreamRun[];
  changes?: KnowledgeMemoryChange[];
}) {
  const loadChanges = async () => ({
    schema_version: 1 as const,
    availability: 'available' as const,
    items: changes,
  });
  render(
    <KnowledgeActivity
      loadChanges={loadChanges}
      refreshKey="one"
      dream={{ available: true, enabled: true, state: 'idle', message: '' }}
      dreamRuns={runs}
      onDream={() => {}}
    />,
  );
}
const row = (list: HTMLElement) => within(list).getByRole('listitem');
const runRow = () =>
  row(screen.getByRole('list', { name: 'Dream Cycle runs' }));

/** Codes and counts written for a log, not for a person. */
const INTERNAL =
  /\(s\)|_|authority|unknown|User modified|Status:|enrichment|inference|exception/i;

describe('Dream Cycle runs in plain words', () => {
  it.each<[string, Partial<KnowledgeDreamRun>, string, string[]]>([
    [
      'changed memories',
      { merges: [merge], inferred_relations: [link], insights: 1 },
      'Tidied up',
      ['1 merge · 1 new link · 1 new insight'],
    ],
    [
      'only replaced memories or cleared links',
      { replaced: 2, links_weakened: 1, links_removed: 3 },
      'Tidied up',
      [
        '2 replaced by newer memories · 1 old link weakened · 3 old links removed',
      ],
    ],
    ['found nothing', {}, 'Nothing to tidy', []],
    [
      'waits for more memories',
      {
        summary:
          'Skipped — waits for 20 saved memories; there are 5 so far; prepared 2 for tomorrow',
        prepared: 2,
      },
      'Nothing to tidy',
      [
        '2 prepared for tomorrow',
        'Waits for 20 saved memories; there are 5 so far.',
      ],
    ],
    [
      "couldn't back up first",
      {
        summary:
          'Skipped — memory could not be backed up first; it will try again next night',
        errors: [
          'Skipped: memory could not be backed up before the first whole-graph cycle',
        ],
      },
      "Couldn't finish",
      [
        "Your memories couldn't be backed up first. Dream Cycle tries again the next night.",
      ],
    ],
    [
      'failed',
      {
        errors: [
          'Compare error: ReadTimeout(host_exception)',
          'Compare error: ReadTimeout(host_exception)',
          'Insights LLM call failed: ReadTimeout',
        ],
      },
      "Couldn't finish",
      [
        "Some repeated memories couldn't be compared.",
        "New insights couldn't be written.",
      ],
    ],
    [
      'changed memories, with one part failing',
      { merges: [merge], errors: ['Infer error: ReadTimeout'] },
      'Tidied up',
      ['1 merge · 1 problem', "Some memories couldn't be linked."],
    ],
    [
      'failed in a way with no words yet',
      { errors: ['KeyError: some_field'] },
      "Couldn't finish",
      ['Something went wrong.'],
    ],
  ])('a run that %s', (_, changes, title, lines) => {
    show({ runs: [run(changes)] });
    expect(within(runRow()).getByText(title)).toBeVisible();
    for (const line of lines) expect(runRow()).toHaveTextContent(line);
    expect(runRow().textContent).not.toMatch(INTERNAL);
  });

  it('keeps the stored summary and errors under Details', async () => {
    const user = userEvent.setup();
    show({ runs: [run({ errors: ['Infer error: ReadTimeout'] })] });
    expect(runRow()).not.toHaveTextContent('ReadTimeout');
    const details = screen.getByRole('button', {
      name: 'Details of Dream Cycle',
    });
    await user.click(details);
    expect(runRow()).toHaveTextContent(
      '0 merge(s), 0 enrichment(s), 0 inference(s), in 9s',
    );
    expect(runRow()).toHaveTextContent('Infer error: ReadTimeout');
    await user.click(details);
    expect(runRow()).not.toHaveTextContent('ReadTimeout');
  });

  it('offers no Details before a run or a change', async () => {
    show({});
    expect(await screen.findByText('No recent memory changes.')).toBeVisible();
    expect(screen.queryByRole('button', { name: /^Details/ })).toBeNull();
  });
});

describe('memory changes in plain words', () => {
  it.each<[Partial<KnowledgeMemoryChange>, string, string]>([
    [{}, 'You added or changed this', 'Alpha project'],
    [
      { reason: 'manual_memory_tool_update' },
      'Changed in a chat',
      'Alpha project',
    ],
    [
      {
        action: 'changed_in_chat',
        actor: 'chat',
        reason: 'memory_tool_update',
      },
      'Changed in a chat',
      'Alpha project',
    ],
    [
      {
        action: 'set_status',
        old_status: 'active',
        new_status: 'archived',
        reason: 'Archived from Knowledge UI',
      },
      'You archived this',
      'Alpha project',
    ],
    [
      {
        action: 'set_status',
        old_status: 'active',
        new_status: 'needs_review',
        reason: 'Marked in a chat',
      },
      'You held this for review',
      'Alpha project',
    ],
    [
      {
        action: 'set_status',
        old_status: 'needs_review',
        reason: 'Hold for review undone',
      },
      'You undid a hold for review',
      'Alpha project',
    ],
    [
      {
        action: 'set_status',
        actor: 'extraction',
        new_status: 'needs_review',
        reason: 'Two chats named a different organiser.',
      },
      'Waiting for your review',
      'Alpha projectTwo chats named a different organiser.',
    ],
    [
      {
        action: 'supersede',
        actor: 'dream_cycle',
        new_status: 'superseded',
        subjects: ['Old plan', 'New plan'],
        reason: 'A newer memory changes this one (Dream Cycle)',
      },
      'Dream Cycle replaced this with a newer memory',
      'Old plan → New plan',
    ],
    [
      {
        action: 'supersede',
        actor: 'extraction',
        new_status: 'superseded',
        subjects: ['Old plan', 'New plan'],
      },
      'Replaced by a newer memory',
      'Old plan → New plan',
    ],
    [
      { action: 'review', actor: 'review', additional_subjects: 4 },
      "You approved a review's changes",
      'Alpha project +4 more',
    ],
    [
      {
        action: 'review_undo',
        actor: 'review',
        reason: 'The review was undone',
      },
      'You undid a review',
      'Alpha project',
    ],
    [
      { action: 'import', actor: 'import', reason: 'Imported from Hermes' },
      'You imported memories',
      'Imported from Hermes',
    ],
    [
      { action: 'import_undo', actor: 'import' },
      'You undid an import',
      'Alpha project',
    ],
    // Memories deleted since have no names left: how many, not "Saved memory" thrice.
    [
      {
        action: 'forgotten_by_source',
        subjects: ['Saved memory', 'Saved memory', 'Saved memory'],
        additional_subjects: 7,
        reason: 'Forgot what Row-Bot learned from this document',
      },
      'You forgot what a document taught',
      '10 memories',
    ],
    [
      { action: 'forget_undone', reason: 'The forget was undone' },
      'You brought back forgotten memories',
      'Alpha project',
    ],
    [
      { action: 'forget_copy_deleted', subjects: [] },
      'You deleted the copy kept for Undo',
      'ago',
    ],
    [
      { action: 'wiki_import', actor: 'wiki', reason: 'external_vault_edit' },
      'You changed this in your vault',
      'Alpha project',
    ],
    [{ action: 'some_new_action' }, 'Memory changed', 'Alpha project'],
  ])('%o', async (changes, title, about) => {
    show({ changes: [change(changes)] });
    const log = screen.getByRole('region', { name: 'Memory changes' });
    expect(await within(log).findByText(title)).toBeVisible();
    expect(row(log)).toHaveTextContent(about);
    expect(row(log).textContent).not.toMatch(INTERNAL);
  });

  it('keeps the stored values under Details', async () => {
    const user = userEvent.setup();
    show({ changes: [change()] });
    await user.click(
      await screen.findByRole('button', { name: 'Details of Memory changes' }),
    );
    expect(
      screen.getByText(
        'user_modified · by manual · unknown → active · high_authority_update',
      ),
    ).toBeVisible();
  });
});
