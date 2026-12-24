import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  KnowledgeMaintenanceReceipt,
  KnowledgeMaintenanceRequest,
  KnowledgeMaintenanceReview,
} from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { Menu } from '../../ui/primitives';
import { useForgetChatMenu } from './forget-by-source';

const DIGEST = 'd'.repeat(64);
const REVISION = 'r'.repeat(64);

function review(
  overrides: Partial<KnowledgeMaintenanceReview> = {},
): KnowledgeMaintenanceReview {
  return {
    schema_version: 1,
    action: 'knowledge.forget_source',
    action_digest: DIGEST,
    catalog_revision: REVISION,
    review_id: '00000000-0000-4000-8000-0000000000aa',
    entity_count: 7,
    link_count: 2,
    kept_elsewhere_count: 1,
    unrecorded_count: 3,
    subjects: ['Budget', 'Rent', 'Savings goal', 'Bank', 'Tax'],
    side_effects: ['entities', 'relations'],
    source: { kind: 'chat', id: 'chat-a' },
    targets: [],
    ...overrides,
  };
}

function controllerFor(found: KnowledgeMaintenanceReview) {
  const reviewKnowledgeMaintenance = vi.fn(
    async (_body: KnowledgeMaintenanceRequest) => found,
  );
  const executeKnowledgeMaintenance = vi.fn(
    async (command: {
      command_id: string;
    }): Promise<KnowledgeMaintenanceReceipt> => ({
      action: 'knowledge.forget_source',
      command_id: command.command_id,
      status: 'completed',
      deleted: [],
      deleted_count: found.entity_count,
      links_deleted_count: found.link_count,
      missing: [],
      stale: [],
      cleanup: {} as KnowledgeMaintenanceReceipt['cleanup'],
      undo_until: '2027-01-23T10:00:00Z',
    }),
  );
  const undoKnowledgeForget = vi.fn(async (command: string) => ({
    command_id: command,
    status: 'restored' as const,
    restored_count: found.entity_count,
  }));
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({}),
    reviewKnowledgeMaintenance,
    executeKnowledgeMaintenance,
    undoKnowledgeForget,
  } as unknown as ClientController;
  return {
    controller,
    reviewKnowledgeMaintenance,
    executeKnowledgeMaintenance,
    undoKnowledgeForget,
  };
}

function Chat({ incognito = false }: { incognito?: boolean }) {
  const item = useForgetChatMenu()({ id: 'chat-a', incognito });
  return item ? (
    <Menu label="Chat menu" actions={[item]} />
  ) : (
    <p>No forget item</p>
  );
}

function show(controller: ClientController, incognito = false) {
  return render(
    <RuntimeContext.Provider
      value={
        { controller } as unknown as React.ContextType<typeof RuntimeContext>
      }
    >
      <OverlayProvider>
        <Chat incognito={incognito} />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
}

it('counts what Row-Bot learned from the chat first, forgets it reviewed, and Undo brings it back', async () => {
  const io = controllerFor(review());
  show(io.controller);
  const user = userEvent.setup();

  await user.click(screen.getByRole('button', { name: 'Chat menu' }));
  await user.click(
    await screen.findByRole('menuitem', {
      name: 'Forget what Row-Bot learned from this chat…',
    }),
  );
  const confirm = await screen.findByRole('alertdialog', {
    name: 'Forget 7 memories Row-Bot learned from this chat?',
  });
  expect(io.reviewKnowledgeMaintenance.mock.calls[0][0]).toMatchObject({
    action: 'knowledge.forget_source',
    source: { kind: 'chat', id: 'chat-a' },
  });
  expect(confirm).toHaveTextContent('This also forgets 2 links learned there.');
  // Said plainly: a person forgetting for privacy must know a copy stays for 30 days.
  expect(confirm).toHaveTextContent(
    'A copy is kept for 30 days so you can bring them back, then it’s deleted.',
  );
  const listed = within(confirm).getByRole('list', {
    name: 'Memories to forget',
  });
  expect(
    within(listed)
      .getAllByRole('listitem')
      .map((li) => li.textContent),
  ).toEqual(['Budget', 'Rent', 'Savings goal', 'Bank', 'Tax', 'and 2 more']);
  expect(confirm).toHaveTextContent(
    '1 memory first learned elsewhere and updated in this chat stays.',
  );
  expect(confirm).toHaveTextContent(
    '3 memories saved by Row-Bot before 5.6 don’t record their chat.',
  );
  // Nothing runs before the confirmation.
  expect(io.executeKnowledgeMaintenance).not.toHaveBeenCalled();

  await user.click(
    within(confirm).getByRole('button', { name: 'Forget 7 memories' }),
  );
  expect(
    await screen.findByText('Forgot 7 memories from this chat.'),
  ).toBeVisible();
  const command = io.executeKnowledgeMaintenance.mock.calls[0][0] as {
    command_id: string;
    type: string;
    payload: object;
  };
  expect(command).toMatchObject({
    type: 'knowledge.forget_source',
    payload: {
      catalog_revision: REVISION,
      action_digest: DIGEST,
      review_id: review().review_id,
      targets: [],
      source: { kind: 'chat', id: 'chat-a' },
    },
  });

  // The notice is a Radix toast, which jsdom's pointer events can't drive.
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Undo' })),
  );
  expect(io.undoKnowledgeForget).toHaveBeenCalledWith(command.command_id);
  expect(
    await screen.findByText('Brought back what was forgotten.'),
  ).toBeVisible();
});

it('a chat Row-Bot learned nothing from says so and asks nothing', async () => {
  const io = controllerFor(
    review({
      entity_count: 0,
      link_count: 0,
      subjects: [],
      unrecorded_count: 0,
    }),
  );
  show(io.controller);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Chat menu' }));
  await user.click(
    await screen.findByRole('menuitem', {
      name: 'Forget what Row-Bot learned from this chat…',
    }),
  );
  expect(
    await screen.findByText('Row-Bot hasn’t learned anything from this chat.'),
  ).toBeVisible();
  expect(screen.queryByRole('alertdialog')).toBeNull();
  expect(io.executeKnowledgeMaintenance).not.toHaveBeenCalled();
});

it('an incognito chat offers no forget: Row-Bot never learns from it', () => {
  const io = controllerFor(review());
  show(io.controller, true);
  expect(screen.getByText('No forget item')).toBeVisible();
  expect(io.reviewKnowledgeMaintenance).not.toHaveBeenCalled();
});
