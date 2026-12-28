import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import type { ClientController } from '../../api/controller';
import type { TraceAppRef } from '../../api/types';
import type { ClientPlatform } from '../../platform';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import AppViewFrame from './AppViewFrame';

it('a second request of the view right after the first begins with Review again', async () => {
  const asks = (approval_id: string) => ({
    activity: [
      {
        cursor: approval_id,
        event: {
          type: 'approval.required',
          conversation_id: 'chat',
          payload: { approval_id, requesting_trace_id: 'render' },
        },
      },
    ],
  });
  let snapshot: unknown = asks('First');
  const listeners = new Set<() => void>();
  const controller = {
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getSnapshot: () => snapshot,
    integrationIcons: vi.fn(async () => ({ schema_version: 1, items: [] })),
    renderAppView: vi.fn(async () => ({
      render_id: 'render',
      tool: 'board',
      url: 'about:blank',
      domains: [],
    })),
    approval: vi.fn(async (id: string) => ({
      id,
      status: 'pending',
      revision: '0',
      policy_revision: '1',
      nonce: 'n'.repeat(32),
      sandbox_keep: {
        kind: 'skill',
        item: id,
        name: 'Shop',
        new: false,
        changes: [{ label: 'Step 1', before: '', after: 'word '.repeat(60) }],
      },
    })),
  } as unknown as ClientController;
  render(
    <RuntimeContext.Provider
      value={{ controller, platform: {} as ClientPlatform }}
    >
      <OverlayProvider>
        <AppViewFrame
          conversation="chat"
          callId="call"
          app={{ item_id: 'board', name: 'Board', icon: '' } as TraceAppRef}
        />
      </OverlayProvider>
    </RuntimeContext.Provider>,
  );
  const first = await screen.findByRole('complementary', { name: /First/ });
  await userEvent.click(within(first).getByRole('button', { name: 'Review' }));
  expect(within(first).getByRole('button', { name: 'Use it' })).toBeVisible();

  act(() => {
    snapshot = asks('Second');
    listeners.forEach((listener) => listener());
  });
  expect(screen.queryByRole('button', { name: 'Use it' })).toBeNull();
  const second = await screen.findByRole('complementary', { name: /Second/ });
  expect(within(second).getByRole('button', { name: 'Review' })).toBeVisible();
  expect(within(second).queryByRole('button', { name: 'Use it' })).toBeNull();
});
