import { afterEach, expect, it, vi } from 'vitest';
import { getApproval } from '../../../contracts/client-platform/v1/typescript/client';
import { ClientController } from './controller';
import { FixtureTransport } from './fixtures';

afterEach(() => vi.unstubAllGlobals());

const view = {
  id: 'approval-a',
  status: 'pending',
  revision: '0',
  policy_revision: '1',
  nonce: 'n'.repeat(32),
  changes: ['Creates a.txt (+1)'],
};

it('asks the server for all of a request only when told to', async () => {
  const urls: string[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      urls.push(url);
      return { ok: true, json: async () => view };
    }),
  );
  const proof = { sessionId: 'session-a', csrfToken: 'c'.repeat(32) };
  const transport = Object.assign(new FixtureTransport(), {
    approval: (id: string, signal?: AbortSignal, whole?: boolean) =>
      getApproval('', proof as never, id, signal, whole),
  });
  const controller = new ClientController(transport, () => 1);
  controller.setVisible(false);
  await controller.start();

  await controller.approval('approval-a');
  const shown = await controller.approval('approval-a', undefined, true);

  expect(urls.map((url) => url.includes('whole=true'))).toEqual([false, true]);
  expect(shown.changes).toEqual(view.changes);
  controller.dispose();
});
