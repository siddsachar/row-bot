import { afterEach, expect, it, vi } from 'vitest';
import { ClientController } from './controller';
import { FixtureTransport } from './fixtures';

const clients: ClientController[] = [];
afterEach(() => clients.splice(0).forEach((client) => client.dispose()));

it('says when an answer is not one this page understands, and only then', async () => {
  const transport = new FixtureTransport();
  const answers = vi
    .fn()
    .mockRejectedValueOnce({ code: 'network_unavailable' })
    .mockRejectedValueOnce(new Error('protocol_incompatible'));
  Object.assign(transport, { settingsSnapshot: answers });
  const controller = new ClientController(transport, () => 1);
  clients.push(controller);
  controller.onRefusedAnswer = vi.fn();
  controller.setVisible(false);
  await controller.start();

  await expect(controller.settingsSnapshot()).rejects.toBeDefined();
  expect(controller.onRefusedAnswer).not.toHaveBeenCalled();
  await expect(controller.settingsSnapshot()).rejects.toBeDefined();
  expect(controller.onRefusedAnswer).toHaveBeenCalledOnce();
});
