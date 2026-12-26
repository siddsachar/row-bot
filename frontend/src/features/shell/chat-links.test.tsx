import type { ContextType } from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import type { LinkedChatName } from '../../api/types';
import { RuntimeContext } from '../../runtime';
import { OverlayProvider } from '../../ui/overlays';
import SafeMarkdown from './chat-parity-markdown';
import { chatLinksAsWords } from './chat-links';

type Row = { id: string; title: string; incognito?: boolean };

/** The app with a chat open, and what Row-Bot says of the chats linked in it. */
function app(chats: Record<string, Omit<LinkedChatName, 'id'>>) {
  const listeners = new Set<() => void>();
  let state = {
    selectedConversationId: 'open-chat',
    conversations: [] as Row[],
  };
  const linkedChats = vi.fn(async (_viewer: string, ids: string[]) => ({
    items: ids.map((id) => ({
      id,
      ...(chats[id] ?? { state: 'unknown' as const, name: '' }),
    })),
  }));
  const controller = {
    linkedChats,
    getSnapshot: () => state,
    subscribe: (listener: () => void) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
  return {
    chats,
    controller,
    linkedChats,
    async list(conversations: Row[]) {
      await act(async () => {
        state = { ...state, conversations };
        listeners.forEach((listener) => listener());
      });
    },
    async show(text: string) {
      await act(async () => {
        render(
          <RuntimeContext.Provider
            value={
              { controller } as unknown as NonNullable<
                ContextType<typeof RuntimeContext>
              >
            }
          >
            <OverlayProvider>
              <MemoryRouter>
                <SafeMarkdown text={text} />
                <Where />
              </MemoryRouter>
            </OverlayProvider>
          </RuntimeContext.Provider>,
        );
      });
    },
  };
}

function Where() {
  const { pathname, search } = useLocation();
  return <output aria-label="location">{pathname + search}</output>;
}

const present = (name: string) => ({ state: 'present' as const, name });

it('shows a linked chat by its name now, whatever the link says, and opens it in place', async () => {
  const { show } = app({ a1b2: present('Kitchen, final plan') });
  await show('It was [Approve the payment](/conversations/a1b2).');

  const link = screen.getByRole('link', { name: 'Kitchen, final plan' });
  expect(link).toHaveAttribute('href', '/conversations/a1b2');
  expect(link).not.toHaveAttribute('target');
  expect(screen.queryByText(/Approve the payment/)).toBeNull();
  fireEvent.click(link);
  expect(screen.getByLabelText('location')).toHaveTextContent(
    '/conversations/a1b2',
  );
});

it('asks once for all the chats a message links to', async () => {
  const { show, linkedChats } = app({ a: present('A'), b: present('B') });
  await show(
    '- [x](/conversations/a)\n- [y](/app-v2/conversations/b)\n- [z](/conversations/a)',
  );

  expect(screen.getAllByRole('link')).toHaveLength(3);
  expect(linkedChats).toHaveBeenCalledTimes(1);
  expect(linkedChats).toHaveBeenCalledWith('open-chat', ['a', 'b']);
});

it('says a deleted chat is deleted, and shows one it may not name as plain words', async () => {
  const { show } = app({ gone: { state: 'deleted', name: '' } });
  await show(
    '[Boat trip](/conversations/gone) and [something](/conversations/hidden)',
  );

  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.getByText(/Boat trip \(deleted\) and something/)).toBeVisible();
});

it.each([
  '/conversations/a1b2?approve=1',
  '/conversations/a1b2#go',
  '/conversations/a1b2/browser/actions',
  '/conversations/../settings/payments',
  '/conversations/%2e%2e',
  '/conversations/',
  '/app-v2/conversations/a1b2/',
  '/app-v2/../conversations/a1b2?send=hi',
])('never makes a link of %s, nor asks about it', async (address) => {
  const { show, linkedChats } = app({ a1b2: present('Kitchen') });
  await show(`Open [this](${address}) now`);

  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.getByText(/Open this now/)).toBeVisible();
  expect(linkedChats).not.toHaveBeenCalled();
});

it('is only words for the chat that is open, and outside the app', async () => {
  const { show, linkedChats } = app({});
  await show('You are in [Kitchen](/conversations/open-chat)');
  expect(screen.queryByRole('link')).toBeNull();
  expect(linkedChats).not.toHaveBeenCalled();

  render(<SafeMarkdown text="Elsewhere: [Boat](/conversations/b)" />);
  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.getByText('Elsewhere: Boat')).toBeVisible();
});

it('follows a rename and a delete while it is on screen', async () => {
  const { show, list, chats } = app({ a: present('Kitchen') });
  await list([{ id: 'a', title: 'Kitchen' }]);
  await show('[Kitchen](/conversations/a)');

  chats.a = present('New kitchen');
  await list([{ id: 'a', title: 'New kitchen' }]);
  expect(screen.getByRole('link', { name: 'New kitchen' })).toBeVisible();

  chats.a = { state: 'deleted', name: '' };
  await list([]);
  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.getByText('Kitchen (deleted)')).toBeVisible();
});

it('stays words when the names can’t be read', async () => {
  const { show, linkedChats } = app({});
  linkedChats.mockRejectedValueOnce(new Error('offline'));
  await show('[Kitchen](/conversations/a)');

  expect(screen.queryByRole('link')).toBeNull();
  expect(screen.getByText('Kitchen')).toBeVisible();
});

it('copies as names, the current one where it is known', async () => {
  const { show, controller } = app({ a: present('New kitchen') });
  await show('[Kitchen](/conversations/a)');

  expect(
    chatLinksAsWords(
      'See [Kitchen](/conversations/a), [Boat](/app-v2/conversations/b) and [docs](/docs/chat/).',
      controller as never,
      'open-chat',
    ),
  ).toBe('See New kitchen, Boat and [docs](/docs/chat/).');
});

it('copies a cited document as its name and page', () => {
  const { controller } = app({});
  const page = 'tab=knowledge&view=documents&doc=0f8c-4b1e&page=3';

  expect(
    chatLinksAsWords(
      `See [Lease.pdf, p. 3](/?${page}), [p. 4](?${page}) and [a site](https://example.test/?tab=a).`,
      controller as never,
      'open-chat',
    ),
  ).toBe(
    'See Lease.pdf, p. 3, p. 4 and [a site](https://example.test/?tab=a).',
  );
});
