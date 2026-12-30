import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type {
  KnowledgeForgetCopy,
  KnowledgeForgetCopyReview,
  KnowledgeMaintenanceReceipt,
  KnowledgeMaintenanceRequest,
  KnowledgeMaintenanceReview,
} from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { Menu } from '../../ui/primitives';
import { MemorySavedCard } from '../shell/MemorySavedCard';
import { useForgetChatMenu } from './forget-by-source';

// A chat that has been on show for a while; `forget-copies-settle.test.tsx` has the wait.
vi.mock('../../api/read-place', async (original) => ({
  ...(await original<typeof import('../../api/read-place')>()),
  CHAT_SETTLED_MS: 0,
}));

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
    kept: [{ entity_id: 'mira', subject: 'Mira', put_back: false }],
    unrecorded_count: 3,
    subjects: ['Budget', 'Rent', 'Savings goal', 'Bank', 'Tax'],
    side_effects: ['entities', 'relations'],
    source: { kind: 'chat', id: 'chat-a' },
    targets: [],
    ...overrides,
  };
}

const KEPT: KnowledgeForgetCopy = {
  command_id: '00000000-0000-4000-8000-0000000000cc',
  forgotten_count: 7,
  link_count: 2,
  forgotten_at: '2026-12-24T10:00:00+00:00',
  keep_until: '2027-01-23T10:00:00+00:00',
};

function controllerFor(
  found: KnowledgeMaintenanceReview,
  kept: KnowledgeForgetCopy[] = [],
) {
  let copies = [...kept];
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
  const undoKnowledgeForget = vi.fn(async (command: string) => {
    copies = copies.filter((copy) => copy.command_id !== command);
    return {
      command_id: command,
      status: 'restored' as const,
      restored_count: found.entity_count,
    };
  });
  const knowledgeForgetCopies = vi.fn(async () => ({
    schema_version: 1 as const,
    copies,
  }));
  const deleteKnowledgeForgetCopy = vi.fn(async (command: string) => {
    copies = copies.filter((copy) => copy.command_id !== command);
    return {
      command_id: command,
      status: 'deleted' as const,
      stays: [] as string[],
      stays_count: 0,
      away: [] as string[],
      away_count: 0,
    };
  });
  const knowledgeForgetCopy = vi.fn(
    async (command: string): Promise<KnowledgeForgetCopyReview> => ({
      command_id: command,
      vault: null,
    }),
  );
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({}),
    firstScreenSettled: true,
    reviewKnowledgeMaintenance,
    executeKnowledgeMaintenance,
    undoKnowledgeForget,
    knowledgeForgetCopies,
    knowledgeForgetCopy,
    deleteKnowledgeForgetCopy,
  } as unknown as ClientController;
  return {
    controller,
    reviewKnowledgeMaintenance,
    executeKnowledgeMaintenance,
    undoKnowledgeForget,
    knowledgeForgetCopies,
    knowledgeForgetCopy,
    deleteKnowledgeForgetCopy,
  };
}

function Chat({ incognito = false }: { incognito?: boolean }) {
  const items = useForgetChatMenu('chat-a')({ id: 'chat-a', incognito });
  return items.length > 0 ? (
    <Menu label="Chat menu" actions={items} />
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
  expect(confirm).not.toHaveTextContent('your vault');
  const listed = within(confirm).getByRole('list', {
    name: 'Memories to forget',
  });
  expect(
    within(listed)
      .getAllByRole('listitem')
      .map((li) => li.textContent),
  ).toEqual(['Budget', 'Rent', 'Savings goal', 'Bank', 'Tax', 'and 2 more']);
  // What stays is named, and that it may still hold what the chat added (U122).
  expect(confirm).toHaveTextContent(
    '1 memory stays, because it wasn’t learned only in this chat. What this chat added may still be in it.',
  );
  expect(
    within(confirm).getByRole('link', { name: 'Mira' }).getAttribute('href'),
  ).toContain('/?tab=knowledge&memory=mira');
  expect(confirm).not.toHaveTextContent('put back');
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
      kept_elsewhere_count: 0,
      kept: [],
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
    await screen.findByText('Row-Bot has nothing to forget from this chat.'),
  ).toBeVisible();
  expect(screen.queryByRole('alertdialog')).toBeNull();
  expect(io.executeKnowledgeMaintenance).not.toHaveBeenCalled();
});

