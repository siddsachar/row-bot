import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ContextType } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import type { KnowledgeUnaskedChanges } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import {
  cardOf,
  TranscriptCards,
  type TranscriptCard,
} from '../shell/TranscriptCards';
import UnaskedChanges, { type UnaskedChangesService } from './UnaskedChanges';

afterEach(cleanup);

const HOME = {
  change_id: 'a'.repeat(32),
  said: 'Lives in Leeds',
  now: 'Lives in London',
};
const ALLERGY = {
  change_id: 'b'.repeat(32),
  said: 'Is allergic to penicillin',
  now: '',
};

/** A memory as the server keeps it: what is put back is gone until its Undo. */
function memory(changes = [HOME, ALLERGY]) {
  let back: string[] = [];
  const change = vi.fn<UnaskedChangesService['change']>(async (_id, body) => {
    back =
      body.action === 'put_back'
        ? [...back, body.change_id]
        : back.filter((id) => id !== body.change_id);
    return body.action === 'put_back'
      ? { status: 'put_back', message: 'Put back.' }
      : { status: 'undone', message: 'Undone.' };
  });
  const read = vi.fn(async (id: string): Promise<KnowledgeUnaskedChanges> => ({
    schema_version: 1,
    entity_id: id,
    conversation_id: 'conversation-a',
    call_id: 'call-a',
    changes: changes.filter((item) => !back.includes(item.change_id)),
  }));
  return { read, change };
}

it('says what changed and what was left out, and puts back only what is pressed', async () => {
  const service = memory();
  const onChanged = vi.fn();
  render(
    <UnaskedChanges
      id="user"
      revision="1"
      service={service}
      onChanged={onChanged}
    />,
  );
  const user = userEvent.setup();

  const lines = await screen.findByRole('region', {
    name: 'Changed in a chat',
  });
  expect(lines).toHaveTextContent(
    'Changed: Lives in Leeds, now Lives in London Put it back',
  );
  expect(lines).toHaveTextContent(
    'Left out: Is allergic to penicillin Keep it too',
  );
  expect(service.change).not.toHaveBeenCalled();

  await user.click(
    screen.getByRole('button', { name: 'Put it back: Lives in Leeds' }),
  );
  expect(service.change).toHaveBeenCalledWith('user', {
    action: 'put_back',
    change_id: HOME.change_id,
  });
  expect(await screen.findByText('Put back: Lives in Leeds.')).toHaveFocus();
  expect(lines).not.toHaveTextContent('Changed:');
  expect(lines).toHaveTextContent('Left out:');
  expect(onChanged).toHaveBeenCalledWith('user');

  await user.click(screen.getByRole('button', { name: 'Undo' }));
  expect(await screen.findByText('Undone.')).toBeVisible();
  expect(
    await screen.findByRole('button', { name: 'Put it back: Lives in Leeds' }),
  ).toBeEnabled();
});

it('shows a few lines first, and says why nothing was put back', async () => {
  const many = Array.from({ length: 6 }, (_, index) => ({
    change_id: `${index}`.repeat(32),
    said: `Fact ${index}`,
    now: '',
  }));
  const service = {
    ...memory(many),
    change: vi.fn<UnaskedChangesService['change']>(async () => ({
      status: 'changed',
      message: 'This memory changed just now, so nothing was put back.',
    })),
  };
  render(
    <UnaskedChanges
      id="user"
      revision="1"
      service={service}
      onChanged={vi.fn()}
    />,
  );
  const user = userEvent.setup();

  await screen.findByText('Fact 3', { exact: false });
  expect(screen.queryByText('Fact 4')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Show 2 more' }));
  await user.click(screen.getByRole('button', { name: 'Keep it too: Fact 5' }));
  expect(
    await screen.findByText(/changed just now, so nothing was put back/),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Undo' })).toBeNull();
});

function chat(service: UnaskedChangesService, callId: string) {
  const card = cardOf(
    { kind: 'memory_updated', memory_id: 'user', display_name: 'Alex' },
    callId,
  ) as TranscriptCard;
  const runtime = {
    controller: {
      knowledgeEntityDetail: vi.fn(async () => ({
        availability: 'available',
        id: 'user',
        subject: 'Alex',
        revision: 'c'.repeat(64),
      })),
      unaskedMemoryChanges: service.read,
      putBackMemoryChange: service.change,
    },
  } as unknown as NonNullable<ContextType<typeof RuntimeContext>>;
  render(
    <RuntimeContext.Provider value={runtime}>
      <OverlayProvider>
        <TranscriptCards cards={[card]} conversation="conversation-a" />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
}

it('says it in the chat, at the step that did it', async () => {
  const service = memory([HOME]);
  chat(service, 'call-a');
  const user = userEvent.setup();

  const card = await screen.findByRole('group', {
    name: 'Updated memory: Alex',
  });
  await user.click(
    within(card).getByRole('button', { name: 'Put it back: Lives in Leeds' }),
  );
  expect(
    await within(card).findByText('Put back: Lives in Leeds.'),
  ).toBeVisible();
  expect(within(card).getByRole('button', { name: 'Undo' })).toBeEnabled();
});

it.each([
  ['an ordinary update', [], 'call-a'],
  ['an earlier step than the last such update', [HOME], 'call-before'],
])('shows nothing in the chat for %s', async (_name, changes, callId) => {
  const service = memory(changes);
  chat(service, callId);
  await vi.waitFor(() => expect(service.read).toHaveBeenCalled());
  await Promise.resolve();
  expect(screen.queryByRole('group')).toBeNull();
});
