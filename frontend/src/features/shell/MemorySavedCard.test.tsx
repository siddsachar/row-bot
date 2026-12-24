import { act, fireEvent, render, screen, within } from '@testing-library/react';
import type { ContextType } from 'react';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { EventRecord } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { createKnowledgeSessions } from '../knowledge/knowledge-sessions';
import {
  cardOf,
  liveCards,
  TranscriptCards,
  tracedCards,
  type TranscriptCard,
} from './TranscriptCards';

const remembered: TranscriptCard = {
  kind: 'memory',
  callId: 'call-a',
  messageId: 'message-a',
  memoryId: '3f2a9c1b7d4e',
  subject: 'Vegetarian',
  action: 'added',
};

function detail(availability: 'available' | 'missing', subject = 'Vegetarian') {
  return {
    availability,
    subject,
    id: '3f2a9c1b7d4e',
    revision: availability === 'available' ? 'a'.repeat(64) : '',
  };
}

function setup(controller: Record<string, unknown>, card = remembered) {
  const editorController = {
    getSnapshot: () =>
      ({
        handshake: {
          instance_id: 'instance',
          server_epoch: 'epoch',
          client_session_id: 'session',
        },
      }) as unknown as ReturnType<ClientController['getSnapshot']>,
    knowledgeEditor: vi.fn(async (id: string | null) => ({
      schema_version: 1 as const,
      entity_types: ['preference'],
      entity: {
        id: id ?? '',
        revision: 'a'.repeat(64),
        fields: {
          entity_type: 'preference' as const,
          subject: 'Vegetarian',
          description: "Doesn't eat meat.",
          aliases: '',
          tags: '',
        },
        status: 'active' as const,
        created_at: '',
        updated_at: '',
        saved_state: 'saved' as const,
        projection_state: 'unknown' as const,
      },
    })),
    reviewKnowledge: vi.fn(),
    executeKnowledge: vi.fn(),
    knowledgeReceipt: vi.fn(),
  };
  const owner = createKnowledgeSessions(editorController);
  const runtime = {
    controller: {
      knowledgeEntityDetail: vi.fn(async () => detail('available')),
      ...controller,
    },
    knowledgeOwner: { get: () => owner },
  } as unknown as NonNullable<ContextType<typeof RuntimeContext>>;
  render(
    <RuntimeContext.Provider value={runtime}>
      <OverlayProvider>
        <TranscriptCards cards={[card]} conversation="conversation-a" />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  return { owner, editorController };
}

it('shows Remembered with Undo, which forgets it at once, with Redo on its toast', async () => {
  const forgetSavedMemory = vi.fn(async () => ({
    status: 'forgotten',
    subject: 'Vegetarian',
    message: "Forgot 'Vegetarian'.",
  }));
  const restoreSavedMemory = vi.fn(async () => ({
    status: 'restored',
    subject: 'Vegetarian',
    message: "'Vegetarian' is back.",
  }));
  setup({ forgetSavedMemory, restoreSavedMemory });

  const chip = await screen.findByRole('group', {
    name: 'Remembered: Vegetarian',
  });
  await act(async () => {
    fireEvent.click(
      await within(chip).findByRole('button', {
        name: "Undo: forget 'Vegetarian'",
      }),
    );
  });

  // The person's own action: nothing is asked first.
  expect(screen.queryByRole('alertdialog')).toBeNull();
  // Undo names the memory as the chip shows it, so an edit since is refused.
  expect(forgetSavedMemory).toHaveBeenCalledWith(
    'conversation-a',
    'message-a',
    'a'.repeat(64),
  );
  expect(
    screen.getByRole('group', { name: 'Forgotten: Vegetarian' }),
  ).toBeInTheDocument();
  expect(await screen.findByText("Forgot 'Vegetarian'.")).toBeInTheDocument();

  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: "Bring back 'Vegetarian'" }),
    );
  });

  expect(restoreSavedMemory).toHaveBeenCalledWith(
    'conversation-a',
    'message-a',
  );
  expect(
    await screen.findByRole('group', { name: 'Remembered: Vegetarian' }),
  ).toBeInTheDocument();
  expect(await screen.findByText("'Vegetarian' is back.")).toBeInTheDocument();
});

