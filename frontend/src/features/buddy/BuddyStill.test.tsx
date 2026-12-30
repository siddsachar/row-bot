import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { showChat } from '../../api/read-place';
import { useBuddyStill } from './BuddyStill';

const mock = vi.hoisted(() => {
  const listeners = new Set<() => void>();
  let state: {
    snapshot: unknown;
    selectedPack: unknown;
    busy: boolean;
    revoked: boolean;
  } = { snapshot: null, selectedPack: null, busy: false, revoked: false };
  return {
    settled: true,
    buddyMedia: vi.fn(),
    session: {
      subscribe: (notify: () => void) => {
        listeners.add(notify);
        return () => listeners.delete(notify);
      },
      getSnapshot: () => state,
      load: vi.fn(async () => undefined),
    },
    set(patch: Partial<typeof state>) {
      state = { ...state, ...patch };
      listeners.forEach((notify) => notify());
    },
  };
});
vi.mock('../../runtime', () => {
  const runtime = {
    controller: { buddyMedia: mock.buddyMedia },
    buddyOwner: { get: () => ({ get: () => mock.session }) },
  };
  return { useRuntime: () => runtime };
});
vi.mock('../../shell-settled', () => ({
  useBackgroundReady: () => mock.settled,
}));

const pack = (id: string) => ({
  id,
  revision: `${id}-r1`,
  available: true,
  assets: [{ id: 'preview', content_type: 'image/png' }],
});

function Still({ chat = 'conversation-a' }: { chat?: string }) {
  return <p>{useBuddyStill(chat) || 'glyph'}</p>;
}

beforeEach(() => {
  let next = 0;
  vi.stubGlobal('URL', {
    createObjectURL: vi.fn(() => `blob:still-${++next}`),
    revokeObjectURL: vi.fn(),
  });
  mock.settled = true;
  mock.session.load.mockClear();
  mock.buddyMedia.mockImplementation(
    async (_conversation: string, packId: string) =>
      new Blob([packId], { type: 'image/png' }),
  );
});
afterEach(() => {
  showChat(undefined);
  vi.unstubAllGlobals();
});

it('shows the selected pack’s still and follows a change of pack (B271)', async () => {
  // The sidebar's Buddy has read the session; its pack is not known yet.
  mock.set({ snapshot: {}, selectedPack: null });
  render(<Still />);
  expect(screen.getByText('glyph')).toBeVisible();
  expect(mock.buddyMedia).not.toHaveBeenCalled();
  await act(async () => mock.set({ selectedPack: pack('tide') }));
  expect(await screen.findByText('blob:still-1')).toBeVisible();
  expect(mock.buddyMedia).toHaveBeenLastCalledWith(
    'conversation-a',
    'tide',
    'preview',
    'tide-r1',
    expect.any(AbortSignal),
  );
  await act(async () => mock.set({ selectedPack: pack('moss') }));
  expect(await screen.findByText('blob:still-2')).toBeVisible();
  await vi.waitFor(
    () => expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:still-1'),
    { timeout: 3000 },
  );
  // Nothing was read again: the sidebar's Buddy owns the session.
  await act(async () => new Promise((done) => setTimeout(done, 0)));
  expect(mock.session.load).not.toHaveBeenCalled();
});

it('reads Buddy itself once the conversation settles when no Buddy has (phones)', async () => {
  mock.set({ snapshot: null, selectedPack: null, busy: false });
  mock.settled = false;
  const view = render(<Still />);
  await act(async () => new Promise((done) => setTimeout(done, 0)));
  // Not before the open conversation is confirmed (B29).
  expect(mock.session.load).not.toHaveBeenCalled();
  mock.settled = true;
  view.rerender(<Still />);
  await act(async () => new Promise((done) => setTimeout(done, 0)));
  expect(mock.session.load).toHaveBeenCalledOnce();
});

it('leaves a read already under way to the Buddy that started it', async () => {
  mock.set({ snapshot: null, selectedPack: null, busy: true });
  render(<Still />);
  await act(async () => new Promise((done) => setTimeout(done, 0)));
  expect(mock.session.load).not.toHaveBeenCalled();
});

it('asks for no still behind another page, and asks once when its chat shows', async () => {
  mock.buddyMedia.mockClear();
  showChat(null);
  mock.set({ snapshot: {}, selectedPack: pack('fern'), busy: false });
  render(<Still />);
  await act(async () => new Promise((done) => setTimeout(done, 0)));
  expect(mock.buddyMedia).not.toHaveBeenCalled();
  act(() => showChat('conversation-a'));
  expect(await screen.findByText('blob:still-1')).toBeVisible();
  act(() => showChat(null));
  act(() => showChat('conversation-a'));
  expect(mock.buddyMedia).toHaveBeenCalledOnce();
});

it('gives the turn markers no blob: still while the page unloads', async () => {
  mock.set({ snapshot: {}, selectedPack: pack('tide') });
  render(<Still />);
  expect(await screen.findByText('blob:still-1')).toBeVisible();
  // A render as the page unloads: a blob: image started now loads as a ping,
  // which the page's connect-src refuses.
  act(() => {
    window.dispatchEvent(new Event('pagehide'));
    mock.set({ busy: true });
  });
  expect(screen.getByText('glyph')).toBeVisible();
  act(() => {
    window.dispatchEvent(new Event('pageshow'));
  });
  expect(screen.getByText('blob:still-1')).toBeVisible();
});

it('never shows a still it let go: back in a chat, after one whose Buddy did not come', async () => {
  vi.useFakeTimers();
  try {
    mock.set({ snapshot: {}, selectedPack: pack('tide'), busy: false });
    showChat('conversation-a');
    const view = render(<Still />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText('blob:still-1')).toBeVisible();

    // Another chat, left for Chats before its Buddy was known.
    mock.set({ selectedPack: null });
    showChat('conversation-b');
    view.rerender(<Still chat="conversation-b" />);
    act(() => showChat(null));
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:still-1');

    // Its address is gone: the glyph, until the still has a new one.
    mock.buddyMedia.mockReturnValue(new Promise(() => {}));
    mock.set({ selectedPack: pack('tide') });
    view.rerender(<Still />);
    expect(screen.getByText('glyph')).toBeVisible();
    act(() => showChat('conversation-a'));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByText('blob:still-2')).toBeVisible();
  } finally {
    vi.useRealTimers();
  }
});
