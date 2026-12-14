import { afterEach, expect, it, vi } from 'vitest';
import { ClientController } from './controller';
import { FixtureTransport } from './fixtures';

const clients: ClientController[] = [];
afterEach(() => clients.splice(0).forEach((client) => client.dispose()));

it("a fork settles once Row-Bot has made it, not once the original and the sidebar's list have been read again", async () => {
  const transport = new FixtureTransport();
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  controller.setVisible(false);
  await controller.start();
  await controller.selectConversation('conversation-a');
  vi.spyOn(transport, 'command').mockResolvedValue({
    command_id: 'fork-command',
    status: 'completed',
    forked_conversation_id: 'conversation-fork',
  } as Awaited<ReturnType<FixtureTransport['command']>>);
  // Those reads wait their turn behind the chat's live reads (found in CI: past 10 s).
  const never = () => new Promise<never>(() => {});
  const listed = vi
    .spyOn(transport, 'listConversations')
    .mockImplementation(never);
  vi.spyOn(transport, 'getConversation').mockImplementation(never);

  const receipt = await controller.intent(
    'conversation-a',
    'conversation.fork',
    { at_message_id: 'message-1', mode: 'fork' },
    '1',
  );

  expect(receipt.forked_conversation_id).toBe('conversation-fork');
  expect(listed).toHaveBeenCalled(); // the sidebar is still refreshed, after
});
