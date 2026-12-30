import { act, fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactElement } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, onTestFinished, vi } from 'vitest';
import type {
  EntitySummaryPage,
  KnowledgeSettingsSnapshot,
  SettingsSnapshot,
} from '../../api/types';
import MemorySettings, { type KnowledgeMaintenanceIO } from './MemorySettings';
import { PHONE_LAYOUT } from '../../ui/use-media';
import {
  SettingsDraftOwner,
  type SettingsMutationIO,
} from './SettingsSnapshotPanels';

const catalogRevision = 'b'.repeat(64);

const snapshot: KnowledgeSettingsSnapshot = {
  availability: 'available',
  memory_available: true,
  memory_enabled: true,
  entities: 599,
  relations: 956,
  entity_types: [
    { kind: 'fact', count: 411 },
    { kind: 'person', count: 23 },
  ],
  connected_components: 60,
  largest_component: 538,
  isolated_entities: 57,
  status_counts: { active: 597, needs_review: 0, superseded: 0, archived: 2 },
};

function catalog(
  availability: EntitySummaryPage['availability'] = 'available',
): EntitySummaryPage {
  return {
    schema_version: 1,
    revision: catalogRevision,
    availability,
    total: availability === 'available' ? 599 : null,
    next_cursor: null,
    items: [],
  };
}

function pending<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}

/** A phone-width window, as `usePhone` reads it, for the rest of the test. */
function onPhoneWidth() {
  const media = vi.mocked(window.matchMedia);
  const original = media.getMockImplementation();
  media.mockImplementation(
    (query: string) =>
      ({
        matches: query === PHONE_LAYOUT,
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
      }) as unknown as MediaQueryList,
  );
  onTestFinished(() => {
    media.mockImplementation(original!);
  });
}

/** The page, as Settings shows it. */
const show = (page: ReactElement) =>
  render(<MemoryRouter>{page}</MemoryRouter>);

/** Saved settings nothing here changes. */
const idle = (page: SettingsMutationIO['page']): SettingsMutationIO => ({
  revision: 'saved-a',
  page,
  review: vi.fn(),
  execute: vi.fn(),
  receipt: vi.fn(),
  drafts: new SettingsDraftOwner(),
  onSnapshot: vi.fn(),
});

const documents = {
  availability: 'available',
  indexed_documents: 3,
  processing_model: null,
  embedding: { provider: 'local' },
  local_runtime: { state: 'ready', detail: '' },
} as unknown as SettingsSnapshot['documents'];

it.each(['computer', 'phone'])(
  'keeps only switches, with one row to what Row-Bot knows, on a %s',
  async (device) => {
    if (device === 'phone') onPhoneWidth();
    show(
      <MemorySettings
        snapshot={snapshot}
        documents={documents}
        documentsMutation={idle('documents')}
        models={[
          { model_ref: 'model:local:one', label: 'One', available: true },
        ]}
        loadCatalog={async () => catalog()}
      />,
    );
    await act(async () => undefined);
    expect(screen.getByText('599 memories')).toBeVisible();
    expect(screen.getByText('3 documents in search')).toBeVisible();
    // The whole row opens Home › Knowledge, with what it holds as its description.
    const known = screen.getByRole('link', {
      name: 'Your memories and documents',
    });
    expect(known).toHaveAttribute('href', '/?tab=knowledge');
    expect(known).toHaveAccessibleDescription(
      'Browse, search, add, import, review and export them in Knowledge.',
    );
    expect(
      screen.getByRole('switch', { name: 'Remember and recall' }),
    ).toBeChecked();
    // What reads documents, and where the search model is set.
    const reading = screen.getByRole('region', { name: 'Documents' });
    expect(
      within(reading).getByRole('combobox', { name: 'Read documents with' }),
    ).toBeVisible();
    expect(reading).toHaveTextContent(
      /A model that isn't on this computer is sent the text/,
    );
    expect(
      within(reading).getByRole('link', { name: 'Open in Models' }),
    ).toHaveAttribute('href', '/settings/models#search-model');
    // Doing things with them, and how they link, is Knowledge's.
    for (const name of ['Import memories', 'Review memory', 'Add memory'])
      expect(screen.queryByRole('button', { name })).toBeNull();
    expect(screen.queryByText(/956 links/)).toBeNull();
    expect(screen.queryByRole('searchbox')).toBeNull();
    expect(screen.queryByRole('list')).toBeNull();
  },
);

