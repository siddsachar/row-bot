import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { ClientController } from '../../api/controller';
import { FixtureTransport } from '../../api/fixtures';
import type { LiveUpdates } from '../../api/live-updates';
import type { ProjectView } from '../../api/types';
import { provideLive } from '../../live';
import { createFakePlatform } from '../../platform/fake';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { createAuthenticatedEditorOwner } from '../settings/authenticated-editor-owner';
import {
  createDocumentUploadSession,
  type DocumentUploadController,
} from '../knowledge/DocumentUploadPanel';
import {
  createDocumentProcessingSession,
  type DocumentProcessingController,
} from '../knowledge/DocumentProcessingPanel';
import {
  createDocumentQueueSession,
  type DocumentQueueController,
} from '../knowledge/DocumentQueuePanel';
import ProjectPage from './ProjectPage';

// Projects (5.6 P4): a project's Documents card, against the fixture client.

const clients: ClientController[] = [];
const NO_LIVE = { subscribe: () => () => {} } as unknown as LiveUpdates;
afterEach(() => {
  provideLive(NO_LIVE);
  clients.splice(0).forEach((controller) => controller.dispose());
});

function project(overrides: Partial<ProjectView> = {}): ProjectView {
  return {
    id: 'p-writing',
    name: 'Writing',
    icon: 'pen',
    colour: 'blue',
    description: '',
    instructions: '',
    defaults: {},
    revision: '1',
    created_at: '2026-12-01T09:00:00',
    updated_at: '2026-12-01T09:00:00',
    archived: false,
    chat_count: 0,
    last_used_at: '2026-12-01T09:00:00',
    ...overrides,
  };
}

/** Knowledge's upload, faked at its controller: every file lands as a document being read. */
function uploadController(
  controller: ClientController,
  transport: FixtureTransport,
): DocumentUploadController {
  return {
    getSnapshot: controller.getSnapshot,
    subscribe: controller.subscribe,
    reviewDocumentUpload: async (files) => ({
      review_id: 'review',
      action: 'document.upload',
      files,
      file_count: files.length,
      total_bytes: files.reduce((total, item) => total + item.size_bytes, 0),
      intent_digest: 'digest',
      processing: 'paused',
      provider_work: false,
    }),
    uploadDocuments: async (command) => {
      const files = command.payload.files.map((item, index) => ({
        ...item,
        id: `upload_${String(index + 1).padStart(32, '0')}`,
        status: 'queued' as const,
      }));
      for (const file of files)
        transport.knowledgeDocuments.push({
          ...transport.knowledgeDocuments[0],
          id: file.id,
          name: file.name,
          status: 'queued',
          stage: 'paused',
          record_state: 'job_only',
        });
      return {
        command_id: command.command_id,
        status: 'completed',
        batch_id: `client_${command.command_id.replaceAll('-', '')}`,
        processing: 'paused',
        files,
      };
    },
    documentUploadReceipt: async (command_id) => ({
      command_id,
      status: 'partial',
    }),
  };
}

