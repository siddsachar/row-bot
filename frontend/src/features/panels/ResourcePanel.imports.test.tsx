import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { ClientState, ResourceView } from '../../api/types';
import { createPanelLayout } from './model';
import { reconcilePanelPresentation } from './presentation';
import ResourcePanel from './ResourcePanel';
import { createWorkspaceImportSessions } from './workspace-import-sessions';

const runtime = vi.hoisted(() => ({ value: {} as Record<string, unknown> }));
vi.mock('../../runtime', () => ({
  useRuntime: () => runtime.value,
  useOptionalRuntime: () => runtime.value,
  useOnThisComputer: () => true,
  useClientSelector: (selector: (state: ClientState) => unknown) =>
    selector(
      (
        runtime.value.controller as { getSnapshot: () => ClientState }
      ).getSnapshot(),
    ),
}));

const resource: ResourceView = {
  resource_ref: 'chat:binding',
  conversation_revision: '1',
  binding: {
    binding_id: 'binding',
    resource_id: 'folder',
    kind: 'workspace',
    role: 'context',
    revision: '1',
  },
  title: 'Folder',
  resource_revision: '1',
  available: true,
};
const review = {
  resource_id: 'folder',
  conversation_id: 'chat',
  binding_id: 'binding',
  binding_revision: '1',
  pending_change_id: 'change',
  pending_revision: 'r1',
  policy_decision: 'allow',
  approval_required: false,
  files: ['original.txt'],
  action_digest: 'digest',
  nonce: 'nonce',
};
let waiting: number;
let mode: 'local' | 'docker';
let outcome: Record<string, unknown>;

/** One saved change. The import answers, and from then on none is waiting, as the server does it. */
function panel() {
  const state = {
    selectedConversationId: 'chat',
    loadingConversation: false,
    handshake: { client_session_id: 's', server_epoch: 'e', instance_id: 'i' },
    workspace: { conversation_id: 'chat', resources: [resource] },
  } as unknown as ClientState;
  const controller = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    inspector: vi.fn(async () => ({
      resource_id: 'folder',
      conversation_id: 'chat',
      name: 'Folder',
      snapshot_revision: String(waiting),
      status: 'ready',
      policy: {
        execution_mode: mode,
        approval_mode: 'approve',
        sandbox_network: 'off',
        read_only: true,
      },
      is_git: false,
      branch: '',
      dirty: false,
      changed_total: 0,
      diff_stats: { files: 0, additions: 0, deletions: 0 },
      commands: [],
      processes: [],
      todos: [],
      error: '',
    })),
    changes: vi.fn(async () => ({
      items: [],
      next_cursor: null,
      snapshot_revision: String(waiting),
      total: 0,
    })),
    directory: vi.fn(async () => ({
      items: [],
      excluded: [],
      next_cursor: null,
      snapshot_revision: String(waiting),
      total: 0,
    })),
    changeSets: vi.fn(async () => ({
      items: [],
      next_cursor: null,
      snapshot_revision: String(waiting),
      total: 0,
    })),
    developerRepository: vi.fn(async () => ({
      schema_version: 1,
      resource_id: 'folder',
      conversation_id: 'chat',
      binding_id: 'binding',
      binding_revision: '1',
      resource_revision: '1',
      revision: String(waiting).repeat(64),
      workspace_name: 'Folder',
      trusted: true,
      repository: {
        state: 'ready',
        is_git: false,
        is_root: false,
        branch: '',
        detached: false,
        dirty: false,
        remote_configured: false,
        tracking_summary: '',
        branches: [],
      },
      worktrees: [],
      sandbox: {
        execution_mode: mode,
        network: 'off',
        image: 'row-bot-sandbox:latest',
        pending_imports: waiting,
        owned_processes: 0,
        runtime_status: 'not_probed',
      },
      availability: {},
      warnings: [],
    })),
    conversationSandbox: vi.fn(async () => ({ needed: false })),
    workspaceImports: vi.fn(async () => ({
      items: [
        {
          pending_change_id: 'change',
          revision: 'r1',
          file_count: 1,
          imported: outcome.imported === true && waiting === 0,
          set_aside: outcome.imported !== true && waiting === 0,
          created_at: '2026-01-01T12:00:00Z',
        },
      ],
      snapshot_revision: String(waiting),
      next_cursor: null,
      total: 1,
    })),
    workspaceImportPatch: vi.fn(async () => ({
      pending_change_id: 'change',
      revision: 'r1',
      text: 'patch',
      next_offset: null,
    })),
    reviewWorkspaceImport: vi.fn(async () => review),
    executeWorkspaceImport: vi.fn(
      async (_chat, _binding, _review, command: string) => {
        if (outcome.imported) waiting = 0;
        return {
          command_id: command,
          resource_id: 'folder',
          conversation_id: 'chat',
          pending_change_id: 'change',
          change_set_id: null,
          code: '',
          ...outcome,
        };
      },
    ),
  };
  runtime.value = {
    controller,
    workspaceImportSessions: createWorkspaceImportSessions(
      controller as unknown as ClientController,
    ),
  };
  const [shown] = reconcilePanelPresentation(createPanelLayout(), {
    conversationId: 'chat',
    activeConversationId: 'chat',
    resources: [resource],
    source: 'restore',
  }).layout.panels;
  render(<ResourcePanel panel={shown} visible />);
  return controller;
}