async function chooseForget(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Chat menu' }));
  await user.click(
    await screen.findByRole('menuitem', {
      name: 'Forget what Row-Bot learned from this chat…',
    }),
  );
}

it('names the memories a chat only added to, instead of saying there is nothing', async () => {
  const io = controllerFor(
    review({
      entity_count: 0,
      link_count: 0,
      subjects: [],
      unrecorded_count: 0,
      kept_elsewhere_count: 3,
      kept: [
        {
          entity_id: 'mira',
          subject: 'Mira Berg',
          called_before: 'Mira',
          put_back: true,
        },
        {
          entity_id: 'leeds',
          subject: 'Leeds',
          called_before: 'Home',
          put_back: false,
        },
      ],
    }),
  );
  show(io.controller);
  await chooseForget(userEvent.setup());
  const said = await screen.findByRole('dialog', {
    name: 'Nothing was learned only in this chat',
  });
  expect(said).toHaveTextContent('3 memories stay, because they weren’t');
  expect(
    within(said)
      .getAllByRole('listitem')
      .map((item) => item.textContent),
  ).toEqual([
    'Mira Berg (called “Mira” before; earlier words can be put back)',
    'Leeds (called “Home” before)',
    'and 1 more',
  ]);
  // Nothing is forgotten here, so no offer goes.
  expect(said).not.toHaveTextContent('also lets go');
  expect(io.executeKnowledgeMaintenance).not.toHaveBeenCalled();
  const link = within(said).getByRole('link', { name: 'Leeds' });
  link.addEventListener('click', (event) => event.preventDefault());
  fireEvent.click(link);
  expect(
    screen.queryByRole('dialog', {
      name: 'Nothing was learned only in this chat',
    }),
  ).toBeNull();
});

it('says before it that the forget takes the earlier words along, and what comes back into use', async () => {
  const io = controllerFor(
    review({
      kept: [{ entity_id: 'mira', subject: 'Mira', put_back: true }],
      put_back_elsewhere: [
        { entity_id: 'user', subject: 'User', put_back: true },
      ],
      returning_count: 1,
      returning: ['Home in Oslo'],
    }),
  );
  show(io.controller);
  await chooseForget(userEvent.setup());
  const confirm = await screen.findByRole('alertdialog');
  expect(confirm).toHaveTextContent(
    'If you want them, open the memory and put them back first',
  );
  expect(
    within(
      within(confirm).getByRole('list', {
        name: 'Memories with earlier words',
      }),
    ).getByRole('link', { name: 'User' }),
  ).toBeVisible();
  expect(confirm).toHaveTextContent(
    'Row-Bot uses this memory again, because what replaced it goes: Home in Oslo.',
  );
});

it('an incognito chat offers no forget: Row-Bot never learns from it', () => {
  const io = controllerFor(review());
  show(io.controller, true);
  expect(screen.getByText('No forget item')).toBeVisible();
  expect(io.reviewKnowledgeMaintenance).not.toHaveBeenCalled();
});

async function openBringBack(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Chat menu' }));
  await user.click(
    await screen.findByRole('menuitem', {
      name: 'Bring back what Row-Bot forgot from this chat…',
    }),
  );
  return screen.findByRole('dialog', {
    name: 'Bring back what Row-Bot forgot from this chat?',
  });
}