/** Knowledge's queue and reading, faked at their controllers: a model in `place` reads the documents. */
function readingControllers(
  controller: ClientController,
  transport: FixtureTransport,
  place: 'local' | 'cloud',
) {
  const waiting = () =>
    transport.knowledgeDocuments.filter((item) => item.id.startsWith('upload'));
  const shared = {
    getSnapshot: controller.getSnapshot,
    subscribe: controller.subscribe,
  };
  let batch = '';
  const queue = {
    ...shared,
    documentQueue: async () => ({
      revision: 'queue',
      availability: 'available',
      total: 1,
      next_cursor: null,
      items: [
        {
          id: batch,
          name: waiting()[0]?.name ?? '',
          status: 'paused',
          pause_requested: false,
          cancel_requested: false,
          revision: 'row',
        },
      ],
    }),
  } as unknown as DocumentQueueController;
  const started = vi.fn();
  const processing = {
    ...shared,
    reviewDocumentProcessing: async (
      conversation_id: string,
      batch_id: string,
    ) => ({
      schema_version: 1,
      action: 'document.batch.process',
      conversation_id,
      batch_id,
      revision: 'scope',
      policy_digest: 'policy',
      provider_work: true,
      asks: place !== 'local',
      knowledge_projection_scope: 'saved_knowledge',
      depth: 'read',
      review_id: 'review',
      chat: {
        provider_id: place === 'local' ? 'ollama' : 'openai',
        model_ref: 'model:reader:synthetic',
        execution_location: place,
      },
      embedding: { provider: 'local', execution_location: 'local' },
    }),
    executeDocumentProcessing: async (
      _: string,
      original: { command_id: string; payload: { batch_id: string } },
    ) => {
      started(original.payload.batch_id);
      waiting().forEach((item) =>
        Object.assign(item, { status: 'extracting', stage: 'extract' }),
      );
      return {
        command_id: original.command_id,
        status: 'completed',
        batch_id: original.payload.batch_id,
        processing: 'admitted',
      };
    },
  } as unknown as DocumentProcessingController;
  return {
    started,
    uploaded: (id: string) => (batch = id),
    documentQueueOwner: createAuthenticatedEditorOwner(controller, () =>
      createDocumentQueueSession(queue),
    ),
    documentProcessingOwner: createAuthenticatedEditorOwner(controller, () =>
      createDocumentProcessingSession(processing),
    ),
  };
}

async function setup(
  prepare?: (transport: FixtureTransport) => void,
  {
    archived = false,
    reads,
  }: { archived?: boolean; reads?: 'local' | 'cloud' } = {},
) {
  const transport = new FixtureTransport({ conversationCount: 1 });
  transport.projectsData.push(project({ archived }));
  prepare?.(transport);
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  await controller.start();
  const reading = reads && readingControllers(controller, transport, reads);
  const uploads = uploadController(controller, transport);
  const documentUploadOwner = createAuthenticatedEditorOwner(controller, () =>
    createDocumentUploadSession({
      ...uploads,
      uploadDocuments: async (...args) => {
        const receipt = await uploads.uploadDocuments(...args);
        reading?.uploaded(receipt.batch_id ?? '');
        return receipt;
      },
    }),
  );
  render(
    <MemoryRouter initialEntries={['/projects/p-writing']}>
      <RuntimeContext.Provider
        value={{
          controller,
          platform: createFakePlatform(),
          documentUploadOwner,
          documentQueueOwner: reading?.documentQueueOwner,
          documentProcessingOwner: reading?.documentProcessingOwner,
        }}
      >
        <OverlayProvider>
          <Routes>
            <Route path="/projects/:projectId" element={<ProjectPage />} />
          </Routes>
        </OverlayProvider>
      </RuntimeContext.Provider>
    </MemoryRouter>,
  );
  const card = await screen.findByRole('region', { name: 'Documents' });
  return { transport, card, started: reading?.started ?? vi.fn() };
}

/** Upload one file from the project's card, up to its Add buttons. */
async function chooseFile(
  user: ReturnType<typeof userEvent.setup>,
  card: HTMLElement,
) {
  await user.click(await within(card).findByRole('button', { name: 'Upload' }));
  const dialog = await screen.findByRole('dialog', {
    name: 'Upload documents',
  });
  fireEvent.change(within(dialog).getByLabelText('Choose documents'), {
    target: { files: [new File(['synthetic'], 'Chapter one.md')] },
  });
  return dialog;
}

it('an empty Documents card says what it is for and offers Add from Knowledge and Upload', async () => {
  const { card } = await setup();
  expect(
    await within(card).findByText(
      'Chats in this project search these documents. Add some from Knowledge or upload new ones.',
    ),
  ).toBeVisible();
  expect(
    within(card).getByRole('button', { name: 'Add from Knowledge' }),
  ).toBeVisible();
  expect(within(card).getByRole('button', { name: 'Upload' })).toBeVisible();
});

