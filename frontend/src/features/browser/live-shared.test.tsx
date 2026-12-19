import { act, renderHook } from '@testing-library/react';
import type { ReactNode } from 'react';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { BrowserLiveSize } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { useBrowserLive } from './live';

type Stream = {
  conversation: string;
  view: string;
  size: BrowserLiveSize;
  send(item: unknown): Promise<void>;
};

/** A window whose picture streams the test feeds, with those open now. */
function browserStreams() {
  const open: Stream[] = [];
  let most = 0;
  const controller = {
    async *browserLive(
      conversation: string,
      view: string,
      size: BrowserLiveSize,
      signal: AbortSignal,
    ) {
      const items: unknown[] = [];
      let wake = () => {};
      const stream: Stream = {
        conversation,
        view,
        size,
        send: (item) =>
          act(async () => {
            items.push(item);
            wake();
            await new Promise((resolve) => setTimeout(resolve, 0));
          }),
      };
      open.push(stream);
      most = Math.max(most, open.length);
      // A cancelled request gives its connection back at once.
      signal.addEventListener('abort', () => {
        open.splice(open.indexOf(stream), 1);
        wake();
      });
      while (!signal.aborted) {
        if (items.length) yield items.shift();
        else await new Promise<void>((resolve) => (wake = resolve));
      }
    },
  } as unknown as ClientController;
  const wrapper = ({ children }: { children: ReactNode }) => (
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      {children}
    </RuntimeContext.Provider>
  );
  const settled = () =>
    act(() => new Promise((resolve) => setTimeout(resolve, 0)));
  return {
    open,
    settled,
    most: () => most,
    async watch(
      view: 'pane' | 'thumb',
      size: BrowserLiveSize,
      conversationId = 'conversation-a',
    ) {
      const hook = renderHook(
        (asked: BrowserLiveSize) =>
          useBrowserLive({ conversationId, view, ...asked, enabled: true }),
        { wrapper, initialProps: size },
      );
      await settled();
      return hook;
    },
  };
}

const THUMB = { width: 480 };
const PANE = { width: 420, height: 700, scale: 2 };
const state = (site: string, conversation = 'conversation-a') => ({
  state: { conversation_id: conversation, status: 'running', site },
});
const frame = (seq: number) => ({
  frame: { seq, image_base64: `P${seq}`, css_width: 420, css_height: 700 },
});

it('shows the step’s and the card’s picture from one stream, closed by the last of them', async () => {
  const { open, watch, settled, most } = browserStreams();
  const step = await watch('thumb', THUMB);
  await open[0].send(state('homeserve.co.uk'));
  await open[0].send(frame(1));
  const card = await watch('thumb', THUMB);
  expect(open).toMatchObject([{ view: 'thumb', size: THUMB }]);
  // The server says only what changes: the card has what came before it.
  expect(card.result.current.state?.site).toBe('homeserve.co.uk');
  expect(card.result.current.frame?.seq).toBe(1);
  await open[0].send(frame(2));
  expect(step.result.current.frame?.seq).toBe(2);
  expect(card.result.current.frame?.seq).toBe(2);
  step.unmount();
  await settled();
  expect(open).toHaveLength(1);
  await open[0].send(frame(3));
  expect(card.result.current.frame?.seq).toBe(3);
  card.unmount();
  await settled();
  expect(open).toHaveLength(0);
  expect(most()).toBe(1);
});

it('gives everyone the pane’s picture while it shows, and the small one after', async () => {
  const { open, watch, settled, most } = browserStreams();
  const step = await watch('thumb', THUMB);
  await open[0].send(state('homeserve.co.uk'));
  await open[0].send(frame(1));
  const pane = await watch('pane', PANE);
  expect(open).toMatchObject([{ view: 'pane', size: PANE }]);
  // Nothing goes blank while the stream changes.
  expect(step.result.current.frame?.seq).toBe(1);
  await open[0].send(frame(2));
  expect(step.result.current.frame?.seq).toBe(2);
  expect(pane.result.current.frame?.seq).toBe(2);
  // Resized: one stream, at its new size.
  pane.rerender({ width: 800, height: 700, scale: 2 });
  await settled();
  expect(open).toMatchObject([{ view: 'pane', size: { width: 800 } }]);
  pane.unmount();
  await settled();
  expect(open).toMatchObject([{ view: 'thumb', size: THUMB }]);
  expect(step.result.current.state?.site).toBe('homeserve.co.uk');
  step.unmount();
  expect(most()).toBe(1);
});

it('lets the stream go while the window is hidden, and shows what it had', async () => {
  const { open, watch, settled } = browserStreams();
  const step = await watch('thumb', THUMB);
  const card = await watch('thumb', THUMB);
  await open[0].send(state('homeserve.co.uk'));
  const visibility = vi.spyOn(document, 'visibilityState', 'get');
  const turn = async (to: DocumentVisibilityState) => {
    visibility.mockReturnValue(to);
    act(() => void document.dispatchEvent(new Event('visibilitychange')));
    await settled();
  };
  await turn('hidden');
  expect(open).toHaveLength(0);
  expect(card.result.current.state?.site).toBe('homeserve.co.uk');
  await turn('visible');
  expect(open).toHaveLength(1);
  await open[0].send(state('github.com'));
  expect(step.result.current.state?.site).toBe('github.com');
  expect(card.result.current.state?.site).toBe('github.com');
  visibility.mockRestore();
});

it('keeps each chat’s picture its own', async () => {
  const { open, watch } = browserStreams();
  const first = await watch('thumb', THUMB);
  const second = await watch('thumb', THUMB, 'conversation-b');
  expect(open).toHaveLength(2);
  await open[1].send(state('github.com', 'conversation-b'));
  expect(second.result.current.state?.site).toBe('github.com');
  expect(first.result.current.state).toBeNull();
});