async function importIt() {
  const controller = panel();
  fireEvent.mouseDown(await screen.findByRole('tab', { name: /^Changes/ }), {
    button: 0,
  });
  const imports = await screen.findByRole('region', {
    name: 'Container imports',
  });
  fireEvent.click(
    await within(imports).findByRole('button', { name: /Pending · 1 file/ }),
  );
  const reads = controller.developerRepository.mock.calls.length;
  const lists = controller.workspaceImports.mock.calls.length;
  fireEvent.click(
    await within(imports).findByRole('button', {
      name: 'Import selected changes',
    }),
  );
  await vi.waitFor(() =>
    expect(controller.executeWorkspaceImport).toHaveBeenCalledTimes(1),
  );
  return { controller, reads, lists };
}

/** The panel has read that nothing is waiting, and then its list again. */
async function settled({
  controller,
  reads,
  lists,
}: Awaited<ReturnType<typeof importIt>>) {
  await vi.waitFor(() => {
    expect(controller.developerRepository.mock.calls.length).toBeGreaterThan(
      reads,
    );
    expect(controller.workspaceImports.mock.calls.length).toBeGreaterThan(
      lists,
    );
  });
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
  expect(screen.queryByText('1 waiting')).toBeNull();
}

beforeEach(() => {
  waiting = 1;
  mode = 'local';
  outcome = {
    status: 'imported',
    imported: true,
    ledger_saved: true,
    files_applied: ['original.txt'],
  };
});

it.each(['local', 'docker'] as const)(
  'keeps saying the last import is done after none is waiting (%s)',
  async (where) => {
    mode = where;
    await settled(await importIt());
    expect(
      screen.getByText(
        'Container changes imported. Original files and change history are retained.',
      ),
    ).toBeVisible();
    expect(
      screen.getByRole('button', { name: /^Imported · 1 file/ }),
    ).toBeVisible();
  },
);

it('keeps saying why an import was refused after the change is off the waiting list', async () => {
  outcome = {
    status: 'conflict',
    imported: false,
    ledger_saved: false,
    files_applied: [],
    code: 'resource_revision_conflict',
  };
  const run = await importIt();
  const said = await screen.findByText(/^Import was not applied\./);
  const why = screen.getByText('Import requires attention');
  // The agent then sets the change aside, and the panel reads that.
  waiting = 0;
  fireEvent.click(screen.getByRole('button', { name: 'Refresh inspector' }));
  await settled(run);
  expect(said).toBeVisible();
  expect(why).toBeVisible();
});
