import { act, fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { KnowledgeAction } from './KnowledgeEditor';
import KnowledgeEditorDialog from './KnowledgeEditorDialog';
import { createKnowledgeSessions } from './knowledge-sessions';
import { OverlayProvider } from '../../ui/overlays';

function setup() {
  const state = {
    handshake: {
      instance_id: 'instance',
      server_epoch: 'epoch',
      client_session_id: 'session',
    },
  };
  const controller = {
    getSnapshot: () =>
      state as unknown as ReturnType<ClientController['getSnapshot']>,
    knowledgeEditor: vi.fn(async (id: string | null) => ({
      schema_version: 1 as const,
      entity_types: ['fact'],
      entity: id
        ? {
            id,
            revision: 'a'.repeat(64),
            fields: {
              entity_type: 'fact' as const,
              subject: 'Saved subject',
              description: 'Saved description',
              aliases: '',
              tags: '',
            },
            status: 'active' as const,
            created_at: '',
            updated_at: '',
            saved_state: 'saved' as const,
            projection_state: 'unknown' as const,
          }
        : null,
    })),
    reviewKnowledge: vi.fn(
      async (action: KnowledgeAction, payload: Record<string, unknown>) => ({
        schema_version: 1 as const,
        action,
        entity_id: payload.entity_id as string | null,
        // A new entry is reviewed at the store's revision, as the server does.
        revision: (payload.revision as string) || 'c'.repeat(64),
        fields_digest: 'fields-one',
        reuse_entity_id: null,
        review_id: 'review-one',
      }),
    ),
    executeKnowledge: vi.fn(async (command: { command_id: string }) => ({
      schema_version: 1 as const,
      command_id: command.command_id,
      status: 'completed' as const,
      entity_id: 'entry',
      revision: 'b'.repeat(64),
      saved_state: 'saved' as const,
      projection_state: 'pending' as const,
      reused: false,
    })),
    knowledgeReceipt: vi.fn(),
  };
  return createKnowledgeSessions(controller);
}

it('traps the external editor in one dialog, closes with Escape, returns focus, and retains drafts', async () => {
  const owner = setup();
  render(
    <>
      <button onClick={() => owner.open('entry')}>Edit saved subject</button>
      <KnowledgeEditorDialog owner={owner} />
    </>,
  );
  const opener = screen.getByRole('button', { name: 'Edit saved subject' });
  opener.focus();
  fireEvent.click(opener);
  expect(await screen.findByRole('dialog')).toHaveAccessibleName('Edit memory');
  const subject = await screen.findByRole('textbox', { name: 'Subject' });
  fireEvent.change(subject, { target: { value: 'Retained draft' } });
  fireEvent.keyDown(document, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  await vi.waitFor(() => expect(opener).toHaveFocus());
  fireEvent.click(opener);
  expect(await screen.findByRole('textbox', { name: 'Subject' })).toHaveValue(
    'Retained draft',
  );
});

it('Add memory opens a blank editor that creates knowledge', async () => {
  const owner = setup();
  render(
    <>
      <button onClick={() => owner.open(null)}>Add memory</button>
      <KnowledgeEditorDialog owner={owner} />
    </>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Add memory' }));
  const dialog = await screen.findByRole('dialog');
  expect(dialog).toHaveAccessibleName('Add memory');
  expect(await screen.findByRole('textbox', { name: 'Subject' })).toHaveValue(
    '',
  );
  expect(screen.getByRole('combobox', { name: 'Type' })).toHaveDisplayValue(
    'Fact',
  );
  expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
});

it('a completed save tells the page its knowledge changed before any reload', async () => {
  const owner = setup();
  const onMutation = vi.fn();
  render(
    <>
      <button onClick={() => owner.open('entry')}>Edit saved subject</button>
      <KnowledgeEditorDialog owner={owner} onMutation={onMutation} />
    </>,
    { wrapper: OverlayProvider },
  );
  fireEvent.click(screen.getByRole('button', { name: 'Edit saved subject' }));
  const subject = await screen.findByRole('textbox', { name: 'Subject' });
  expect(onMutation).not.toHaveBeenCalled();
  fireEvent.change(subject, { target: { value: 'Changed subject' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  // It closes and says so, rather than staying open as if nothing happened (U79).
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(await screen.findByText('Changed subject saved.')).toBeInTheDocument();
  expect(onMutation).toHaveBeenCalledTimes(1);
  // Opened again, it is read again: it can be changed further at once.
  fireEvent.click(screen.getByRole('button', { name: 'Edit saved subject' }));
  await vi.waitFor(() =>
    expect(screen.getByRole('textbox', { name: 'Subject' })).toHaveValue(
      'Saved subject',
    ),
  );
  expect(screen.queryByText(/^Saved\./)).toBeNull();
});

it('a summary is edited in one box, and saved like any other memory', async () => {
  const owner = setup();
  render(
    <>
      <button onClick={() => owner.open('entry', 'Field guide.pdf')}>
        Edit summary
      </button>
      <button onClick={() => owner.open('entry')}>Edit the memory</button>
      <KnowledgeEditorDialog owner={owner} />
    </>,
    { wrapper: OverlayProvider },
  );
  fireEvent.click(screen.getByRole('button', { name: 'Edit summary' }));
  const dialog = await screen.findByRole('dialog', { name: 'Edit summary' });
  const box = await screen.findByRole('textbox');
  expect(box).toHaveValue('Saved description');
  expect(dialog).toHaveTextContent('Field guide.pdf');
  expect(screen.queryByRole('combobox')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull();
  expect(screen.queryByRole('button', { name: /^Relations/ })).toBeNull();
  fireEvent.change(box, { target: { value: 'Birds of the coast.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(await screen.findByText('Summary saved.')).toBeInTheDocument();
  // From the memories it opens whole.
  fireEvent.click(screen.getByRole('button', { name: 'Edit the memory' }));
  expect(
    await screen.findByRole('textbox', { name: 'Subject' }),
  ).toBeInTheDocument();
});

it('Add memory closes once the memory is saved', async () => {
  const owner = setup();
  render(
    <>
      <button onClick={() => owner.open(null)}>Add memory</button>
      <KnowledgeEditorDialog owner={owner} />
    </>,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Add memory' }));
  fireEvent.change(await screen.findByRole('textbox', { name: 'Subject' }), {
    target: { value: 'Favourite fruit is kiwi' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
});

/** A store that keeps what is saved and refuses a change made for another version, as Row-Bot does. */
function store() {
  type Fields = Record<
    'entity_type' | 'subject' | 'description' | 'aliases' | 'tags',
    string
  >;
  const kept = new Map<string, { version: number; fields: Fields }>();
  const sent: { type: string; revision: unknown }[] = [];
  const revision = (id: string) =>
    String(kept.get(id)?.version ?? 0).padStart(64, '0');
  const state = {
    handshake: {
      instance_id: 'instance',
      server_epoch: 'epoch',
      client_session_id: 'session',
    },
  };
  const entity = (id: string) => ({
    id,
    revision: revision(id),
    fields: { ...kept.get(id)!.fields },
    status: 'active' as const,
    created_at: '',
    updated_at: '',
    saved_state: 'saved' as const,
    projection_state: 'unknown' as const,
  });
  const controller = {
    getSnapshot: () => state,
    knowledgeEditor: vi.fn(async (id: string | null) => ({
      schema_version: 1,
      entity_types: ['fact'],
      entity: id ? entity(id) : null,
    })),
    reviewKnowledge: vi.fn(
      async (type: KnowledgeAction, payload: Record<string, unknown>) => {
        sent.push({ type, revision: payload.revision });
        const id = payload.entity_id as string | null;
        if (id && payload.revision !== revision(id))
          throw { code: 'knowledge_changed', status: 409 };
        return {
          action: type,
          entity_id: id,
          revision: id ? revision(id) : 'c'.repeat(64),
          fields_digest: 'fields',
          reuse_entity_id: null,
          review_id: 'review',
        };
      },
    ),
    executeKnowledge: vi.fn(
      async (command: {
        command_id: string;
        payload: Record<string, unknown>;
      }) => {
        const id = (command.payload.entity_id as string | null) ?? 'added';
        kept.set(id, {
          version: (kept.get(id)?.version ?? 0) + 1,
          fields: command.payload.fields as Fields,
        });
        return {
          command_id: command.command_id,
          status: 'completed',
          entity_id: id,
          revision: revision(id),
          saved_state: 'saved',
          projection_state: 'pending',
          reused: false,
        };
      },
    ),
    knowledgeReceipt: vi.fn(),
  };
  const owner = createKnowledgeSessions(
    controller as unknown as Parameters<typeof createKnowledgeSessions>[0],
  );
  return { owner, kept, sent, controller };
}

it('a memory just added is corrected at once, and again, with no old "Saved." in view (U143)', async () => {
  const { owner, kept, sent } = store();
  render(
    <>
      <button onClick={() => owner.open(null)}>Add</button>
      <button onClick={() => owner.open('added')}>Edit</button>
      <KnowledgeEditorDialog owner={owner} />
    </>,
    { wrapper: OverlayProvider },
  );
  const write = async (opener: string, label: string, value: string) => {
    fireEvent.click(screen.getByRole('button', { name: opener }));
    const box = await screen.findByRole('textbox', { name: label });
    await vi.waitFor(() => expect(box).toBeEnabled());
    expect(screen.queryByText(/^Saved\./)).toBeNull();
    fireEvent.change(box, { target: { value } });
  };
  const save = async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await vi.waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  };
  await write('Add', 'Subject', 'Garden gate');
  await save();
  // Nothing of it waits to be saved any more: leaving the page asks nothing.
  expect(owner.hasRetained()).toBe(false);
  await write('Edit', 'Description', 'The gate is green.');
  await save();
  await write('Edit', 'Description', 'The gate is blue.');
  await save();
  expect(kept.get('added')).toMatchObject({
    version: 3,
    fields: { subject: 'Garden gate', description: 'The gate is blue.' },
  });
  expect(sent.slice(1).map((change) => change.type)).toEqual([
    'knowledge.edit',
    'knowledge.edit',
  ]);
  expect(sent.slice(1).every((change) => change.revision)).toBe(true);
});

it('says beside Save why nothing was saved when the memory changed meanwhile', async () => {
  const { owner, kept } = store();
  const fields = {
    entity_type: 'fact',
    subject: 'Gate',
    description: 'Green.',
    aliases: '',
    tags: '',
  };
  kept.set('gate', { version: 1, fields });
  render(
    <>
      <button onClick={() => owner.open('gate')}>Edit</button>
      <KnowledgeEditorDialog owner={owner} />
    </>,
    { wrapper: OverlayProvider },
  );
  fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
  const box = await screen.findByRole('textbox', { name: 'Description' });
  fireEvent.change(box, { target: { value: 'Blue.' } });
  kept.set('gate', { version: 2, fields: { ...fields, description: 'Red.' } });
  const button = screen.getByRole('button', { name: 'Save' });
  fireEvent.click(button);
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('This memory changed meanwhile');
  expect(
    alert.compareDocumentPosition(button) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(box).toHaveValue('Blue.');
  expect(kept.get('gate')?.fields.description).toBe('Red.');
});

it('a memory linked or replaced in its window is read again there, so it can be changed at once', async () => {
  const { owner, kept, sent, controller } = store();
  const fields = {
    entity_type: 'fact',
    subject: 'Gate',
    description: 'Green.',
    aliases: '',
    tags: '',
  };
  kept.set('gate', { version: 1, fields });
  const listeners = new Set<() => void>();
  const receipt = null as { status: 'completed' } | null;
  const links = {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getSnapshot: () => state,
  };
  let state = {
    anchor: null,
    relations: null,
    targets: null,
    selected: null,
    query: '',
    relationType: 'knows',
    direction: 'outgoing',
    review: null,
    receipt,
    busy: false,
    pending: false,
    revoked: false,
    error: '',
  };
  render(
    <KnowledgeEditorDialog
      owner={{ ...owner, relations: () => links as never }}
    />,
    { wrapper: OverlayProvider },
  );
  act(() => owner.open('gate'));
  const box = await screen.findByRole('textbox', { name: 'Description' });
  // Replaced below, which is a new version of it.
  kept.set('gate', { version: 2, fields });

  state = { ...state, receipt: { status: 'completed' } };
  act(() => listeners.forEach((listener) => listener()));
  await vi.waitFor(() =>
    expect(controller.knowledgeEditor).toHaveBeenCalledTimes(2),
  );
  await vi.waitFor(() => expect(box).toBeEnabled());
  fireEvent.change(box, { target: { value: 'Blue.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await vi.waitFor(() =>
    expect(kept.get('gate')?.fields.description).toBe('Blue.'),
  );
  expect(sent).toHaveLength(1);
});