it('offers Edit, never Undo, when the save changed a memory the person already had', async () => {
  const forgetSavedMemory = vi.fn();
  setup({ forgetSavedMemory }, { ...remembered, action: 'updated' });

  const chip = await screen.findByRole('group', {
    name: 'Updated memory: Vegetarian',
  });
  expect(
    within(chip).getByRole('button', { name: "Edit 'Vegetarian'" }),
  ).toBeEnabled();
  expect(within(chip).queryByRole('button', { name: /Undo/ })).toBeNull();
});

it('says Forgotten when the memory was deleted since, with nothing to press', async () => {
  setup({ knowledgeEntityDetail: vi.fn(async () => detail('missing')) });

  const chip = await screen.findByRole('group', {
    name: 'Forgotten: Vegetarian',
  });
  expect(within(chip).queryByRole('button')).toBeNull();
});

it('names the memory as it is now and opens it in the editor with Edit', async () => {
  const { editorController } = setup({
    knowledgeEntityDetail: vi.fn(async () =>
      detail('available', 'Vegetarian since 2019'),
    ),
  });

  const chip = await screen.findByRole('group', {
    name: 'Remembered: Vegetarian since 2019',
  });
  fireEvent.click(
    within(chip).getByRole('button', { name: "Edit 'Vegetarian since 2019'" }),
  );

  expect(await screen.findByRole('dialog')).toHaveAccessibleName(
    'Edit knowledge',
  );
  expect(editorController.knowledgeEditor).toHaveBeenCalledWith('3f2a9c1b7d4e');
  expect(await screen.findByRole('textbox', { name: 'Subject' })).toHaveValue(
    'Vegetarian',
  );
});

it('reads the chip from a settled save step and from the live step, keyed once', () => {
  const specialization = {
    kind: 'memory_saved' as const,
    display_name: 'Vegetarian',
    memory_id: '3f2a9c1b7d4e',
    memory_action: 'added' as const,
  };
  expect(cardOf(specialization, 'call-a', 'message-a')).toEqual(remembered);
  const settled = tracedCards([
    {
      group_id: 'group-a',
      name: 'Memory',
      kind: 'generic',
      group_order: 0,
      status: 'succeeded',
      counts: {},
      items: [
        {
          item_id: 'call-a',
          group_id: 'group-a',
          call_id: 'call-a',
          result_message_id: 'message-a',
          call_order: 0,
          group_order: 0,
          canonical_name: 'save_memory',
          group_name: 'Memory',
          group_kind: 'generic',
          status: 'succeeded',
          safe_summary: 'Memory saved successfully.',
          summary_truncated: false,
          specialization,
        },
      ],
    },
  ] as unknown as Parameters<typeof tracedCards>[0]);
  expect(settled).toEqual([remembered]);
  const live = {
    event: {
      type: 'tool.activity',
      payload: {
        state: 'tool_done',
        tool_call_id: 'call-a',
        message_id: 'message-a',
        specialization,
      },
    },
  } as unknown as EventRecord;
  expect(liveCards([live], new Set())).toEqual([remembered]);
  expect(liveCards([live], new Set(['memory:call-a']))).toEqual([]);
});

it('keeps a memory that changed since, and shows it as it is now', async () => {
  const knowledgeEntityDetail = vi
    .fn()
    .mockResolvedValueOnce(detail('available'))
    .mockResolvedValue(detail('available', 'Pescatarian'));
  const forgetSavedMemory = vi.fn(async () => ({
    status: 'changed',
    subject: 'Pescatarian',
    message: "'Pescatarian' changed since. Check it, then Undo again.",
  }));
  setup({ knowledgeEntityDetail, forgetSavedMemory });
  const undo = await screen.findByRole('button', {
    name: "Undo: forget 'Vegetarian'",
  });

  await act(async () => {
    fireEvent.click(undo);
  });

  expect(
    await screen.findByRole('group', { name: 'Remembered: Pescatarian' }),
  ).toBeInTheDocument();
  expect(
    screen.getByText("'Pescatarian' changed since. Check it, then Undo again."),
  ).toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: "Undo: forget 'Pescatarian'" }),
  ).toBeInTheDocument();
});
