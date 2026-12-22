import { act, cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { OpenConversationRequests, publishBuddyTarget } from './BuddyFollow';

const navigate = vi.hoisted(() => vi.fn());
vi.mock('react-router-dom', () => ({ useNavigate: () => navigate }));

function controller() {
  let selected: string | null = null;
  const listeners = new Set<() => void>();
  return {
    getSnapshot: () => ({ selectedConversationId: selected }) as never,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    select(id: string | null) {
      selected = id;
      listeners.forEach((listener) => listener());
    },
  };
}
const flush = async () => {
  for (let i = 0; i < 10; i++) await Promise.resolve();
};
afterEach(cleanup);

it('publishes each newly selected conversation once and keeps the last one', async () => {
  const value = controller();
  const publish = vi.fn().mockResolvedValue({
    status: 'ok',
    value: { conversationId: 'c1', revision: 1 },
  });
  const unbind = publishBuddyTarget(value, { publishBuddyTarget: publish });
  value.select('c1');
  value.select('c1');
  // Leaving for Home or Settings keeps Buddy on the last conversation.
  value.select(null);
  value.select('c2');
  await flush();
  expect(publish.mock.calls).toEqual([['c1'], ['c2']]);
  unbind();
  value.select('c3');
  expect(publish).toHaveBeenCalledTimes(2);
});

it('stops in a browser and retries after a transient failure', async () => {
  const value = controller();
  const browser = vi.fn().mockResolvedValue({
    status: 'unavailable',
    reason: 'buddy_target_requires_native',
  });
  publishBuddyTarget(value, { publishBuddyTarget: browser });
  value.select('c1');
  await flush();
  value.select('c2');
  await flush();
  expect(browser).toHaveBeenCalledTimes(1);

  const other = controller();
  const flaky = vi
    .fn()
    .mockResolvedValueOnce({
      status: 'unavailable',
      reason: 'native_operation_failed',
    })
    .mockResolvedValue({
      status: 'ok',
      value: { conversationId: 'c1', revision: 2 },
    });
  publishBuddyTarget(other, { publishBuddyTarget: flaky });
  other.select('c1');
  await flush();
  other.select(null);
  other.select('c1');
  await flush();
  expect(flaky.mock.calls).toEqual([['c1'], ['c1']]);
});

it('opens a conversation the desktop Buddy asks for, ignoring malformed ids', () => {
  render(<OpenConversationRequests />);
  act(() => {
    window.dispatchEvent(
      new CustomEvent('row-bot-open-conversation', { detail: 'c1' }),
    );
    window.dispatchEvent(
      new CustomEvent('row-bot-open-conversation', { detail: '../settings' }),
    );
    window.dispatchEvent(
      new CustomEvent('row-bot-open-conversation', { detail: { id: 'c2' } }),
    );
  });
  expect(navigate.mock.calls).toEqual([['/conversations/c1']]);
});

it('opens the Proactive place the desktop pet asks for, and nothing else', () => {
  navigate.mockClear();
  render(<OpenConversationRequests />);
  act(() => {
    for (const detail of [
      'for-you',
      'drafts',
      'draft:0123456789abcdef',
      'why:0123456789abcdef',
      'settings',
      'why:../x',
      { target: 'for-you' },
    ])
      window.dispatchEvent(new CustomEvent('row-bot-open-target', { detail }));
  });
  expect(navigate.mock.calls).toEqual([
    ['/?tab=overview#for-you'],
    ['/?tab=overview&draft=all'],
    ['/?tab=overview&draft=0123456789abcdef'],
    ['/?tab=overview&why=0123456789abcdef'],
  ]);
});

it('opens Apps for an install link a second start brought, and nothing else (EC-M1)', () => {
  navigate.mockClear();
  render(<OpenConversationRequests />);
  const page = 'settings/apps?add=https%3A%2F%2Fmcp.example.com%2Fmcp&kind=mcp';
  act(() => {
    for (const detail of [
      page,
      'settings/apps?add_refused=1',
      'settings/system',
      'settings/apps?add=http%3A%2F%2Fmcp.example.com',
      'settings/apps?add=https%3A%2F%2Fmcp.example.com&run=calc',
      'settings/apps?add=https%3A%2F%2Fmcp.example.com&kind=command',
      '../conversations/x',
      { page },
    ])
      window.dispatchEvent(
        new CustomEvent('row-bot-open-install-link', { detail }),
      );
  });
  expect(navigate.mock.calls).toEqual([
    [`/${page}`],
    ['/settings/apps?add_refused=1'],
  ]);
});