it('offers Bring back only while a copy is kept, and brings it back later', async () => {
  const io = controllerFor(review(), [KEPT]);
  show(io.controller);
  const user = userEvent.setup();

  const dialog = await openBringBack(user);
  expect(dialog).toHaveTextContent(
    'Row-Bot keeps a copy of what was forgotten for 30 days, then deletes it.',
  );
  expect(dialog).toHaveTextContent('7 memories forgotten on');
  await user.click(
    within(dialog).getByRole('button', { name: 'Bring back 7 memories' }),
  );
  expect(io.undoKnowledgeForget).toHaveBeenCalledWith(KEPT.command_id);
  expect(
    await screen.findByText('Brought back 7 memories from this chat.'),
  ).toBeVisible();

  // Nothing is kept now, so the menu no longer offers it.
  await user.click(screen.getByRole('button', { name: 'Chat menu' }));
  await screen.findByRole('menuitem', {
    name: 'Forget what Row-Bot learned from this chat…',
  });
  expect(
    screen.queryByRole('menuitem', {
      name: 'Bring back what Row-Bot forgot from this chat…',
    }),
  ).toBeNull();
});

it('deletes the kept copy now only after asking, so it is gone today', async () => {
  const io = controllerFor(review(), [KEPT]);
  show(io.controller);
  const user = userEvent.setup();

  const dialog = await openBringBack(user);
  await user.click(
    within(dialog).getByRole('button', { name: 'Delete the copy now' }),
  );
  const ask = await screen.findByRole('alertdialog', {
    name: 'Delete the copy now?',
  });
  expect(ask).toHaveTextContent('can’t be brought back after this.');
  expect(io.deleteKnowledgeForgetCopy).not.toHaveBeenCalled();
  await user.click(
    within(ask).getByRole('button', { name: 'Delete the copy' }),
  );
  expect(io.deleteKnowledgeForgetCopy).toHaveBeenCalledWith(KEPT.command_id);
  expect(
    await screen.findByText(
      'Deleted the copy of 7 memories forgotten from this chat.',
    ),
  ).toBeVisible();
  expect(io.undoKnowledgeForget).not.toHaveBeenCalled();
});

it('a read that fails never says that nothing is kept', async () => {
  const io = controllerFor(review(), [KEPT]);
  show(io.controller);
  const user = userEvent.setup();
  await user.click(screen.getByRole('button', { name: 'Chat menu' }));
  const item = await screen.findByRole('menuitem', {
    name: 'Bring back what Row-Bot forgot from this chat…',
  });
  io.knowledgeForgetCopies.mockRejectedValue(new Error('offline'));
  await user.click(item);
  const dialog = await screen.findByRole('dialog');
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    'Could not check what is kept.',
  );
  expect(dialog).not.toHaveTextContent('Nothing forgotten');
});

it('reads what is kept only once the first screen is up', async () => {
  const io = controllerFor(review(), [KEPT]);
  let settle = () => {};
  Object.assign(io.controller, {
    firstScreenSettled: false,
    afterFirstScreen: () =>
      new Promise<void>((resolve) => {
        settle = resolve;
      }),
  });
  show(io.controller);
  expect(io.knowledgeForgetCopies).not.toHaveBeenCalled();
  await act(async () => settle());
  expect(io.knowledgeForgetCopies).toHaveBeenCalledTimes(1);
});

it('says plainly that the copy is gone, and stops offering it', async () => {
  const io = controllerFor(review(), [KEPT]);
  show(io.controller);
  const user = userEvent.setup();
  const dialog = await openBringBack(user);
  io.undoKnowledgeForget.mockRejectedValue({
    code: 'knowledge_undo_expired',
    status: 410,
  });
  io.knowledgeForgetCopies.mockResolvedValue({ schema_version: 1, copies: [] });
  await user.click(
    within(dialog).getByRole('button', { name: 'Bring back 7 memories' }),
  );
  // In the dialog itself: the app holds its notices back while one is open.
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    'The copy is gone, so this can’t be brought back.',
  );
  expect(
    within(dialog).queryByRole('button', { name: 'Bring back 7 memories' }),
  ).toBeNull();
});

it('says in the dialog that a copy could not be deleted, and still offers it', async () => {
  const io = controllerFor(review(), [KEPT]);
  show(io.controller);
  const user = userEvent.setup();
  const dialog = await openBringBack(user);
  io.deleteKnowledgeForgetCopy.mockRejectedValue({
    code: 'knowledge_copy_not_deleted',
    status: 409,
  });
  await user.click(
    within(dialog).getByRole('button', { name: 'Delete the copy now' }),
  );
  await user.click(
    within(await screen.findByRole('alertdialog')).getByRole('button', {
      name: 'Delete the copy',
    }),
  );
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    'The copy couldn’t be deleted just now, so it is still kept.',
  );
  expect(
    within(dialog).getByRole('button', { name: 'Delete the copy now' }),
  ).toBeEnabled();
  expect(screen.queryByText(/^Deleted the copy/)).toBeNull();
});

