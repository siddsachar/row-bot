import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { createDocumentProcessingSession } from '../knowledge/DocumentProcessingPanel';
import { createDocumentQueueSession } from '../knowledge/DocumentQueuePanel';
import { createDocumentUploadSession } from '../knowledge/DocumentUploadPanel';
import KnowledgeDocuments from './KnowledgeDocuments';

// Memory switched in a chat or on another device while Documents is open: the
// page's buttons still say what they said, and a press never does more.

type Files = { name: string; size_bytes: number }[];

function open({ off = true, unreadable = false } = {}) {
  /** The server's switch; the page only hears of it when it asks. */
  const memory = { off };
  const state = {
    conversations: [],
    handshake: {
      instance_id: 'instance',
      server_epoch: 'epoch',
      client_session_id: 'session',
      models: [],
    },
  };
  const batches: object[] = [];
  const waiting = (id: string, name: string) => ({
    id,
    name,
    status: 'paused',
    pause_requested: true,
    cancel_requested: false,
    revision: 'row',
  });
  const local = { provider: 'ollama', execution_location: 'local' };
  const controller = {
    getSnapshot: () => state,
    subscribe: () => () => {},
    settingsSnapshot: vi.fn(async () => ({
      revision: 'saved',
      tool_settings_unreadable: unreadable,
      knowledge: { memory_enabled: unreadable ? null : !memory.off },
    })),
    savedDocuments: async () => ({
      schema_version: 1,
      revision: 'one',
      availability: 'available',
      total: 0,
      next_cursor: null,
      items: [],
    }),
    documentQueue: async () => ({
      revision: 'queue',
      availability: 'available',
      total: batches.length,
      next_cursor: null,
      items: [...batches],
    }),
    reviewDocumentUpload: async (files: Files) => ({
      review_id: 'review',
      action: 'document.upload',
      files,
      file_count: files.length,
      total_bytes: files.reduce((total, file) => total + file.size_bytes, 0),
      intent_digest: 'digest',
      processing: 'paused',
      provider_work: false,
    }),
    uploadDocuments: async (command: {
      command_id: string;
      payload: { files: Files };
    }) => {
      const batch_id = `client_${command.command_id.replaceAll('-', '')}`;
      batches.push(waiting(batch_id, command.payload.files[0].name));
      return {
        command_id: command.command_id,
        status: 'completed',
        batch_id,
        processing: 'paused',
        files: command.payload.files.map((file, index) => ({
          ...file,
          id: `upload_${String(index).padStart(32, '0')}`,
          status: 'queued',
        })),
      };
    },
    reviewDocumentProcessing: vi.fn(
      async (
        conversation_id: string,
        batch_id: string,
        revision: string,
        depth = 'read',
      ) => ({
        schema_version: 1,
        action: 'document.batch.process',
        conversation_id,
        batch_id,
        revision,
        policy_digest: 'policy',
        provider_work: true,
        asks: false,
        knowledge_projection_scope: 'saved_knowledge',
        depth: memory.off ? 'search' : depth,
        memory_off: memory.off,
        chat: { ...local, model_ref: 'model:ollama:qwen' },
        embedding: local,
        review_id: 'checked',
      }),
    ),
    executeDocumentProcessing: vi.fn(
      async (
        _conversation: string,
        command: { command_id: string; payload: { batch_id: string } },
      ) => ({
        command_id: command.command_id,
        status: 'completed',
        batch_id: command.payload.batch_id,
        processing: 'admitted',
      }),
    ),
  };
  const queue = createDocumentQueueSession(controller as never);
  const uploads = createDocumentUploadSession(controller as never);
  const processing = createDocumentProcessingSession(controller as never);
  render(
    <RuntimeContext.Provider
      value={
        {
          controller,
          platform: {},
          documentQueueOwner: { get: () => queue },
          documentUploadOwner: { get: () => uploads },
          documentProcessingOwner: { get: () => processing },
        } as never
      }
    >
      <MemoryRouter>
        <OverlayProvider>
          <KnowledgeDocuments scope="" projectNames={{}} />
        </OverlayProvider>
      </MemoryRouter>
    </RuntimeContext.Provider>,
  );
  const add = async (button: string) => {
    fireEvent.change(await screen.findByLabelText('Choose documents'), {
      target: { files: [new File(['synthetic'], 'Boiler manual.txt')] },
    });
    const press = await screen.findByRole('button', { name: button });
    return () => act(async () => void fireEvent.click(press));
  };
  return { memory, controller, batches, waiting, add };
}

const check = () =>
  screen.findByRole('region', { name: 'Document processing' });

it('Add and make searchable never starts reading when memory came on elsewhere: it asks, and the page catches up', async () => {
  const { memory, controller, add } = open();
  const press = await add('Add and make searchable');
  memory.off = false;
  await press();

  // Everything runs on this computer, where Add and read would start by itself.
  const asked = await check();
  expect(
    await within(asked).findByRole('button', { name: 'Start reading' }),
  ).toBeEnabled();
  expect(
    within(asked).getByRole('button', { name: 'Only make searchable' }),
  ).toBeEnabled();
  expect(controller.executeDocumentProcessing).not.toHaveBeenCalled();
  expect(
    await screen.findByText(
      /Memory is on now, so choose below whether Row-Bot reads it\./,
    ),
  ).toBeVisible();
  expect(
    await screen.findByRole('button', {
      name: 'Start reading Boiler manual.txt',
    }),
  ).toBeVisible();
  expect(screen.queryByText(/Memory is off/)).toBeNull();
});

it('Make searchable on a waiting document only asks when memory came on elsewhere', async () => {
  const { memory, controller, batches, waiting } = open();
  batches.push(waiting('client_1', 'Boiler manual.txt'));
  const make = await screen.findByRole('button', {
    name: 'Make Boiler manual.txt searchable',
  });
  memory.off = false;
  await act(async () => void fireEvent.click(make));
  expect(
    await within(await check()).findByRole('button', { name: 'Start reading' }),
  ).toBeEnabled();
  expect(controller.executeDocumentProcessing).not.toHaveBeenCalled();
});

it('Add and read still starts by itself with memory on', async () => {
  const on = open({ off: false });
  await (
    await on.add('Add and read')
  )();
  await vi.waitFor(() =>
    expect(on.controller.executeDocumentProcessing).toHaveBeenCalledOnce(),
  );
});

it('Add and read reads nothing when memory went off elsewhere, and the page catches up', async () => {
  const { memory, controller, add } = open({ off: false });
  const press = await add('Add and read');
  memory.off = true;
  await press();
  expect(
    await within(await check()).findByText(
      'Memory is off, so Row-Bot only makes them searchable.',
    ),
  ).toBeVisible();
  expect(controller.executeDocumentProcessing).not.toHaveBeenCalled();
  expect(
    await screen.findByRole('button', {
      name: 'Make Boiler manual.txt searchable',
    }),
  ).toBeVisible();
});

it('tool settings that cannot be read leave memory off, so nothing offers to read', async () => {
  const { add } = open({ unreadable: true });
  await add('Add and make searchable');
  expect(screen.queryByRole('button', { name: 'Add and read' })).toBeNull();
});