it('says a switched-off memory is paused, with its memories kept', () => {
  show(<MemorySettings snapshot={{ ...snapshot, memory_enabled: false }} />);
  expect(screen.getByText('Memory paused')).toBeVisible();
  const memory = screen.getByRole('switch', { name: 'Remember and recall' });
  expect(memory).not.toBeChecked();
  expect(memory).toHaveAccessibleDescription(
    /your memories are kept\. What you say while it’s off is never read for memories later\. Row-Bot always asks you before turning it back on, even on Hands-off\.$/,
  );
});

it('sends Remove all documents to Knowledge, where it is reviewed', () => {
  show(<MemorySettings snapshot={snapshot} />);
  fireEvent.click(screen.getByText('Danger zone'));
  expect(screen.getByRole('link', { name: 'Open Documents' })).toHaveAttribute(
    'href',
    '/?tab=knowledge&view=documents',
  );
});

it('saves the Memory switch on one click with its exact reviewed request', async () => {
  const saved = { revision: 'saved-b' } as SettingsSnapshot;
  const mutation = {
    revision: 'saved-a',
    page: 'knowledge',
    review: vi.fn<SettingsMutationIO['review']>(async (request) => ({
      schema_version: 1,
      operation: 'settings.update',
      settings_revision: request.settings_revision,
      page: request.page,
      field: request.field,
      value_summary: 'disabled',
      secret: false,
      action_digest: 'd'.repeat(64),
      review_id: 'review-memory',
    })),
    execute: vi.fn<SettingsMutationIO['execute']>(
      async (_request, _review, commandId) => ({
        command_id: commandId,
        status: 'completed',
        settings_revision: 'saved-b',
        snapshot: saved,
      }),
    ),
    receipt: vi.fn<SettingsMutationIO['receipt']>(),
    drafts: new SettingsDraftOwner(),
    onSnapshot: vi.fn(),
  } satisfies SettingsMutationIO;
  show(<MemorySettings snapshot={snapshot} settingsMutation={mutation} />);
  fireEvent.click(screen.getByRole('switch', { name: 'Remember and recall' }));
  await act(async () => undefined);
  expect(mutation.review).toHaveBeenCalledWith({
    settings_revision: 'saved-a',
    page: 'knowledge',
    field: 'memory_enabled',
    value: false,
  });
  expect(mutation.execute).toHaveBeenCalledTimes(1);
  expect(mutation.execute.mock.calls[0][0]).toEqual(
    mutation.review.mock.calls[0][0],
  );
  expect(mutation.onSnapshot).toHaveBeenCalledWith(saved);
});

it('stops waiting for a Memory switch that was cut short and shows what is saved now', async () => {
  const now = { revision: 'saved-now' } as SettingsSnapshot;
  const mutation = {
    revision: 'saved-a',
    page: 'knowledge',
    review: vi.fn<SettingsMutationIO['review']>(async (request) => ({
      schema_version: 1,
      operation: 'settings.update',
      settings_revision: request.settings_revision,
      page: request.page,
      field: request.field,
      value_summary: 'disabled',
      secret: false,
      action_digest: 'd'.repeat(64),
      review_id: 'review-memory',
    })),
    execute: vi
      .fn<SettingsMutationIO['execute']>()
      .mockRejectedValue(new Error('response lost')),
    receipt: vi
      .fn<SettingsMutationIO['receipt']>()
      .mockRejectedValue({ code: 'operation_cut_short' }),
    refreshSnapshot: vi.fn(async () => now),
    drafts: new SettingsDraftOwner(),
    onSnapshot: vi.fn(),
  } satisfies SettingsMutationIO;
  show(<MemorySettings snapshot={snapshot} settingsMutation={mutation} />);
  fireEvent.click(screen.getByRole('switch', { name: 'Remember and recall' }));
  fireEvent.click(await screen.findByRole('button', { name: /^Check/ }));
  expect(await screen.findByText(/This was cut short/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /^Check/ })).toBeNull();
  expect(
    screen.getByRole('switch', { name: 'Remember and recall' }),
  ).toBeEnabled();
  expect(mutation.onSnapshot).toHaveBeenCalledWith(now);
});