it('leaves the dates out while a wrong clock makes them nonsense', async () => {
  const io = controllerFor(review(), [
    { ...KEPT, forgotten_at: null, keep_until: null },
  ]);
  show(io.controller);
  const user = userEvent.setup();
  const dialog = await openBringBack(user);
  expect(within(dialog).getByRole('listitem')).toHaveTextContent(
    '7 memories forgotten from this chat.',
  );
  expect(dialog).not.toHaveTextContent(/kept until|Invalid|1970|null/);
  await user.click(
    within(dialog).getByRole('button', { name: 'Delete the copy now' }),
  );
  expect(await screen.findByRole('alertdialog')).toHaveTextContent(
    'The 7 memories forgotten from this chat can’t be brought back after this.',
  );
});

it('says before a forget which notes and files stay in the vault, only when some do', async () => {
  const io = controllerFor(
    review({
      vault: {
        folder: 'Kept notes',
        notes: ['Budget', 'Rent'],
        notes_count: 3,
        unsynced: ['Bank'],
        unsynced_count: 1,
        whole: ['Tax'],
        whole_count: 1,
        away: ['USB vault'],
        away_count: 1,
        synced: ['Harbour'],
        synced_count: 1,
      },
    }),
  );
  show(io.controller);
  await userEvent.click(screen.getByRole('button', { name: 'Chat menu' }));
  await userEvent.click(
    await screen.findByRole('menuitem', { name: /^Forget what Row-Bot/ }),
  );
  const confirm = await screen.findByRole('alertdialog');
  expect(confirm).toHaveTextContent(
    'Notes you added to these wiki articles are kept in “Kept notes” in your vault until you delete them: Budget, Rent and 1 more.',
  );
  expect(confirm).toHaveTextContent(
    /edits you haven’t synced, so they stay in your vault with the forgotten text until you delete them: Bank\./,
  );
  expect(confirm).toHaveTextContent(
    /can’t tell your notes from the forgotten text.*until you delete them in Settings › Memory & documents: Tax\./,
  );
  expect(confirm).toHaveTextContent(
    /Text synced from the vault into these memories goes too: Harbour\./,
  );
  expect(confirm).toHaveTextContent(
    /aren’t connected now: USB vault\. Row-Bot takes the forgotten text out of them once they are back, except from articles with edits you haven’t synced\./,
  );
});

it('names what stays in the vault before a copy is deleted now, and says so after', async () => {
  const io = controllerFor(review(), [KEPT]);
  io.knowledgeForgetCopy.mockResolvedValue({
    command_id: KEPT.command_id,
    vault: {
      folder: 'Kept notes',
      notes: ['Budget'],
      notes_count: 1,
      unsynced: [],
      unsynced_count: 0,
      whole: ['Tax'],
      whole_count: 1,
      away: [],
      away_count: 0,
      synced: [],
      synced_count: 0,
    },
  });
  io.deleteKnowledgeForgetCopy.mockResolvedValue({
    command_id: KEPT.command_id,
    status: 'deleted',
    stays: ['Tax'],
    stays_count: 1,
    away: [],
    away_count: 0,
  });
  show(io.controller);
  const user = userEvent.setup();
  const dialog = await openBringBack(user);
  await user.click(
    within(dialog).getByRole('button', { name: 'Delete the copy now' }),
  );
  const ask = await screen.findByRole('alertdialog');
  expect(ask).toHaveTextContent('in your vault until you delete them: Budget.');
  expect(ask).toHaveTextContent(
    /can’t tell your notes from the forgotten text .* so the copies stay in your vault.*: Tax\./,
  );
  await user.click(
    within(ask).getByRole('button', { name: 'Delete the copy' }),
  );
  expect(
    await screen.findByText(
      'Deleted the copy of 7 memories forgotten from this chat. Still in your vault: Tax.',
    ),
  ).toBeVisible();
});

