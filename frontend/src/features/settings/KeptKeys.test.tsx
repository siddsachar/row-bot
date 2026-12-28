import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { SettingsSnapshot } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import KeptKeys, { type KeptKey } from './KeptKeys';
import { MigrationControls } from './MigrationControls';
import Preferences from './Preferences';
import ProviderSettingsEditor from './ProviderSettingsEditor';
import type { SettingsMutationIO } from './SettingsSnapshotPanels';

vi.mock('./DataBackup', () => ({ default: () => null }));

const old: KeptKey = {
  kept_as: 'OPENAI_API_KEY_BEFORE_IMPORT_20261227T101112Z',
  name: 'OPENAI_API_KEY',
  kept_at: '2026-12-27T10:11:12+00:00',
  in_use: false,
};

function show(
  children: ComponentProps<typeof RuntimeContext.Provider>['children'],
  changeKeptKey = vi.fn(),
) {
  render(
    <RuntimeContext.Provider
      value={
        { controller: { changeKeptKey } } as unknown as ComponentProps<
          typeof RuntimeContext.Provider
        >['value']
      }
    >
      {children}
    </RuntimeContext.Provider>,
  );
  return changeKeptKey;
}

it('deletes a backup only after saying it cannot be undone, and keeps it on Keep', async () => {
  const changed = vi.fn();
  const change = show(<KeptKeys keys={[old]} onChanged={changed} />);
  change.mockResolvedValue({ kept_keys: [] });
  fireEvent.click(screen.getByRole('button', { name: 'Delete backup…' }));
  expect(screen.getByText(/You can't undo it/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Keep' }));
  expect(change).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Delete backup…' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete backup' }));
  await waitFor(() => expect(changed).toHaveBeenCalledWith([], false));
  expect(change).toHaveBeenCalledWith(old.kept_as, 'delete');
});

it('offers no Restore for a key that is in use again, and says why a change failed', async () => {
  const change = show(
    <KeptKeys keys={[{ ...old, in_use: true }]} onChanged={vi.fn()} />,
  );
  expect(screen.getByText(/in use again/)).toBeVisible();
  expect(screen.queryByRole('button', { name: /Restore/ })).toBeNull();
  change.mockRejectedValue({ code: 'migration_key_delete_failed' });
  fireEvent.click(screen.getByRole('button', { name: 'Delete backup…' }));
  fireEvent.click(screen.getByRole('button', { name: 'Delete backup' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(
    "couldn't delete the backup",
  );
});

it('the provider’s key dialog finds the old key and reads the key again once it is back', async () => {
  const snapshot = {
    schema_version: 1 as const,
    provider_id: 'openai',
    display_name: 'OpenAI',
    revision: 'a'.repeat(64),
    configured: true,
    source: 'keyring' as const,
    externally_managed: false,
    storage_unavailable: false,
    recovery_available: false,
    runtime_state: 'unknown' as const,
    kept_keys: [old],
  };
  const load = vi.fn().mockResolvedValue(snapshot);
  const onSaved = vi.fn();
  const change = show(
    <ProviderSettingsEditor
      compact
      providerId="openai"
      load={load}
      review={vi.fn()}
      apply={vi.fn()}
      receipt={vi.fn()}
      onSaved={onSaved}
      onCancel={vi.fn()}
    />,
  );
  change.mockResolvedValue({ kept_keys: [{ ...old, in_use: true }] });
  const restore = await screen.findByRole('button', {
    name: 'Restore my old key',
  });
  load.mockResolvedValue({
    ...snapshot,
    kept_keys: [{ ...old, in_use: true }],
  });
  fireEvent.click(restore);
  expect(await screen.findByText(/in use again/)).toBeVisible();
  expect(change).toHaveBeenCalledWith(old.kept_as, 'restore');
  expect(onSaved).toHaveBeenCalledOnce();
});

it('a new key saved in the dialog leaves the older one listed, to go back to', async () => {
  const snapshot = {
    schema_version: 1 as const,
    provider_id: 'openai',
    display_name: 'OpenAI',
    revision: 'a'.repeat(64),
    configured: true,
    source: 'keyring' as const,
    externally_managed: false,
    storage_unavailable: false,
    recovery_available: false,
    runtime_state: 'unknown' as const,
  };
  show(
    <ProviderSettingsEditor
      compact
      providerId="openai"
      load={vi.fn().mockResolvedValue({
        ...snapshot,
        kept_keys: [{ ...old, in_use: true }],
      })}
      review={vi.fn().mockResolvedValue(snapshot)}
      apply={vi.fn().mockResolvedValue(snapshot)}
      receipt={vi.fn()}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  fireEvent.change(await screen.findByLabelText('API key'), {
    target: { value: 'made-up-key' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Replace key' }));
  expect(
    await screen.findByRole('button', { name: 'Restore my old key' }),
  ).toBeVisible();
});

it('Settings › Data lists every old key by its name, in any later visit', async () => {
  const owner = {
    scan: vi.fn(),
    review: vi.fn(),
    apply: vi.fn(),
    receipt: vi.fn(),
    sources: vi.fn(async () => ({
      sources: [],
      kept_keys: [
        old,
        {
          ...old,
          kept_as: 'TAVILY_API_KEY_BEFORE_IMPORT_x',
          name: 'TAVILY_API_KEY',
        },
      ],
    })),
  };
  show(<MigrationControls owner={owner} />);
  expect(await screen.findByText('OPENAI_API_KEY')).toBeVisible();
  expect(screen.getByText('TAVILY_API_KEY')).toBeVisible();
  expect(
    screen.getAllByRole('button', { name: 'Restore my old key' }),
  ).toHaveLength(2);
});

it('the closed import row says how many old keys are kept, and nothing when there are none', async () => {
  const other = { ...old, kept_as: 'TAVILY_API_KEY_BEFORE_IMPORT_x' };
  const changeKeptKey = vi
    .fn()
    .mockResolvedValueOnce({ kept_keys: [old] })
    .mockResolvedValueOnce({ kept_keys: [] });
  const controller = {
    changeKeptKey,
    migrationSources: vi.fn(async () => ({
      sources: [],
      kept_keys: [old, other],
    })),
  };
  const platform = { discover: vi.fn(async () => ({ status: 'unavailable' })) };
  const snapshot = {
    updates: {},
    migration: { available: true, sources: ['Hermes Agent', 'OpenClaw'] },
  } as unknown as SettingsSnapshot['preferences'];
  render(
    <RuntimeContext.Provider
      value={
        { controller, platform } as unknown as ComponentProps<
          typeof RuntimeContext.Provider
        >['value']
      }
    >
      <MemoryRouter>
        <OverlayProvider>
          <Preferences
            snapshot={snapshot}
            mutation={{} as SettingsMutationIO}
            part="data"
            showUpdateControls
          />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  const row = screen
    .getByText('Everything from Hermes Agent or OpenClaw')
    .closest('summary')!;
  await waitFor(() => expect(row).toHaveTextContent('2 old keys kept'));
  expect(row.closest('details')).not.toHaveAttribute('open');
  fireEvent.click(row);
  for (const left of ['1 old key kept', null]) {
    fireEvent.click(
      screen.getAllByRole('button', { name: 'Delete backup…' })[0],
    );
    fireEvent.click(screen.getByRole('button', { name: 'Delete backup' }));
    await waitFor(() =>
      left
        ? expect(row).toHaveTextContent(left)
        : expect(row).not.toHaveTextContent('kept'),
    );
  }
});
