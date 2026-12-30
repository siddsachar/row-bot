import {
  act,
  cleanup,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { getConversationDocuments } from '../../../../contracts/client-platform/v1/typescript/client';
import type { LiveUpdates } from '../../api/live-updates';
import { showChat } from '../../api/read-place';
import type { ConversationDocuments } from '../../api/types';
import { provideLive } from '../../live';
import {
  ChatDocumentChips,
  ChatDocumentPicker,
  useChatDocuments,
  useDocumentMentions,
} from './ChatDocuments';

const mock = vi.hoisted(() => ({
  controller: {
    conversationDocuments: vi.fn(),
    pointConversationAt: vi.fn(),
    savedDocuments: vi.fn(),
  },
  close: vi.fn(),
}));
vi.mock('../../runtime', () => ({
  useRuntime: () => ({ controller: mock.controller }),
}));
vi.mock('../../ui/overlays', () => ({
  useOverlay: () => ({ close: mock.close }),
}));

const guide = { id: 'guide', name: 'Field guide.pdf', state: 'ready' as const };
const manual = {
  id: 'manual',
  name: 'Boiler manual.txt',
  state: 'reading' as const,
};
const list = (
  items: ConversationDocuments['items'] = [],
  all = false,
): ConversationDocuments => ({
  schema_version: 1,
  conversation_id: 'chat',
  all,
  items,
  limit: 20,
});
const saved = (id: string, name: string, record_state = 'completed') => ({
  id,
  name,
  status: 'completed',
  record_state,
});
let held: ConversationDocuments;
beforeEach(() => {
  vi.clearAllMocks();
  held = list();
  mock.controller.conversationDocuments.mockImplementation(async () => held);
  mock.controller.pointConversationAt.mockImplementation(
    async (_chat: string, ids: string[], all: boolean) => {
      held = list(
        [guide, manual].filter((item) => ids.includes(item.id)),
        all,
      );
      return held;
    },
  );
  mock.controller.savedDocuments.mockResolvedValue({
    items: [
      saved('guide', 'Field guide.pdf'),
      saved('manual', 'Boiler manual.txt'),
      saved('gone', 'Old.pdf', 'removed'),
    ],
    next_cursor: null,
  });
});
afterEach(cleanup);

function Chips({ onError = vi.fn() }: { onError?: (words: string) => void }) {
  const now = useChatDocuments('chat');
  return now ? (
    <ChatDocumentChips conversation="chat" list={now} onError={onError} />
  ) : null;
}
const show = (node: React.ReactNode) =>
  render(<MemoryRouter>{node}</MemoryRouter>);

it('shows what the chat is about, opens its page, and lets one go', async () => {
  held = list([guide, manual]);
  show(<Chips />);
  expect(
    await screen.findByRole('link', { name: 'Field guide.pdf' }),
  ).toHaveAttribute('href', '/?tab=knowledge&view=documents&doc=guide');
  expect(
    screen.getByRole('link', { name: /Boiler manual.txt.*being read/ }),
  ).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', { name: 'Stop asking about Field guide.pdf' }),
  );
  await waitFor(() =>
    expect(screen.queryByText('Field guide.pdf')).not.toBeInTheDocument(),
  );
  expect(mock.controller.pointConversationAt).toHaveBeenCalledWith(
    'chat',
    ['manual'],
    false,
  );
});

it('asks once whether a chat is about documents while it hears of every change', async () => {
  const heard = new Set<() => void>();
  const live = {
    connected: true,
    subscribe: (_topic: string, onChange: () => void) => {
      heard.add(onChange);
      return () => heard.delete(onChange);
    },
  };
  provideLive(live as unknown as LiveUpdates);
  const asked = mock.controller.conversationDocuments;
  asked.mockImplementation(async (id: string) => ({
    ...held,
    conversation_id: id,
  }));
  const { rerender, unmount } = renderHook(({ id }) => useChatDocuments(id), {
    initialProps: { id: 'a' },
  });
  await act(async () => undefined);
  const open = async (id: string) => {
    rerender({ id });
    await act(async () => undefined);
  };
  await open('b');
  await open('a');
  await open('b');
  expect(asked.mock.calls.map(([id]) => id)).toEqual(['a', 'b']);

  // Pointed elsewhere on another device, or the connection came back: every chat is asked again.
  await act(async () => heard.forEach((changed) => changed()));
  await open('a');
  expect(asked).toHaveBeenCalledTimes(4);

  // An answer on its way while something changed is not trusted.
  let answer!: (list: ConversationDocuments) => void;
  asked.mockImplementationOnce(
    () => new Promise((resolve) => (answer = resolve)),
  );
  await open('c');
  await act(async () => heard.forEach((changed) => changed()));
  await act(async () => answer({ ...held, conversation_id: 'c' }));
  asked.mockClear();
  // Without live updates nothing kept is trusted.
  live.connected = false;
  await open('a');
  await open('c');
  expect(asked).toHaveBeenCalledTimes(2);
  unmount();
  provideLive(undefined as unknown as LiveUpdates);
});

