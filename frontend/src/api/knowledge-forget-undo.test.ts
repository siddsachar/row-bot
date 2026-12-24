import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { webcrypto } from 'node:crypto';
import * as wire from '../../../contracts/client-platform/v1/typescript/client';
import { FixtureTransport } from './fixtures';
import { HttpTransport } from './http';

beforeEach(() => vi.stubGlobal('crypto', webcrypto));
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const COMMAND = '00000000-0000-4000-8000-00000000f002';

it('brings back what a forget removed by posting to that command’s undo, signed', async () => {
  vi.spyOn(wire, 'handshake').mockResolvedValue(
    await new FixtureTransport().connect(),
  );
  const http = new HttpTransport();
  await http.connect();
  const fetcher = vi.fn(async (_url: string, _init: RequestInit) => ({
    ok: true,
    status: 200,
    headers: new Headers({ 'content-type': 'application/json' }),
    json: async () => ({
      command_id: COMMAND,
      status: 'restored',
      restored_count: 3,
    }),
  }));
  vi.stubGlobal('fetch', fetcher);
  await expect(http.undoKnowledgeForget(COMMAND)).resolves.toEqual({
    command_id: COMMAND,
    status: 'restored',
    restored_count: 3,
  });
  const [url, init] = fetcher.mock.calls[0];
  expect(new URL(url, 'http://h').pathname).toBe(
    `/api/v1/knowledge/maintenance/commands/${COMMAND}/undo`,
  );
  expect(init.method).toBe('POST');
  expect(JSON.stringify(init.headers)).toMatch(/csrf/i);
});