it('Delete all reads the saved catalog itself and runs the reviewed deletion', async () => {
  const read = pending<EntitySummaryPage>();
  const review = {
    schema_version: 1 as const,
    action: 'knowledge.delete_all' as const,
    catalog_revision: catalogRevision,
    targets: [],
    entity_count: 599,
    side_effects: ['entities' as const],
    action_digest: 'c'.repeat(64),
    review_id: 'd'.repeat(64),
    vault: {
      folder: 'Kept notes',
      notes: ['Ada'],
      notes_count: 1,
      unsynced: ['Bob'],
      unsynced_count: 1,
      whole: [],
      whole_count: 0,
      away: [],
      away_count: 0,
      synced: [],
      synced_count: 0,
    },
  };
  const maintenance: KnowledgeMaintenanceIO = {
    review: vi.fn(async () => review),
    execute: vi.fn(async (_review, commandId) => ({
      command_id: commandId,
      status: 'completed' as const,
      action: 'knowledge.delete_all' as const,
      deleted: [],
      stale: [],
      missing: [],
      cleanup: {},
      code: null,
    })),
    receipt: vi.fn(),
  };
  const onMutation = vi.fn();
  show(
    <MemorySettings
      snapshot={snapshot}
      loadCatalog={() => read.promise}
      maintenance={maintenance}
      onMutation={onMutation}
    />,
  );
  const deleteAll = screen.getByRole('button', {
    name: 'Delete all memories (599)',
  });
  // It is bound to the exact saved catalog, so it waits for that read.
  expect(deleteAll).toBeDisabled();
  await act(async () => read.resolve(catalog()));
  expect(deleteAll).toBeEnabled();
  fireEvent.click(deleteAll);
  await act(async () => undefined);
  expect(maintenance.review).toHaveBeenCalledWith(
    'knowledge.delete_all',
    catalogRevision,
    [],
  );
  const confirm = screen.getByRole('region', {
    name: 'Reviewed memory deletion',
  });
  expect(confirm).toHaveTextContent('599 memories will be removed.');
  expect(confirm).toHaveTextContent(/are kept in “Kept notes”.*: Ada\./);
  expect(confirm).toHaveTextContent(
    /they stay in your vault with the deleted text until you delete them: Bob\./,
  );
  fireEvent.click(
    within(confirm).getByRole('button', { name: 'Confirm permanent deletion' }),
  );
  await act(async () => undefined);
  expect(maintenance.execute).toHaveBeenCalledWith(review, expect.any(String));
  expect(onMutation).toHaveBeenCalledOnce();
});

it.each(['missing', 'unavailable'] as const)(
  'keeps Delete all off while the saved catalog is %s',
  async (availability) => {
    const maintenance: KnowledgeMaintenanceIO = {
      review: vi.fn(),
      execute: vi.fn(),
      receipt: vi.fn(),
    };
    show(
      <MemorySettings
        snapshot={snapshot}
        loadCatalog={async () => catalog(availability)}
        maintenance={maintenance}
      />,
    );
    await act(async () => undefined);
    expect(
      screen.getByRole('button', { name: 'Delete all memories (599)' }),
    ).toBeDisabled();
  },
);