it('never says deleted while a vault folder that isn’t connected has a copy', async () => {
  const io = controllerFor(review(), [KEPT]);
  io.knowledgeForgetCopy.mockResolvedValue({
    command_id: KEPT.command_id,
    vault: {
      folder: 'Kept notes',
      notes: [],
      notes_count: 0,
      unsynced: [],
      unsynced_count: 0,
      whole: [],
      whole_count: 0,
      away: ['Notes drive'],
      away_count: 1,
      synced: [],
      synced_count: 0,
    },
  });
  io.deleteKnowledgeForgetCopy.mockResolvedValue({
    command_id: KEPT.command_id,
    status: 'deleted',
    stays: [],
    stays_count: 0,
    away: ['Notes drive'],
    away_count: 1,
  });
  show(io.controller);
  const user = userEvent.setup();
  const dialog = await openBringBack(user);
  await user.click(
    within(dialog).getByRole('button', { name: 'Delete the copy now' }),
  );
  const ask = await screen.findByRole('alertdialog');
  expect(ask).toHaveTextContent(/aren’t connected now.*: Notes drive\./);
  await user.click(
    within(ask).getByRole('button', { name: 'Delete the copy' }),
  );
  expect(
    await screen.findByText(
      /aren’t connected: Notes drive\. The copies there go once they are back, except from articles with edits you haven’t synced\.$/,
    ),
  ).toBeVisible();
  expect(screen.queryByText(/^Deleted/)).toBeNull();
});

it('asks nothing when what stays in the vault can’t be read', async () => {
  const io = controllerFor(review(), [KEPT]);
  io.knowledgeForgetCopy.mockRejectedValue({
    code: 'knowledge_unavailable',
    status: 503,
  });
  show(io.controller);
  const user = userEvent.setup();
  const dialog = await openBringBack(user);
  await user.click(
    within(dialog).getByRole('button', { name: 'Delete the copy now' }),
  );
  expect(await within(dialog).findByRole('alert')).toBeVisible();
  expect(screen.queryByRole('alertdialog')).toBeNull();
  expect(io.deleteKnowledgeForgetCopy).not.toHaveBeenCalled();
});

it('a memory’s card in the open chat says Forgotten, and Remembered again after Undo, without a reload (U79)', async () => {
  const io = controllerFor(review());
  let exists = true;
  const forget = io.executeKnowledgeMaintenance.getMockImplementation()!;
  io.executeKnowledgeMaintenance.mockImplementation(async (command) => {
    exists = false;
    return forget(command);
  });
  const bringBack = io.undoKnowledgeForget.getMockImplementation()!;
  io.undoKnowledgeForget.mockImplementation(async (command) => {
    exists = true;
    return bringBack(command);
  });
  const controller = Object.assign(io.controller, {
    knowledgeEntityDetail: vi.fn(async () => ({
      availability: exists ? 'available' : 'missing',
      id: 'lock',
      subject: 'Bicycle lock',
      revision: REVISION,
    })),
  });
  render(
    <RuntimeContext.Provider
      value={
        { controller } as unknown as React.ContextType<typeof RuntimeContext>
      }
    >
      <OverlayProvider>
        <Chat />
        <MemorySavedCard
          memoryId="lock"
          subject="Bicycle lock"
          action="added"
          messageId="message-a"
          conversation="chat-a"
        />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  const user = userEvent.setup();
  await screen.findByRole('group', { name: 'Remembered: Bicycle lock' });
  await user.click(screen.getByRole('button', { name: 'Chat menu' }));
  await user.click(
    await screen.findByRole('menuitem', {
      name: 'Forget what Row-Bot learned from this chat…',
    }),
  );
  await user.click(
    await screen.findByRole('button', { name: 'Forget 7 memories' }),
  );
  await screen.findByRole('group', { name: 'Forgotten: Bicycle lock' });
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Undo' })),
  );
  expect(
    await screen.findByRole('group', { name: 'Remembered: Bicycle lock' }),
  ).toBeVisible();
});
