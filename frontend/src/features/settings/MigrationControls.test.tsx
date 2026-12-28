import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type {
  MigrationApplyCommand,
  MigrationApplyReceipt,
  MigrationApplyReviewRequest,
  MigrationPreview,
} from '../../api/types';
import { OverlayProvider } from '../../ui/overlays';
import type { MemoryImportIO } from '../knowledge/memory-import-io';
import { MigrationControls } from './MigrationControls';

const summary = {
  total: 2,
  selected: 1,
  ready: 1,
  migrated: 0,
  conflicts: 0,
  sensitive: 0,
  archive_only: 1,
  skipped: 0,
  blocked: 0,
  errors: 0,
};
const preview: MigrationPreview = {
  schema_version: 1,
  plan_id: '22222222-2222-4222-8222-222222222222',
  revision: 'a'.repeat(64),
  provider: 'hermes',
  source_found: true,
  source_label: 'Hermes Agent',
  summary,
  warnings: [],
  items: [
    {
      id: 'identity',
      category: 'identity',
      action: 'copy',
      status: 'planned',
      label: 'Agent identity',
      reason: '',
      target: 'SOUL.md',
      sensitivity: 'normal',
      selected: true,
      requires_confirmation: false,
    },
    {
      id: 'history',
      category: 'archive',
      action: 'archive',
      status: 'archive_only',
      label: 'Old sessions',
      reason: '',
      target: 'migration-reports/sessions',
      sensitivity: 'normal',
      selected: false,
      requires_confirmation: false,
    },
  ],
};

function owners() {
  const scan = vi.fn(async () => preview);
  const review = vi.fn(async (body: MigrationApplyReviewRequest) => ({
    schema_version: 1 as const,
    plan_id: body.plan_id,
    revision: body.revision,
    review_digest: 'b'.repeat(64),
    selected: body.selected_ids.length,
    conflicts: 0,
    sensitive: 0,
    overwrite: body.overwrite ?? false,
    backup_required: true,
  }));
  const apply = vi.fn(
    async (body: MigrationApplyCommand): Promise<MigrationApplyReceipt> => ({
      schema_version: 1,
      command_id: body.command_id,
      status: 'completed',
      summary: { ...summary, total: 1, migrated: 1, archive_only: 0 },
      report: 'migration-reports/fixture',
      warnings: [],
      failed_items: [],
    }),
  );
  const receipt = vi.fn(
    async (commandId: string): Promise<MigrationApplyReceipt> => ({
      schema_version: 1,
      command_id: commandId,
      status: 'interrupted',
      summary: { ...summary, total: 0, selected: 0, ready: 0, archive_only: 0 },
      report: '',
      warnings: ['Interrupted'],
      failed_items: [],
    }),
  );
  return { scan, review, apply, receipt };
}

beforeEach(() => {
  sessionStorage.clear();
  localStorage.clear();
});

it('scans only on click and applies only the exact confirmed selection', async () => {
  const owner = owners();
  render(<MigrationControls owner={owner} />);
  expect(owner.scan).not.toHaveBeenCalled();
  expect(owner.review).not.toHaveBeenCalled();
  expect(owner.apply).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText('Source folder'), {
    target: { value: 'C:\\fixture\\hermes' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  expect(await screen.findByText(/2 items found/)).toBeVisible();
  expect(owner.scan).toHaveBeenCalledWith({
    provider: 'hermes',
    source: 'C:\\fixture\\hermes',
    target: '',
    include_secrets: false,
  });
  // An archive row is offered unticked; left so, it is not sent.
  expect(screen.getByLabelText(/Old sessions/)).not.toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: 'Apply selected items' }));
  expect(
    await screen.findByRole('alertdialog', { name: 'Confirm import' }),
  ).toBeVisible();
  expect(owner.review).toHaveBeenCalledWith({
    plan_id: preview.plan_id,
    revision: preview.revision,
    selected_ids: ['identity'],
    overwrite: false,
  });
  expect(owner.apply).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Confirm import' }));
  expect(await screen.findByText('Import complete')).toBeVisible();
  // What came over isn't listed as planned any more, with a button to apply it.
  expect(screen.queryByText(/planned/)).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Apply selected items' }),
  ).toBeNull();
  // Scanning again is a labelled button, not an icon to guess at.
  expect(screen.getByRole('button', { name: 'Scan again' })).toHaveTextContent(
    'Scan again',
  );
  expect(owner.apply).toHaveBeenCalledWith(
    expect.objectContaining({
      selected_ids: ['identity'],
      confirmed: true,
      review_digest: 'b'.repeat(64),
    }),
  );
  expect(sessionStorage.getItem('row-bot:migration:pending:v1')).toBeNull();
});

