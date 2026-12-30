import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import { artifactEdits } from './artifact-edits';

function fixture() {
  const state = {
    selectedConversationId: 'chat',
    loadingConversation: false,
    handshake: { client_session_id: 'session' } as {
      client_session_id: string;
    } | null,
    workspace: {
      conversation_id: 'chat',
      revision: '3',
      resources: [
        {
          available: true,
          binding: {
            binding_id: 'binding',
            resource_id: 'design',
            kind: 'artifact',
            revision: '1',
          },
        },
      ],
    },
  };
  const controller = {
    getSnapshot: () => state,
    command: vi.fn(),
    retryCommand: vi.fn(),
    receipt: vi.fn(),
    refreshWorkspace: vi.fn().mockResolvedValue(undefined),
    holdSends: vi.fn(),
  };
  const edit = artifactEdits(
    controller as unknown as ClientController,
    'chat',
    'binding',
  );
  return { state, controller, edit };
}
const payload = {
  operation: 'project_properties',
  name: 'Edited design',
} as const;

it('captures the bound resource and revision without selecting another conversation', async () => {
  const { controller, edit } = fixture();
  controller.command.mockResolvedValue({ status: 'completed' });
  await edit(payload, 'resource-version');
  expect(controller.command).toHaveBeenCalledWith(
    'chat',
    expect.objectContaining({
      type: 'artifact.edit',
      expected_revision: '3',
      payload: expect.objectContaining({
        target: {
          kind: 'artifact',
          binding_id: 'binding',
          binding_revision: '1',
          resource_id: 'design',
          resource_revision: 'resource-version',
        },
      }),
    }),
    expect.any(String),
  );
  expect(controller.refreshWorkspace).toHaveBeenCalledOnce();
});

it('holds a message until the edit is saved and its new version is read (U113)', async () => {
  const { controller, edit } = fixture();
  let saved!: (receipt: object) => void;
  let read!: () => void;
  controller.command.mockReturnValue(new Promise((done) => (saved = done)));
  controller.refreshWorkspace.mockReturnValue(
    new Promise<void>((done) => (read = done)),
  );
  const editing = edit(payload, 'resource-version');
  expect(controller.holdSends).toHaveBeenCalledWith(
    'chat',
    expect.any(Promise),
  );
  let over = false;
  void controller.holdSends.mock.calls[0][1].then(() => (over = true));
  saved({ status: 'completed' });
  await vi.waitFor(() =>
    expect(controller.refreshWorkspace).toHaveBeenCalled(),
  );
  expect(over).toBe(false);
  read();
  await editing;
  expect(over).toBe(true);
});

it.each(['down', 'reconnecting', 'opening'])(
  'says the line is %s instead of that the design left the chat',
  async (line) => {
    const { state, controller, edit } = fixture();
    if (line === 'down') state.handshake = null;
    else if (line === 'reconnecting')
      Object.assign(state, { status: 'reconnecting' });
    else state.loadingConversation = true;
    await expect(edit(payload, 'resource-version')).rejects.toMatchObject({
      code: 'network_unavailable',
    });
    expect(controller.command).not.toHaveBeenCalled();
  },
);

it('reconciles a lost response from its original receipt without resending', async () => {
  const { controller, edit } = fixture();
  controller.command.mockRejectedValue(new TypeError('lost response'));
  await expect(edit(payload, 'resource-version')).rejects.toThrow(
    'lost response',
  );
  const identity = controller.command.mock.calls[0][2];
  controller.receipt.mockResolvedValue({
    status: 'completed',
    command_id: identity,
  });
  await expect(edit(payload, 'resource-version')).resolves.toMatchObject({
    command_id: identity,
  });
  expect(controller.receipt).toHaveBeenCalledWith(identity);
  expect(controller.command).toHaveBeenCalledOnce();
  expect(controller.retryCommand).not.toHaveBeenCalled();
});

it.each([
  ['it never arrived', () => Promise.reject({ code: 'not_found' })],
  ['Row-Bot is done with it', () => Promise.resolve({ status: 'completed' })],
])(
  'makes another edit after one whose answer was lost, once %s (U37)',
  async (_when, answer) => {
    const { controller, edit } = fixture();
    controller.command.mockRejectedValueOnce(new TypeError('lost response'));
    await expect(edit(payload, 'resource-version')).rejects.toThrow();
    const lost = controller.command.mock.calls[0][2];
    controller.receipt.mockImplementation(answer);
    controller.command.mockResolvedValue({ status: 'completed' });

    await edit({ ...payload, name: 'Different' }, 'resource-version');

    expect(controller.receipt).toHaveBeenCalledExactlyOnceWith(lost);
    expect(controller.command).toHaveBeenCalledTimes(2);
    expect(controller.command.mock.calls[1][2]).not.toBe(lost);
    expect(controller.retryCommand).not.toHaveBeenCalled();
  },
);

it('sends the same edit again in the session of a connection made again (U37)', async () => {
  const { controller, edit, state } = fixture();
  controller.command.mockRejectedValueOnce(new TypeError('lost response'));
  await expect(edit(payload, 'resource-version')).rejects.toThrow();
  controller.receipt.mockRejectedValue({ code: 'not_found' });
  controller.retryCommand.mockResolvedValue({ status: 'completed' });
  state.handshake = { client_session_id: 'next session' };

  await edit(payload, 'resource-version');

  expect(controller.retryCommand.mock.calls[0][1]).toMatchObject({
    client_session_id: 'next session',
    command_id: controller.command.mock.calls[0][2],
  });
});

it('does not replace an uncertain action or edit through a retired binding', async () => {
  const { controller, edit, state } = fixture();
  controller.command.mockRejectedValue(new TypeError('lost response'));
  await expect(edit(payload, 'resource-version')).rejects.toThrow();
  controller.receipt.mockResolvedValue({ status: 'admitting' });
  await expect(
    edit({ ...payload, name: 'Different' }, 'resource-version'),
  ).rejects.toMatchObject({ code: 'operation_uncertain' });
  state.selectedConversationId = 'another';
  await expect(edit(payload, 'resource-version')).rejects.toMatchObject({
    code: 'resource_binding_revoked',
  });
  expect(controller.command).toHaveBeenCalledOnce();
});