it('keeps one read waiting for a chat behind Home, however often it changes, and none once it is left', async () => {
  const heard = new Set<() => void>();
  provideLive({
    connected: true,
    subscribe: (_topic: string, onChange: () => void) => {
      heard.add(onChange);
      return () => heard.delete(onChange);
    },
  } as unknown as LiveUpdates);
  // The real reads, in the line they wait in; the server never answers.
  const proof = {
    client_session_id: crypto.randomUUID(),
    csrf_token: 'synthetic'.repeat(8),
  };
  const sent: string[] = [];
  vi.stubGlobal('fetch', (url: string, init: RequestInit) => {
    sent.push(url);
    return new Promise((_, reject) =>
      init.signal!.addEventListener('abort', () =>
        reject(new DOMException('Cancelled', 'AbortError')),
      ),
    );
  });
  let waiting = 0;
  mock.controller.conversationDocuments.mockImplementation(
    (id: string, signal: AbortSignal) => {
      waiting += 1;
      return getConversationDocuments('', proof, id, signal).finally(
        () => (waiting -= 1),
      );
    },
  );
  const settle = () => act(() => new Promise((done) => setTimeout(done, 0)));
  try {
    showChat(null);
    const { rerender, unmount } = renderHook(({ id }) => useChatDocuments(id), {
      initialProps: { id: 'a' },
    });
    for (let change = 0; change < 20; change++) {
      heard.forEach((changed) => changed());
      await settle();
    }
    expect([waiting, sent.length]).toEqual([1, 0]);
    showChat('a');
    await settle();
    expect(sent).toHaveLength(1);

    // Chats passed through, and then the last one: nothing of them waits.
    showChat(null);
    for (const id of ['b', 'c', 'd']) {
      rerender({ id });
      await settle();
    }
    expect(waiting).toBe(1);
    unmount();
    await settle();
    expect(waiting).toBe(0);
    showChat('d');
    await settle();
    expect(sent).toHaveLength(1);
  } finally {
    showChat(undefined);
    provideLive(undefined as unknown as LiveUpdates);
    vi.unstubAllGlobals();
  }
});

it('asks again each time for a chat that is about documents: their state changes by itself', async () => {
  held = list([manual]);
  provideLive({
    connected: true,
    subscribe: () => () => undefined,
  } as unknown as LiveUpdates);
  const { rerender, unmount } = renderHook(({ id }) => useChatDocuments(id), {
    initialProps: { id: 'chat' as string | null },
  });
  await act(async () => undefined);
  rerender({ id: null });
  rerender({ id: 'chat' });
  await act(async () => undefined);
  expect(mock.controller.conversationDocuments).toHaveBeenCalledTimes(2);
  unmount();
  provideLive(undefined as unknown as LiveUpdates);
});

it('reads again only when a chat is pointed elsewhere, not whenever chats change', async () => {
  held = list([guide]);
  const heard = new Map<string, () => void>();
  provideLive({
    subscribe: (topic: string, onChange: () => void) => {
      heard.set(topic, onChange);
      return () => heard.delete(topic);
    },
  } as unknown as LiveUpdates);
  show(<Chips />);
  await screen.findByRole('link', { name: 'Field guide.pdf' });
  expect([...heard.keys()]).toEqual(['chat_documents']);
  expect(mock.controller.conversationDocuments).toHaveBeenCalledTimes(1);
  held = list([]);
  act(() => heard.get('chat_documents')!());
  await waitFor(() =>
    expect(screen.queryByText('Field guide.pdf')).not.toBeInTheDocument(),
  );
  provideLive(undefined as unknown as LiveUpdates);
});

it('keeps the chip and says why when letting one go is refused', async () => {
  held = list([guide]);
  mock.controller.pointConversationAt.mockRejectedValue({ code: 'offline' });
  const onError = vi.fn();
  show(<Chips onError={onError} />);
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Stop asking about Field guide.pdf',
    }),
  );
  await waitFor(() => expect(onError).toHaveBeenCalled());
  expect(screen.getByText('Field guide.pdf')).toBeVisible();
});

