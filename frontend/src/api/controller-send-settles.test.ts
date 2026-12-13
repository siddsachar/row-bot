import { afterEach, expect, it, vi } from 'vitest';
import { ClientController } from './controller';
import { FixtureTransport } from './fixtures';

const clients: ClientController[] = [];
afterEach(() => clients.splice(0).forEach((client) => client.dispose()));

it("a sent message settles once Row-Bot has it, not once the sidebar's list has been read again", async () => {
  const transport = new FixtureTransport();
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  controller.setVisible(false);
  await controller.start();
  // The list read waits its turn behind the chat's live reads (found live: up to 4 s).
  const listed = vi
    .spyOn(transport, 'listConversations')
    .mockImplementation(() => new Promise(() => {}));

  const receipt = await controller.intent(
    'conversation-a',
    'conversation.submit',
    {
      submission_id: crypto.randomUUID(),
      text: 'What is 17 times 23?',
      attachment_refs: [],
      model_selection: { provider_id: 'fixture', model_ref: 'fixture::model' },
    },
    '1',
  );

  expect(['accepted', 'completed']).toContain(receipt.status);
  expect(listed).toHaveBeenCalled(); // the sidebar is still refreshed, after
});
