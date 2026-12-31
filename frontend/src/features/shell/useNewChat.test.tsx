import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { homeDraft, setHomeDraft, useHomeDraft } from './new-chat';
import { pressEarly, useTypedAhead } from './typed-ahead';
import useNewChat from './useNewChat';

const mock = vi.hoisted(() => ({
  state: {
    status: 'ready',
    handshake: { instance_id: 'instance-1', may_act: true },
    conversations: [],
    selectedConversationId: null as string | null,
    projection: null,
  },
  intent: vi.fn(),
  receipt: vi.fn(),
  readConversation: vi.fn(),
  navigate: vi.fn(),
  notify: vi.fn(),
  drafts: new Map<string, { text: string; attachments: unknown[] }>(),
}));
vi.mock('react-router-dom', () => ({ useNavigate: () => mock.navigate }));
vi.mock('../../ui/overlays', () => ({
  useOverlay: () => ({ notify: mock.notify }),
}));
vi.mock('../../runtime', () => {
  const none = { text: '', attachments: [] };
  const runtime = {
    controller: {
      getSnapshot: () => mock.state,
      intent: mock.intent,
      receipt: mock.receipt,
      readConversation: mock.readConversation,
      selectConversation: vi.fn(),
      getDraft: (id: string) => mock.drafts.get(id) ?? none,
      setDraft: (id: string, draft: { text: string; attachments: [] }) =>
        void mock.drafts.set(id, draft),
      draftEdits: () => 0,
    },
  };
  return {
    useClientSelector: <T,>(select: (state: typeof mock.state) => T) =>
      select(mock.state),
    useRuntime: () => runtime,
  };
});

/** Row-Bot's side: each command makes one chat, and the ones someone wrote in. */
const chats = new Map<string, { id: string; project: string }>();
const written = new Set<string>();
const never = new Promise<never>(() => undefined);
const creates = () =>
  mock.intent.mock.calls.filter((call) => call[1] === 'conversation.create');
function makes(...args: unknown[]) {
  const [, , payload, , commandId] = args as [
    null,
    string,
    { project_id?: string },
    string,
    string,
  ];
  const chat = {
    id: `made-${chats.size + 1}`,
    project: payload.project_id ?? '',
  };
  chats.set(commandId, chat);
  return {
    command_id: commandId,
    status: 'completed',
    conversation_id: chat.id,
  };
}

const openPage = () => renderHook(() => useNewChat());
type Page = ReturnType<typeof openPage>;
const press = (page: Page, text: string, project = '') =>
  act(async () => {
    void page.result.current.newChat(text, undefined, {
      home: true,
      project,
    });
    await vi.advanceTimersByTimeAsync(0);
  });