it('adds the picked document to the ones the chat has, and its chip shows', async () => {
  held = list([guide]);
  show(
    <>
      <Chips />
      <ChatDocumentPicker conversation="chat" />
    </>,
  );
  expect(await screen.findByText('In this chat')).toBeVisible();
  expect(screen.queryByText('Old.pdf')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Boiler manual.txt' }));
  fireEvent.click(screen.getByRole('button', { name: 'Add 1' }));
  expect(
    await screen.findByRole('button', {
      name: 'Stop asking about Boiler manual.txt',
    }),
  ).toBeVisible();
  expect(mock.controller.pointConversationAt).toHaveBeenCalledWith(
    'chat',
    ['guide', 'manual'],
    false,
  );
  expect(mock.close).toHaveBeenCalled();
});

const nineteen = Array.from({ length: 19 }, (_, index) => ({
  ...guide,
  id: `d${index}`,
  name: `Part ${index}.pdf`,
}));
const LIMIT_WORDS = 'A chat can be about up to 20 documents.';

it('says a chat holds up to 20 documents and takes no more ticks there', async () => {
  held = list(nineteen);
  show(
    <>
      <Chips />
      <ChatDocumentPicker conversation="chat" />
    </>,
  );
  await screen.findByRole('link', { name: 'Part 0.pdf' });
  const first = await screen.findByRole('checkbox', {
    name: 'Field guide.pdf',
  });
  const second = screen.getByRole('checkbox', { name: 'Boiler manual.txt' });
  expect(screen.queryByText(LIMIT_WORDS)).not.toBeInTheDocument();
  expect(second).toBeEnabled();

  fireEvent.click(first);
  expect(screen.getByRole('status')).toHaveTextContent(LIMIT_WORDS);
  expect(second).toBeDisabled();
  expect(first).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Add 1' })).toBeEnabled();

  fireEvent.click(first);
  expect(second).toBeEnabled();
  expect(screen.queryByText(LIMIT_WORDS)).not.toBeInTheDocument();
});

it('says the same after "@", and still lets one go', async () => {
  const full = list([...nineteen, guide]);
  const onError = vi.fn();
  const { result } = renderHook(() =>
    useDocumentMentions('chat', '', full, onError),
  );
  await waitFor(() => expect(result.current).toHaveLength(3));
  result.current[1].onChoose();
  expect(onError).toHaveBeenCalledWith(LIMIT_WORDS);
  expect(mock.controller.pointConversationAt).not.toHaveBeenCalled();
  result.current[0].onChoose();
  await waitFor(() =>
    expect(mock.controller.pointConversationAt).toHaveBeenCalledWith(
      'chat',
      nineteen.map((item) => item.id),
      false,
    ),
  );
});

it('points the chat at all documents in one press', async () => {
  show(
    <>
      <Chips />
      <ChatDocumentPicker conversation="chat" />
    </>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'All documents' }));
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Stop asking about all documents',
    }),
  );
  await waitFor(() =>
    expect(mock.controller.pointConversationAt.mock.calls).toEqual([
      ['chat', [], true],
      ['chat', [], false],
    ]),
  );
});

it('lists documents after "@", and only then', async () => {
  const held = list([guide]);
  const { result, rerender } = renderHook(
    ({ query }: { query: string | null }) =>
      useDocumentMentions('chat', query, held, vi.fn()),
    { initialProps: { query: null as string | null } },
  );
  expect(result.current).toEqual([]);
  expect(mock.controller.savedDocuments).not.toHaveBeenCalled();
  rerender({ query: '' });
  await waitFor(() =>
    expect(result.current.map((item) => [item.label, item.current])).toEqual([
      ['Field guide.pdf', true],
      ['Boiler manual.txt', false],
      ['All documents', false],
    ]),
  );
  result.current[1].onChoose();
  await waitFor(() =>
    expect(mock.controller.pointConversationAt).toHaveBeenCalledWith(
      'chat',
      ['guide', 'manual'],
      false,
    ),
  );
  // Choosing one the chat has lets it go.
  result.current[0].onChoose();
  await waitFor(() =>
    expect(mock.controller.pointConversationAt).toHaveBeenLastCalledWith(
      'chat',
      [],
      false,
    ),
  );
});
