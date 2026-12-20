import { act, render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import type { ClientController } from './api';
import type { ClientState } from './api/types';
import { RuntimeContext, useClientState } from './runtime';
import type { ClientPlatform } from './platform';

/** A controller holding this state, with a way to change fields of it. */
function store(state: Partial<ClientState>) {
  let current = state as ClientState;
  const listeners = new Set<() => void>();
  const controller = {
    getSnapshot: () => current,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  } as unknown as ClientController;
  const change = (patch: Partial<ClientState>) =>
    act(() => {
      current = { ...current, ...patch };
      listeners.forEach((listener) => listener());
    });
  return { controller, change };
}

it('draws a component again only when a field it names changes', () => {
  const { controller, change } = store({
    status: 'loading',
    conversations: [],
    draftStatus: 'saved',
  });
  let draws = 0;
  function Beside() {
    const { status, conversations } = useClientState('status', 'conversations');
    draws += 1;
    return (
      <p>
        {status} {conversations.length}
      </p>
    );
  }
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <Beside />
    </RuntimeContext.Provider>,
  );
  expect(draws).toBe(1);
  // Typing, and pieces of a streamed reply.
  for (let key = 0; key < 20; key += 1)
    change({ draftStatus: key % 2 ? 'saving' : 'saved', projection: null });
  expect(draws).toBe(1);
  change({ status: 'ready' });
  expect(draws).toBe(2);
  expect(screen.getByText('ready 0')).toBeInTheDocument();
});