it('reads again when projects change, but never once its project is gone; Undo brings it back', async () => {
  // The server's `projects` live update, sent by hand.
  const heard = new Set<() => void>();
  provideLive({
    subscribe: (topic: string, listener: () => void) => {
      if (topic !== 'projects') return () => {};
      heard.add(listener);
      return () => heard.delete(listener);
    },
  } as unknown as LiveUpdates);
  const changed = () =>
    act(async () => heard.forEach((listener) => listener()));
  const { transport, card } = await setup();
  await within(card).findByRole('button', { name: 'Add from Knowledge' });
  const read = vi.spyOn(transport, 'listProjectDocuments');

  // Another window adds a document.
  const [first] = transport.knowledgeDocuments;
  await transport.addProjectDocuments('p-writing', {
    document_ids: [first.id],
  });
  await changed();
  expect(await within(card).findByText(first.name)).toBeVisible();
  expect(read).toHaveBeenCalled();

  // The project is deleted while its page is open.
  read.mockClear();
  await transport.deleteProject('p-writing', { delete_chats: false });
  await changed();
  expect(await screen.findByText('Project not found')).toBeVisible();
  expect(read).not.toHaveBeenCalled();

  await transport.restoreProject('p-writing');
  await changed();
  expect(
    await within(
      await screen.findByRole('region', { name: 'Documents' }),
    ).findByText(first.name),
  ).toBeVisible();
  await waitFor(() => expect(read).toHaveBeenCalled());
});