it('drops a preview when source or secret choice changes', async () => {
  const owner = owners();
  render(<MigrationControls owner={owner} />);
  fireEvent.change(screen.getByLabelText('Source folder'), {
    target: { value: 'C:\\fixture\\hermes' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  expect(await screen.findByText(/2 items found/)).toBeVisible();
  fireEvent.click(
    screen.getByRole('switch', { name: 'Include API keys and tokens' }),
  );
  expect(screen.queryByText(/2 items found/)).toBeNull();
  expect(owner.apply).not.toHaveBeenCalled();
});

it('recovers an original interrupted command without replaying apply', async () => {
  const owner = owners();
  sessionStorage.setItem(
    'row-bot:migration:pending:v1',
    JSON.stringify({
      command_id: '33333333-3333-4333-8333-333333333333',
      plan_id: preview.plan_id,
      revision: preview.revision,
      review_digest: 'b'.repeat(64),
      selected_ids: ['identity'],
      overwrite: false,
      confirmed: true,
    }),
  );
  render(<MigrationControls owner={owner} />);
  expect(await screen.findByText('Import needs attention')).toBeVisible();
  expect(owner.receipt).toHaveBeenCalledWith(
    '33333333-3333-4333-8333-333333333333',
  );
  expect(owner.apply).not.toHaveBeenCalled();
});

it('finds the old app in its usual folder and scans it without a typed path', async () => {
  const owner = {
    ...owners(),
    sources: vi.fn(async () => ({
      sources: [
        {
          provider: 'hermes' as const,
          label: 'Hermes Agent',
          found: false,
          place: null,
        },
        {
          provider: 'openclaw' as const,
          label: 'OpenClaw',
          found: true,
          place: '~/.openclaw',
        },
      ],
    })),
  };
  render(<MigrationControls owner={owner} />);
  expect(
    await screen.findByText(
      'Found OpenClaw in ~/.openclaw. Leave Source folder empty to use it.',
    ),
  ).toBeVisible();
  expect(screen.getByLabelText('Source app')).toHaveValue('openclaw');
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  expect(await screen.findByText(/2 items found/)).toBeVisible();
  expect(owner.scan).toHaveBeenCalledWith({
    provider: 'openclaw',
    source: '',
    target: '',
    include_secrets: false,
  });
  fireEvent.change(screen.getByLabelText('Source app'), {
    target: { value: 'hermes' },
  });
  expect(
    screen.getByText(
      "Hermes Agent isn't in its usual folder. Enter the folder it uses.",
    ),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Scan folders' })).toBeDisabled();
});

it('Select all and Clear all change only the items that can be imported', async () => {
  const owner = owners();
  render(<MigrationControls owner={owner} />);
  fireEvent.change(screen.getByLabelText('Source folder'), {
    target: { value: 'C:\\fixture\\hermes' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  expect(await screen.findByText(/1 selected/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Select all' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Clear all' }));
  expect(screen.getByText(/0 selected/)).toBeVisible();
  expect(
    screen.getByRole('button', { name: 'Apply selected items' }),
  ).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Select all' }));
  expect(screen.getByText(/1 selected/)).toBeVisible();
  expect(screen.getByLabelText(/Agent identity/)).toBeChecked();
  expect(screen.getByLabelText(/Old sessions/)).not.toBeChecked();
});

it('Browse picks the folder once; a rescan with other choices reuses that preview', async () => {
  const owner = {
    ...owners(),
    sources: vi.fn(async () => ({
      sources: [
        {
          provider: 'hermes' as const,
          label: 'Hermes Agent',
          found: false,
          place: null,
        },
      ],
    })),
    pick: vi.fn(async () => 'grant-9'),
  };
  const view = render(<MigrationControls owner={owner} canBrowse />);
  expect(
    await screen.findByText(
      "Hermes Agent isn't in its usual folder. Browse for it, or enter the folder it uses.",
    ),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Scan folders' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Browse…' }));
  expect(await screen.findByText('Using the folder you chose.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  expect(await screen.findByText(/2 items found/)).toBeVisible();
  expect(owner.scan).toHaveBeenLastCalledWith({
    provider: 'hermes',
    source: '',
    target: '',
    include_secrets: false,
    source_grant: 'grant-9',
  });
  fireEvent.click(
    screen.getByRole('switch', { name: 'Include API keys and tokens' }),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  expect(await screen.findByText(/2 items found/)).toBeVisible();
  expect(owner.scan).toHaveBeenLastCalledWith({
    provider: 'hermes',
    source: '',
    target: '',
    include_secrets: true,
    same_source_as: preview.plan_id,
  });
  view.unmount();

  // Without the desktop app there is nothing to browse with.
  render(<MigrationControls owner={owner} />);
  expect(
    await screen.findByText(
      "Hermes Agent isn't in its usual folder. Enter the folder it uses.",
    ),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Browse…' })).toBeNull();
});

it('the memories brought over wait for the person to review them in Import memories', async () => {
  const batch = 'c'.repeat(32);
  const base = owners();
  const importIO = {
    sources: vi.fn(async () => ({
      sources: [],
      prompt: '',
      continue_prompt: '',
      file_max_bytes: 1,
      conversation_limit: 0,
      character_limit: 0,
      model: null,
      recent: [],
      waiting: [],
    })),
    begin: vi.fn(),
    batch: vi.fn(async () => ({
      batch_id: batch,
      status: 'open' as const,
      files: [],
      texts: 0,
      job: null,
      scanned: true,
      found: 1,
      sources: [
        { source: 'hermes', label: 'Hermes Agent', facts: 1, conversations: 0 },
      ],
      warnings: [],
      skipped: [],
      skipped_count: 0,
      conversations: {
        available: 0,
        limit: 0,
        character_limit: 400000,
        ran: false,
        read: 0,
        characters: 0,
        found: 0,
      },
    })),
    discard: vi.fn(async () => ({ cancelled: true as const })),
    candidates: vi.fn(async () => ({
      batch_id: batch,
      items: [
        {
          candidate_id: '0'.repeat(20),
          text: 'Prefers local-first tools',
          category: 'preference',
          source: 'hermes',
          source_label: 'Hermes Agent: its notes',
          origin: 'export' as const,
        },
      ],
    })),
  } as unknown as MemoryImportIO;
  const owner = {
    ...base,
    importIO,
    apply: vi.fn(async (body: MigrationApplyCommand) => ({
      ...(await base.apply(body)),
      memory_review: { batch_id: batch, found: 6 },
    })),
  };
  render(
    <OverlayProvider>
      <MigrationControls owner={owner} />
    </OverlayProvider>,
  );
  fireEvent.change(screen.getByLabelText('Source folder'), {
    target: { value: 'C:\\fixture\\hermes' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Apply selected items' }),
  );
  fireEvent.click(
    await screen.findByRole('button', { name: 'Confirm import' }),
  );
  expect(
    await screen.findByText(
      '6 memories are ready to review. Nothing is saved to memory until you check them.',
    ),
  ).toBeVisible();
  expect(importIO.batch).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Review memories' }));
  expect(
    await screen.findByRole('dialog', { name: 'Import memories' }),
  ).toBeVisible();
  expect(await screen.findByText('Prefers local-first tools')).toBeVisible();
  expect(importIO.batch).toHaveBeenCalledWith(batch);
  expect(importIO.begin).not.toHaveBeenCalled();
});

it.each([
  [
    6,
    3,
    '6 memories and 3 past chats are ready to review. Nothing is saved to memory until you check them.',
  ],
  [
    0,
    1,
    '1 past chat is ready to look in for memories. Nothing is saved to memory until you check them.',
  ],
])(
  'past chats brought over wait with the memories (%i memories, %i chats)',
  async (found, conversations, words) => {
    const base = owners();
    const owner = {
      ...base,
      importIO: {} as MemoryImportIO,
      apply: vi.fn(async (body: MigrationApplyCommand) => ({
        ...(await base.apply(body)),
        memory_review: { batch_id: 'd'.repeat(32), found, conversations },
      })),
    };
    render(
      <OverlayProvider>
        <MigrationControls owner={owner} />
      </OverlayProvider>,
    );
    fireEvent.change(screen.getByLabelText('Source folder'), {
      target: { value: 'C:\\fixture\\hermes' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
    fireEvent.click(
      await screen.findByRole('button', { name: 'Apply selected items' }),
    );
    fireEvent.click(
      await screen.findByRole('button', { name: 'Confirm import' }),
    );
    expect(await screen.findByText(words)).toBeVisible();
    expect(
      screen.getByRole('button', { name: 'Review memories' }),
    ).toBeVisible();
  },
);

it('says plainly that a key you already have is kept unless you replace it, and then kept as a backup', async () => {
  const owner = owners();
  const keyed: MigrationPreview = {
    ...preview,
    items: [
      ...preview.items,
      {
        id: 'api_keys:openai_api_key',
        category: 'api_keys',
        action: 'update',
        status: 'conflict',
        label: 'API key: OPENAI_API_KEY',
        reason:
          'You already have this key, so Row-Bot keeps yours. To use this one instead, turn on Replace what you already have: yours is then kept as a backup.',
        target: 'api_keys.json#OPENAI_API_KEY',
        sensitivity: 'secret',
        selected: false,
        requires_confirmation: true,
      },
    ],
  };
  owner.scan.mockResolvedValue(keyed);
  owner.review.mockImplementation(
    async (body: MigrationApplyReviewRequest) => ({
      schema_version: 1 as const,
      plan_id: body.plan_id,
      revision: body.revision,
      review_digest: 'b'.repeat(64),
      selected: body.selected_ids.length,
      conflicts: 1,
      sensitive: 1,
      overwrite: body.overwrite ?? false,
      backup_required: true,
    }),
  );
  render(<MigrationControls owner={owner} />);
  fireEvent.change(screen.getByLabelText('Source folder'), {
    target: { value: 'C:\\fixture\\hermes' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  const key = await screen.findByLabelText(/API key: OPENAI_API_KEY/);
  expect(key).toBeDisabled();
  expect(key).not.toBeChecked();
  const meta = screen.getByText(/Row-Bot keeps yours/);
  expect(meta).toBeVisible();
  // Its kind in plain words; where Row-Bot keeps it is a tooltip, not row text.
  expect(meta).toHaveTextContent(/^API key · conflict · You already have/);
  expect(meta).not.toHaveTextContent('api_keys.json');
  expect(meta).toHaveAttribute('title', 'api_keys.json#OPENAI_API_KEY');
  fireEvent.click(
    screen.getByRole('switch', { name: 'Replace what you already have' }),
  );
  // The switch is on now: the row says what ticking it does, not to turn it on.
  expect(screen.queryByText(/turn on Replace/)).toBeNull();
  expect(
    screen.getByText(/Tick this to use the imported one instead/),
  ).toBeVisible();
  fireEvent.click(key);
  expect(
    screen.getByText(/Replaces your key, which is kept as a backup/),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Apply selected items' }));
  const confirm = await screen.findByRole('alertdialog', {
    name: 'Confirm import',
  });
  expect(confirm).toHaveTextContent('0 conflicting files will be replaced');
  expect(confirm).toHaveTextContent(
    "1 API key you already have will be replaced by the imported one. Yours is kept as a backup in Row-Bot's key store.",
  );
});

it('offers Restore my old key only on a key the import replaced, and says when it is back', async () => {
  const owner = owners();
  const replaced = vi.fn(
    async (commandId: string): Promise<MigrationApplyReceipt> => ({
      schema_version: 1,
      command_id: commandId,
      status: 'completed',
      summary: { ...summary, total: 2, migrated: 2, archive_only: 0 },
      report: 'migration-reports/fixture',
      warnings: [],
      failed_items: [],
      replaced_keys: [
        {
          id: 'api_keys:openai_api_key',
          name: 'OPENAI_API_KEY',
          restored: false,
        },
      ],
    }),
  );
  owner.apply.mockImplementation((body: MigrationApplyCommand) =>
    replaced(body.command_id),
  );
  const restoreKey = vi.fn(async (commandId: string, itemId: string) => ({
    ...(await replaced(commandId)),
    replaced_keys: [{ id: itemId, name: 'OPENAI_API_KEY', restored: true }],
  }));
  render(<MigrationControls owner={{ ...owner, restoreKey }} />);
  fireEvent.change(screen.getByLabelText('Source folder'), {
    target: { value: 'C:\\fixture\\hermes' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  await screen.findByText(/2 items found/);
  // Before the import there is nothing to restore.
  expect(
    screen.queryByRole('button', { name: 'Restore my old key' }),
  ).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Apply selected items' }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Confirm import' }),
  );
  expect(await screen.findByText('Import complete')).toBeVisible();
  expect(screen.getByText(/replaced by the imported key/)).toHaveTextContent(
    'OPENAI_API_KEY',
  );
  const restore = screen.getAllByRole('button', { name: 'Restore my old key' });
  expect(restore).toHaveLength(1);
  const commandId = owner.apply.mock.calls[0][0].command_id;
  fireEvent.click(restore[0]);
  expect(
    await screen.findByText(/your old key is back\. Its backup is kept too\./),
  ).toBeVisible();
  expect(restoreKey).toHaveBeenCalledWith(commandId, 'api_keys:openai_api_key');
  expect(
    screen.queryByRole('button', { name: 'Restore my old key' }),
  ).toBeNull();
});

it('shows no Restore my old key after an import that replaced no key', async () => {
  const owner = owners();
  const restoreKey = vi.fn();
  render(<MigrationControls owner={{ ...owner, restoreKey }} />);
  fireEvent.change(screen.getByLabelText('Source folder'), {
    target: { value: 'C:\\fixture\\hermes' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  await screen.findByText(/2 items found/);
  fireEvent.click(screen.getByRole('button', { name: 'Apply selected items' }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Confirm import' }),
  );
  expect(await screen.findByText('Import complete')).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Restore my old key' }),
  ).toBeNull();
  expect(restoreKey).not.toHaveBeenCalled();
});

it('brings back the Restore my old key row when the person returns to Settings › Data', async () => {
  const owner = owners();
  const commandId = '11111111-1111-4111-8111-111111111111';
  localStorage.setItem('row-bot:migration:replaced:v1', commandId);
  owner.receipt.mockResolvedValue({
    schema_version: 1,
    command_id: commandId,
    status: 'completed',
    summary: { ...summary, total: 1, migrated: 1, archive_only: 0 },
    report: 'migration-reports/fixture',
    warnings: [],
    failed_items: [],
    replaced_keys: [
      {
        id: 'api_keys:openai_api_key',
        name: 'OPENAI_API_KEY',
        restored: false,
      },
    ],
  });
  render(<MigrationControls owner={{ ...owner, restoreKey: vi.fn() }} />);
  expect(
    await screen.findByRole('button', { name: 'Restore my old key' }),
  ).toBeVisible();
  expect(owner.receipt).toHaveBeenCalledWith(commandId);
});

/** An import that replaced a key, as a page opened later reads it. */
function earlier(
  key: Partial<{ restored: boolean; available: boolean }> = {},
): MigrationApplyReceipt {
  return {
    schema_version: 1,
    command_id: '11111111-1111-4111-8111-111111111111',
    status: 'completed',
    summary: { ...summary, total: 1, migrated: 1, archive_only: 0 },
    report: 'migration-reports/fixture',
    warnings: [],
    failed_items: [],
    replaced_keys: [
      {
        id: 'api_keys:openai_api_key',
        name: 'OPENAI_API_KEY',
        restored: false,
        available: true,
        ...key,
      },
    ],
  };
}
const REPLACED = 'row-bot:migration:replaced:v1';

it('a backup that is gone takes the Restore button with it, in plain words', async () => {
  const owner = owners();
  localStorage.setItem(REPLACED, earlier().command_id);
  owner.receipt.mockResolvedValue(earlier());
  const restoreKey = vi
    .fn()
    .mockRejectedValue({ code: 'migration_key_backup_missing', status: 409 });
  render(<MigrationControls owner={{ ...owner, restoreKey }} />);
  fireEvent.click(
    await screen.findByRole('button', { name: 'Restore my old key' }),
  );
  expect(await screen.findByText(/it can't be put back/)).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Restore my old key' }),
  ).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('says a backup is already gone when the page opens, with no button to fail', async () => {
  const owner = owners();
  localStorage.setItem(REPLACED, earlier().command_id);
  owner.receipt.mockResolvedValue(earlier({ available: false }));
  render(<MigrationControls owner={{ ...owner, restoreKey: vi.fn() }} />);
  expect(await screen.findByText(/it can't be put back/)).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Restore my old key' }),
  ).toBeNull();
  expect(localStorage.getItem(REPLACED)).toBeNull();
});

it('keeps the Restore button for next time when Row-Bot did not answer just now', async () => {
  const owner = owners();
  localStorage.setItem(REPLACED, earlier().command_id);
  owner.receipt.mockRejectedValue({
    code: 'migration_apply_busy',
    status: 429,
  });
  render(<MigrationControls owner={{ ...owner, restoreKey: vi.fn() }} />);
  await waitFor(() => expect(owner.receipt).toHaveBeenCalled());
  await act(async () => undefined);
  expect(localStorage.getItem(REPLACED)).toBe(earlier().command_id);
});

it('remembers a replaced key when the page was reloaded while the import ran', async () => {
  const owner = owners();
  const done = earlier();
  sessionStorage.setItem(
    'row-bot:migration:pending:v1',
    JSON.stringify({ command_id: done.command_id, review_digest: 'digest' }),
  );
  owner.receipt.mockResolvedValue(done);
  render(<MigrationControls owner={{ ...owner, restoreKey: vi.fn() }} />);
  expect(
    await screen.findByRole('button', { name: 'Restore my old key' }),
  ).toBeVisible();
  expect(localStorage.getItem(REPLACED)).toBe(done.command_id);
});

it('an archive row ticked is sent to be copied into the report, and the confirm step says so', async () => {
  const owner = owners();
  render(<MigrationControls owner={owner} />);
  fireEvent.change(screen.getByLabelText('Source folder'), {
    target: { value: 'C:\\fixture\\hermes' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Scan folders' }));
  const archive = await screen.findByLabelText(/Old sessions/);
  expect(archive).toBeEnabled();
  expect(archive).not.toBeChecked();
  // Where the copy goes is a path: the row's tooltip, not its words.
  const meta = archive.closest('label')!.querySelector('small')!;
  expect(meta).toHaveTextContent(/^Archive$/);
  expect(meta).toHaveAttribute('title', 'migration-reports/sessions');
  fireEvent.click(archive);
  expect(screen.getByText(/2 selected/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Apply selected items' }));
  const confirm = await screen.findByRole('alertdialog', {
    name: 'Confirm import',
  });
  expect(owner.review).toHaveBeenCalledWith(
    expect.objectContaining({ selected_ids: ['identity', 'history'] }),
  );
  expect(confirm).toHaveTextContent('1 selected items will be imported.');
  expect(confirm).toHaveTextContent(
    "1 archive item will be copied into the import's report for you to look at, not imported. Keys and tokens in it are hidden.",
  );
  fireEvent.click(screen.getByRole('button', { name: 'Confirm import' }));
  expect(await screen.findByText('Import complete')).toBeVisible();
  expect(owner.apply).toHaveBeenCalledWith(
    expect.objectContaining({ selected_ids: ['identity', 'history'] }),
  );
});
