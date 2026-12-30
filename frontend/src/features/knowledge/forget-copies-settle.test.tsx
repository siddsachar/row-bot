import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import type { ClientController } from '../../api/controller';
import { CHAT_SETTLED_MS, showChat } from '../../api/read-place';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import { useForgetChatMenu } from './forget-by-source';

beforeEach(() => {
  vi.useFakeTimers();
});
afterEach(() => {
  cleanup();
  showChat(undefined);
  vi.useRealTimers();
});

const kept = { command_id: 'c', forgotten_count: 7, link_count: 0 };
function open() {
  const asked = vi.fn(
    async (source: { id: string }): Promise<{ copies: object[] }> => {
      void source;
      return { copies: [kept] };
    },
  );
  const controller = {
    subscribe: () => () => {},
    getSnapshot: () => ({}),
    firstScreenSettled: true,
    knowledgeForgetCopies: asked,
  } as unknown as ClientController;
  const wrapper = ({ children }: { children: ReactNode }) => (
    <RuntimeContext.Provider
      value={
        { controller } as unknown as React.ContextType<typeof RuntimeContext>
      }
    >
      <OverlayProvider>{children}</OverlayProvider>
    </RuntimeContext.Provider>
  );
  const { rerender } = renderHook(({ id }) => useForgetChatMenu(id), {
    initialProps: { id: 'a' },
    wrapper,
  });
  const show = (id: string) =>
    act(async () => {
      showChat(id);
      rerender({ id });
    });
  const pass = (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  const chats = () => asked.mock.calls.map(([source]) => source.id);
  return { show, pass, chats };
}

it('asks what a chat\u2019s menu can bring back once the chat stays, never for one passed through', async () => {
  const { show, pass, chats } = open();
  for (const id of ['a', 'b', 'c']) {
    await show(id);
    await pass(CHAT_SETTLED_MS - 1);
  }
  expect(chats()).toEqual([]);
  await pass(1);
  expect(chats()).toEqual(['c']);
});

it('asks nothing while the chat is behind another page, and again when it is back', async () => {
  const { show, pass, chats } = open();
  await show('a');
  await act(async () => showChat(null));
  await pass(CHAT_SETTLED_MS * 3);
  expect(chats()).toEqual([]);
  await show('a');
  await pass(CHAT_SETTLED_MS);
  await act(async () => showChat(null));
  await show('a');
  await pass(CHAT_SETTLED_MS);
  // Forgotten or deleted on another device meanwhile: never answered from before.
  expect(chats()).toEqual(['a', 'a']);
});
