import { act, fireEvent, render, screen, within } from '@testing-library/react';
import type { ContextType } from 'react';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { UsedMemory } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { createKnowledgeSessions } from '../knowledge/knowledge-sessions';
import { UsedMemories } from './UsedMemories';

const vegetarian: UsedMemory = {
  memory_id: '3f2a9c1b7d4e',
  subject: 'Vegetarian',
  entity_type: 'preference',
  status: 'active',
  saved: true,
};

function setup(controller: Record<string, unknown>) {
  const owner = createKnowledgeSessions({
    getSnapshot: () =>
      ({
        handshake: {
          instance_id: 'instance',
          server_epoch: 'epoch',
          client_session_id: 'session',
        },
      }) as unknown as ReturnType<ClientController['getSnapshot']>,
    knowledgeEditor: vi.fn(async () => ({
      schema_version: 1 as const,
      entity_types: ['preference'],
      entity: null,
    })),
    reviewKnowledge: vi.fn(),
    executeKnowledge: vi.fn(),
    knowledgeReceipt: vi.fn(),
  } as unknown as Parameters<typeof createKnowledgeSessions>[0]);
  vi.spyOn(owner, 'open');
  const runtime = {
    controller,
    knowledgeOwner: { get: () => owner },
  } as unknown as NonNullable<ContextType<typeof RuntimeContext>>;
  render(
    <RuntimeContext.Provider value={runtime}>
      <OverlayProvider>
        <UsedMemories
          count={2}
          conversation="conversation-a"
          messageId="reply-a"
        />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  return { owner };
}

function view(...items: UsedMemory[]) {
  return { schema_version: 1 as const, message_id: 'reply-a', items };
}

async function open() {
  // jsdom doesn't toggle <details> on a click: open it as the browser would.
  const details = screen
    .getByText('Recalled 2 memories this turn')
    .closest('details')!;
  await act(async () => {
    details.open = true;
    fireEvent(details, new Event('toggle'));
  });
}

it('reads the memories only when opened, and lists each as saved now', async () => {
  const usedMemories = vi.fn(async () =>
    view(vegetarian, {
      memory_id: 'gone',
      subject: '',
      entity_type: '',
      status: '',
      saved: false,
    }),
  );
  setup({ usedMemories });

  expect(usedMemories).not.toHaveBeenCalled();
  await open();

  expect(usedMemories).toHaveBeenCalledWith('conversation-a', 'reply-a');
  const list = await screen.findByRole('list', {
    name: 'Memories recalled this turn',
  });
  const [first, second] = within(list).getAllByRole('listitem');
  expect(first).toHaveTextContent('Vegetarian');
  expect(first).toHaveTextContent('Preference');
  expect(second).toHaveTextContent('A memory deleted since');
  expect(within(second).queryByRole('button')).toBeNull();
});

it('sends a memory to Review with Hold for review, with Undo on its toast', async () => {
  let status: UsedMemory['status'] = 'active';
  const usedMemories = vi.fn(async () => view({ ...vegetarian, status }));
  const holdUsedMemoryForReview = vi.fn(async () => {
    status = 'needs_review';
    return {
      status: 'held',
      subject: 'Vegetarian',
      message: "'Vegetarian' won't be recalled until you review it.",
    };
  });
  const undoHoldUsedMemory = vi.fn(async () => {
    status = 'active';
    return {
      status: 'restored',
      subject: 'Vegetarian',
      message: "'Vegetarian' is back as it was.",
    };
  });
  setup({
    usedMemories,
    holdUsedMemoryForReview,
    undoHoldUsedMemory,
  });
  await open();

  await act(async () => {
    fireEvent.click(
      await screen.findByRole('button', {
        name: "Hold 'Vegetarian' for review",
      }),
    );
  });

  // The person's own action: nothing is asked first.
  expect(screen.queryByRole('alertdialog')).toBeNull();
  expect(holdUsedMemoryForReview).toHaveBeenCalledWith(
    'conversation-a',
    'reply-a',
    '3f2a9c1b7d4e',
  );
  expect(
    await screen.findByText(
      "'Vegetarian' won't be recalled until you review it.",
    ),
  ).toBeInTheDocument();
  expect(await screen.findByText('In Review')).toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: "Hold 'Vegetarian' for review" }),
  ).toBeNull();

  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: "Undo: keep 'Vegetarian' as it was" }),
    );
  });

  expect(undoHoldUsedMemory).toHaveBeenCalledWith(
    'conversation-a',
    'reply-a',
    '3f2a9c1b7d4e',
  );
  expect(
    await screen.findByRole('button', { name: "Hold 'Vegetarian' for review" }),
  ).toBeInTheDocument();
});

it('opens a memory in the editor', async () => {
  const { owner } = setup({
    usedMemories: vi.fn(async () => view(vegetarian)),
  });
  await open();

  fireEvent.click(
    await screen.findByRole('button', { name: "Open 'Vegetarian'" }),
  );

  expect(owner.open).toHaveBeenCalledWith('3f2a9c1b7d4e');
});

it('says Used when no earlier turn recalled any', () => {
  render(
    <OverlayProvider>
      <UsedMemories
        count={1}
        all
        conversation="conversation-a"
        messageId="reply-a"
      />
    </OverlayProvider>,
  );

  expect(screen.getByText('Used 1 memory')).toBeInTheDocument();
});