it('adds two documents from Knowledge in one go and lists them', async () => {
  const user = userEvent.setup();
  const { transport, card } = await setup();
  const add = vi.spyOn(transport, 'addProjectDocuments');
  await user.click(
    await within(card).findByRole('button', { name: 'Add from Knowledge' }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Add from Knowledge',
  });
  expect(within(dialog).getByRole('button', { name: 'Add' })).toBeDisabled();
  await user.click(
    await within(dialog).findByRole('checkbox', { name: 'Field notes.md' }),
  );
  await user.click(
    within(dialog).getByRole('checkbox', { name: 'Reading list.txt' }),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Add 2' }));

  expect(add).toHaveBeenCalledTimes(1);
  expect(add.mock.calls[0][0]).toBe('p-writing');
  expect(add.mock.calls[0][1].document_ids).toEqual([
    'document-1',
    'document-3',
  ]);
  const list = await within(card).findByRole('list', { name: 'Documents' });
  expect(
    within(list)
      .getAllByRole('listitem')
      .map((row) => row.textContent),
  ).toEqual(['Field notes.md', 'Reading list.txt']);
  expect(screen.queryByRole('dialog')).toBeNull();

  // Opened again, the documents already in the project say so, with no box to
  // untick (which would read as "remove"); the others can still be ticked.
  await user.click(
    within(card).getByRole('button', { name: 'Add from Knowledge' }),
  );
  const again = await screen.findByRole('dialog', {
    name: 'Add from Knowledge',
  });
  const unticked = await within(again).findByRole('checkbox', {
    name: 'Budget 2027.pdf',
  });
  expect(unticked).not.toBeChecked();
  expect(within(again).getAllByRole('checkbox')).toEqual([unticked]);
  const held = within(again)
    .getByText('Field notes.md')
    .closest('li') as HTMLElement;
  expect(held).toHaveTextContent('Field notes.mdIn this project');
});

it('Always include turns on and off, names its state and explains itself', async () => {
  const user = userEvent.setup();
  const { transport, card } = await setup((fixture) => {
    fixture.projectDocumentLinks.set('p-writing', [
      { id: 'document-2', always_include: false, added_at: '2026-12-01' },
    ]);
  });
  const update = vi.spyOn(transport, 'updateProjectDocument');
  const toggle = await within(card).findByRole('button', {
    name: 'Always include Budget 2027.pdf',
  });
  expect(within(card).queryByText('Always included')).toBeNull();
  const note =
    'Always-included documents go in full with every message, as far as the model’s window allows; the rest are searched.';
  expect(within(card).queryByText(note)).toBeNull();

  await user.click(toggle);
  expect(update).toHaveBeenLastCalledWith(
    'p-writing',
    'document-2',
    { always_include: true },
    expect.anything(),
  );
  expect(await within(card).findByText(note)).toBeVisible();
  // The row says so in words, and the button now offers the way back.
  expect(within(card).getByText('Always included')).toBeVisible();
  expect(toggle).toHaveAccessibleName('Stop always including Budget 2027.pdf');

  await user.click(toggle);
  expect(update).toHaveBeenLastCalledWith(
    'p-writing',
    'document-2',
    { always_include: false },
    expect.anything(),
  );
  await vi.waitFor(() =>
    expect(toggle).toHaveAccessibleName('Always include Budget 2027.pdf'),
  );
  expect(within(card).queryByText('Always included')).toBeNull();
  expect(within(card).queryByText(note)).toBeNull();
});

it('Remove takes a document out of the project, and Undo puts it back as it was', async () => {
  const user = userEvent.setup();
  const { transport, card } = await setup((fixture) => {
    fixture.projectDocumentLinks.set('p-writing', [
      { id: 'document-1', always_include: true, added_at: '2026-12-01' },
      { id: 'document-2', always_include: false, added_at: '2026-12-01' },
    ]);
  });
  const remove = vi.spyOn(transport, 'removeProjectDocument');
  await user.click(
    await within(card).findByRole('button', {
      name: 'Remove Field notes.md from project',
    }),
  );
  expect(remove).toHaveBeenCalledWith(
    'p-writing',
    'document-1',
    expect.anything(),
  );
  await vi.waitFor(() =>
    expect(within(card).queryByText('Field notes.md')).toBeNull(),
  );
  expect(within(card).getByText('Budget 2027.pdf')).toBeVisible();
  // It stays in Knowledge.
  expect(
    transport.knowledgeDocuments.some((item) => item.id === 'document-1'),
  ).toBe(true);

  // The notice's Undo (a pointer-captured toast: clicked as the toast tests do).
  fireEvent.click(await screen.findByRole('button', { name: 'Undo' }));
  expect(
    await within(card).findByRole('button', {
      name: 'Stop always including Field notes.md',
    }),
  ).toBeVisible();
});

it('an archived project shows its documents without Add or Upload, and Always include is held', async () => {
  const { card } = await setup(
    (fixture) => {
      fixture.projectDocumentLinks.set('p-writing', [
        { id: 'document-1', always_include: false, added_at: '2026-12-01' },
      ]);
    },
    { archived: true },
  );
  expect(
    await within(card).findByRole('button', {
      name: 'Always include Field notes.md',
    }),
  ).toBeDisabled();
  expect(
    within(card).queryByRole('button', { name: 'Add from Knowledge' }),
  ).toBeNull();
  expect(within(card).queryByRole('button', { name: 'Upload' })).toBeNull();
});

it('says when the project holds as many documents as it can', async () => {
  const user = userEvent.setup();
  const { transport, card } = await setup();
  vi.spyOn(transport, 'addProjectDocuments').mockRejectedValue({
    code: 'project_documents_full',
    status: 409,
  });
  await user.click(
    await within(card).findByRole('button', { name: 'Add from Knowledge' }),
  );
  const dialog = await screen.findByRole('dialog', {
    name: 'Add from Knowledge',
  });
  await user.click(
    await within(dialog).findByRole('checkbox', { name: 'Field notes.md' }),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Add 1' }));
  expect(await within(dialog).findByRole('alert')).toHaveTextContent(
    'This project has 100 documents, the most it can hold. Remove one first.',
  );
});

it("Upload goes through Knowledge's upload and adds what it uploaded to the project", async () => {
  const user = userEvent.setup();
  const { transport, card } = await setup();
  const add = vi.spyOn(transport, 'addProjectDocuments');
  await user.click(await within(card).findByRole('button', { name: 'Upload' }));
  const dialog = await screen.findByRole('dialog', {
    name: 'Upload documents',
  });
  fireEvent.change(within(dialog).getByLabelText('Choose documents'), {
    target: { files: [new File(['synthetic'], 'Chapter one.md')] },
  });
  expect(add).not.toHaveBeenCalled();
  await user.click(
    within(dialog).getByRole('button', { name: 'Add documents' }),
  );

  await vi.waitFor(() => expect(add).toHaveBeenCalledTimes(1));
  expect(add.mock.calls[0][1].document_ids).toEqual([
    `upload_${'1'.padStart(32, '0')}`,
  ]);
  // The upload's own words stay in view: it waits, paused, to be processed.
  expect(await within(dialog).findByRole('status')).toHaveTextContent(
    '1 document added',
  );
  await user.click(within(dialog).getByRole('button', { name: 'Close' }));
  const list = await within(card).findByRole('list', { name: 'Documents' });
  expect(within(list).getByText('Chapter one.md')).toBeVisible();
  // Reviewed uploads wait, paused, until they are processed: the row says so and where.
  expect(within(list).getByText(/Not read yet/)).toBeVisible();
  expect(
    within(list).getByRole('link', { name: 'Start reading' }),
  ).toHaveAttribute('href', '/?tab=knowledge&view=documents');
});

it('Add and read uploads to the project and reads it on this computer in one press, also with the dialog closed', async () => {
  const user = userEvent.setup();
  const { card, started } = await setup(undefined, { reads: 'local' });
  const dialog = await chooseFile(user, card);
  await user.click(
    within(dialog).getByRole('button', { name: 'Add and read' }),
  );
  await user.click(within(dialog).getByRole('button', { name: 'Close' }));

  await vi.waitFor(() => expect(started).toHaveBeenCalledOnce());
  // Its row says so without a reload, and has nothing left to press.
  expect(await within(card).findByText('Being read…')).toBeVisible();
  expect(
    within(card).queryByRole('link', { name: 'Start reading' }),
  ).toBeNull();
});

it('Add and read asks in the same dialog before a cloud model gets a document', async () => {
  const user = userEvent.setup();
  const { card, started } = await setup(undefined, { reads: 'cloud' });
  const dialog = await chooseFile(user, card);
  await user.click(
    within(dialog).getByRole('button', { name: 'Add and read' }),
  );

  const start = await within(dialog).findByRole('button', {
    name: 'Start reading',
  });
  expect(started).not.toHaveBeenCalled();
  await user.click(start);
  await vi.waitFor(() => expect(started).toHaveBeenCalledOnce());
  expect(
    await within(dialog).findByText(/Row-Bot is working on it/),
  ).toBeVisible();
});

it('Add only leaves an uploaded document unread', async () => {
  const user = userEvent.setup();
  const { card, started } = await setup(undefined, { reads: 'local' });
  const dialog = await chooseFile(user, card);
  await user.click(within(dialog).getByRole('button', { name: 'Add only' }));
  expect(await within(card).findByText(/Not read yet/)).toBeVisible();
  expect(started).not.toHaveBeenCalled();
});

it('offers to make a waiting document searchable, not to read it, while memory is off', async () => {
  const { card } = await setup((transport) => {
    transport.projectDocumentLinks.set('p-writing', [
      { id: 'waiting', always_include: false, added_at: '2026-12-01T09:00:00' },
    ]);
    transport.knowledgeDocuments.push({
      ...transport.knowledgeDocuments[0],
      id: 'waiting',
      name: 'Boiler manual.pdf',
      status: 'queued',
      stage: 'paused',
      record_state: 'job_only',
    });
    const list = transport.listProjectDocuments.bind(transport);
    transport.listProjectDocuments = async (...args) => ({
      ...(await list(...args)),
      memory_off: true,
    });
  });
  expect(
    await within(card).findByRole('link', { name: 'Make searchable' }),
  ).toHaveAttribute('href', '/?tab=knowledge&view=documents');
  expect(within(card).queryByText('Start reading')).toBeNull();
});
