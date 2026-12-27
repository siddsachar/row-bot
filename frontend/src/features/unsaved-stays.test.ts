import { webcrypto } from 'node:crypto';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ClientController } from '../api/controller';
import { FixtureTransport } from '../api/fixtures';
import type { ClientState, WorkspaceEditableFile } from '../api/types';
import { createDocumentUploadSession } from './knowledge/DocumentUploadPanel';
import { createControllerDesignSessions } from './panels/artifact-design-controller';
import { createWorkspaceEditSessions } from './panels/workspace-edit-sessions';
import { createAuthenticatedEditorOwner } from './settings/authenticated-editor-owner';
import { createTaskEditSessions } from './tasks/task-edit-sessions';

const CHAT = 'conversation-a';
const resource = (kind: 'workspace' | 'artifact') => ({
  resource_ref: `${CHAT}:${kind}`,
  title: kind,
  available: true,
  resource_revision: '1',
  binding: {
    binding_id: kind,
    conversation_id: CHAT,
    revision: '1',
    kind,
    resource_id: `${kind}-1`,
  },
});

class Server extends FixtureTransport {
  instance = '';
  session = '';
  text = 'Saved text';
  workspace = async (id: string) =>
    ({
      conversation_id: id,
      revision: '1',
      resources: [resource('workspace'), resource('artifact')],
    }) as unknown as NonNullable<ClientState['workspace']>;
  workspaceEditableFile = vi.fn(
    async (chat: string, binding: string, path: string) =>
      ({
        resource_id: 'workspace-1',
        conversation_id: chat,
        binding_id: binding,
        relative_path: path,
        resource_revision: '1',
        binding_revision: '1',
        target: 'workspace',
        status: 'text',
        content: this.text,
        digest: 'a'.repeat(64),
      }) as unknown as WorkspaceEditableFile,
  );
  override async connect(signal?: AbortSignal) {
    const view = await super.connect(signal);
    return {
      ...view,
      instance_id: this.instance || view.instance_id,
      client_session_id: this.session || view.client_session_id,
    };
  }
}

let server: Server;
let controller: ClientController;
const flush = async () => {
  for (let i = 0; i < 60; i++) await Promise.resolve();
};

beforeEach(async () => {
  vi.stubGlobal('crypto', webcrypto);
  server = new Server();
  controller = new ClientController(server, () => 1);
  await controller.start();
  await controller.selectConversation(CHAT);
  await flush();
});
afterEach(async () => {
  controller.dispose();
  await flush();
  vi.unstubAllGlobals();
});

/** Something typed and not saved, in each kind of editor. */
async function write() {
  const files = createWorkspaceEditSessions(controller);
  const file = files.forBinding(CHAT, 'workspace');
  file.open('notes.txt');
  await file.getSnapshot().session!.load();
  file.getSnapshot().session!.setDraft('Unsaved file text');

  const designs = createControllerDesignSessions(controller);
  const design = () =>
    designs.get(
      CHAT,
      controller
        .getSnapshot()
        .workspace!.resources.find((item) => item.binding.kind === 'artifact')!,
    );
  design().form.set('presetName', 'Unsaved brand');
  design().form.markDirty('presetName', '1');

  const workflows = createTaskEditSessions(controller);
  const workflow = workflows.open('task')!;
  workflow.session.get('draft', '');
  workflow.session.set('draft', 'Unsaved steps', true);

  // Knowledge, Buddy, skills, wiki, channels, apps and the Settings editors share this owner.
  const settings = createAuthenticatedEditorOwner(controller, () => {
    let text = '';
    return {
      write: (value: string) => (text = value),
      read: () => text,
      hasRetained: () => text !== '',
      dispose: () => (text = ''),
    };
  });
  settings.get()!.write('Unsaved field');

  const uploads = createAuthenticatedEditorOwner(controller, () =>
    createDocumentUploadSession(controller),
  );
  uploads.get()!.session.select([new File(['text'], 'chosen.txt')]);

  return {
    file,
    design,
    read: () => ({
      file: file.getSnapshot().session?.getSnapshot().draft ?? null,
      design: design().form.getSnapshot().presetName,
      workflow: workflow.session.get('draft', ''),
      settings: settings.get()?.read(),
      documents: uploads
        .get()
        ?.session.getSnapshot()
        .files.map((item) => item.name)
        .join(),
    }),
    hidden: () => ({
      file: file.getSnapshot().accessible,
      settings: settings.get(),
      documents: uploads.get(),
    }),
    dispose: () => {
      files.dispose();
      designs.dispose();
      workflows.dispose();
      settings.dispose();
      uploads.dispose();
    },
  };
}
const unsaved = {
  file: 'Unsaved file text',
  design: 'Unsaved brand',
  workflow: 'Unsaved steps',
  settings: 'Unsaved field',
  documents: 'chosen.txt',
};
const nothing = {
  file: null,
  design: '',
  workflow: '',
  settings: '',
  documents: '',
};

async function refuse() {
  server.scenario = 'unauthorized';
  await controller.reconnect();
  await flush();
  expect(controller.getSnapshot().status).toBe('unauthorized');
}
async function signIn() {
  server.scenario = 'normal';
  await controller.reconnect();
  await controller.selectConversation(CHAT);
  await flush();
  expect(controller.getSnapshot().status).toBe('ready');
}

it('keeps unsaved text while the line is down and once it is back', async () => {
  const editors = await write();
  await controller.setOnline(false);
  await flush();
  expect(controller.getSnapshot().status).toBe('disconnected');
  expect(editors.read()).toEqual(unsaved);
  await controller.setOnline(true);
  await flush();
  expect(controller.getSnapshot().status).toBe('ready');
  expect(editors.read()).toEqual(unsaved);
  editors.dispose();
});

it('keeps unsaved text through a new sign-in, showing nothing private until then', async () => {
  const editors = await write();
  await refuse();
  expect(editors.hidden()).toEqual({
    file: false,
    settings: undefined,
    documents: undefined,
  });
  server.session = '00000000-0000-4000-8000-000000000042';
  await signIn();
  editors.file.open('notes.txt');
  expect(editors.read()).toEqual(unsaved);
  editors.dispose();
});

it('drops unsaved text when another Row-Bot is behind the page', async () => {
  const editors = await write();
  await refuse();
  server.instance = 'another-installation';
  await signIn();
  editors.file.open('notes.txt');
  expect(editors.read()).toEqual(nothing);
  editors.dispose();
});

it('says a save cannot be sent while the line is down, and sends it afterwards', async () => {
  const editors = await write();
  const command = vi.spyOn(controller, 'command');
  await controller.setOnline(false);
  await flush();
  const session = editors.file.getSnapshot().session!;
  await session.commit();
  expect(command).not.toHaveBeenCalled();
  expect(session.getSnapshot()).toMatchObject({
    draft: 'Unsaved file text',
    uncertain: false,
    busy: false,
  });
  expect(session.getSnapshot().error).toContain('nothing was saved');
  await controller.setOnline(true);
  await flush();
  void session.commit();
  await flush();
  expect(command).toHaveBeenCalledOnce();
  expect(command.mock.calls[0]?.[1].payload).toMatchObject({
    content: 'Unsaved file text',
  });
  editors.dispose();
});