/** The person closes the page: its tab's own notes go with it. */
function closePage(page: Page) {
  window.dispatchEvent(new Event('pagehide'));
  page.unmount();
  sessionStorage.clear();
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  mock.drafts.clear();
  chats.clear();
  written.clear();
  mock.state.selectedConversationId = null;
  mock.intent.mockImplementation(async (...args) => makes(...args));
  mock.receipt.mockImplementation(async (commandId: string) => {
    const chat = chats.get(commandId);
    if (!chat) throw { code: 'not_found' };
    return {
      command_id: commandId,
      status: 'completed',
      conversation_id: chat.id,
    };
  });
  mock.readConversation.mockImplementation(async (id: string) => ({
    conversation: {
      id,
      title: written.has(id) ? 'Trip plans' : 'New conversation',
      project_id:
        [...chats.values()].find((chat) => chat.id === id)?.project || null,
    },
    history: { rows: written.has(id) ? [{}] : [] },
    draft: { text: '', attachments: [] },
  }));
  setHomeDraft('');
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

/** A message from Home whose page closes before the answer about its chat comes. */
async function closedTooSoon(project = '') {
  setHomeDraft('Plan my week');
  mock.intent.mockImplementationOnce((...args) => {
    makes(...args);
    return never;
  });
  const page = openPage();
  await press(page, 'Plan my week', project);
  closePage(page);
  // The message is still on Home, and its chat is made and empty.
  expect(homeDraft()).toBe('Plan my week');
  expect(chats.size).toBe(1);
}

it('sends a message from Home to the chat its closed page left empty, not to another', async () => {
  await closedTooSoon();
  const page = openPage();
  await press(page, 'Plan my week');
  expect(creates()).toHaveLength(1);
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');
  expect(mock.drafts.get('made-1')?.text).toBe('Plan my week');
  // It has its message now: the page closed after that leaves nothing to take.
  written.add('made-1');
  closePage(page);
  mock.receipt.mockClear();
  await press(openPage(), 'Another thing');
  expect(mock.receipt).not.toHaveBeenCalled();
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-2');
});

it('takes the empty chat too when the page closed after it was made, before the message was in it', async () => {
  setHomeDraft('Plan my week');
  mock.readConversation.mockReturnValueOnce(never);
  mock.intent.mockImplementationOnce(async (...args) => {
    // They went to another chat meanwhile: the message goes from there.
    mock.state.selectedConversationId = 'other';
    return makes(...args);
  });
  const page = openPage();
  await press(page, 'Plan my week');
  closePage(page);
  mock.state.selectedConversationId = null;
  await press(openPage(), 'Plan my week');
  expect(creates()).toHaveLength(1);
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');
});

it('leaves a chat alone that a page still open is making, unless that page is long gone', async () => {
  mock.intent.mockImplementationOnce((...args) => {
    makes(...args);
    return never;
  });
  await press(openPage(), 'Plan my week');
  sessionStorage.clear(); // Another window has its own.
  await press(openPage(), 'Another thing');
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-2');
  // A phone can end a page without a word.
  await act(() => vi.advanceTimersByTimeAsync(61_000));
  sessionStorage.clear();
  await press(openPage(), 'A third thing');
  expect(creates()).toHaveLength(2);
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');
});

it('makes another chat when the one left behind was used since, or never made', async () => {
  await closedTooSoon();
  written.add('made-1');
  await press(openPage(), 'Plan my week');
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-2');

  mock.intent.mockReturnValueOnce(never);
  sessionStorage.clear();
  const page = openPage();
  // The chat made above opens again only where it was made.
  await press(page, 'It never left');
  closePage(page);
  await press(openPage(), 'It never left');
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-3');
});

it("keeps a project's empty chat for a message in that project", async () => {
  await closedTooSoon('project-1');
  const page = openPage();
  await press(page, 'Not in the project');
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-2');
  await press(openPage(), 'In the project', 'project-1');
  expect(creates()).toHaveLength(2);
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');
});

it('a press in Home’s box while New chat is on its way goes with the text (U170)', async () => {
  let answer!: () => void;
  mock.intent.mockImplementationOnce(
    (...args) =>
      new Promise((resolve) => {
        answer = () => resolve(makes(...args));
      }),
  );
  renderHook(() => useHomeDraft());
  const { result } = openPage();
  await act(async () => {
    void result.current.newChat();
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(result.current.takesTyped).toBe(true);
  setHomeDraft('Plan my week and rest');
  pressEarly({ text: 'Plan my week', at: Date.now() });
  await act(async () => {
    answer();
    await vi.advanceTimersByTimeAsync(0);
  });
  expect(mock.drafts.get('made-1')?.text).toBe('Plan my week and rest');
  expect(homeDraft()).toBe('');
  expect(result.current.takesTyped).toBe(false);
  const pressed = vi.fn();
  renderHook(() =>
    useTypedAhead(
      'made-1',
      { current: null },
      { getDraft: vi.fn() } as never,
      undefined,
      pressed,
    ),
  );
  expect(pressed).toHaveBeenCalledExactlyOnceWith(
    expect.objectContaining({ text: 'Plan my week' }),
  );
});
