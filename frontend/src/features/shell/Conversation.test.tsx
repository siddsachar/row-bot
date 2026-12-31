import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ComponentProps } from 'react';
import {
  afterEach,
  beforeEach,
  describe,
  expect,
  it,
  onTestFinished,
  vi,
} from 'vitest';
import type {
  ApprovalView,
  AttachmentView,
  CommandReceipt,
  ConversationView as ConversationRow,
  ConversationWorkspace,
  DelegatedActivityView,
  DelegatedRun,
  ModelChoice,
  SearchPage,
  Snapshot,
  TranscriptPage,
  TranscriptRow,
} from '../../api/types';
import { ChangeNotSavedError } from '../../api/errors';
import { networkFailure } from '../../api/network-failure';
import { AgentAvatar, agentSeed } from '../../ui/AgentAvatar';
import { commandReceipts } from './command-receipts';
import { sendPrompt } from './composer-bridge';
import { ContextHostContext, useContextHostOwner } from './context-host';
import ConversationView, { isNarrowChat, Media } from './Conversation';
import { markFirstChat } from './first-chat';
import { homeDraft, setHomeDraft } from './new-chat';
import useNewChat from './useNewChat';
import SearchConversations from './SearchConversations';

const mock = vi.hoisted(() => ({
  state: {
    selectedConversationId: null as string | null,
    conversation: null as {
      id: string;
      title: string;
      revision: string;
      pinned: boolean;
      incognito?: boolean;
    } | null,
    projection: null as Snapshot | null,
    workspace: null as ConversationWorkspace | null,
    history: null as TranscriptPage | null,
    historyFocus: null,
    earlier: [] as TranscriptRow[],
    earlierAvailable: false,
    loadingEarlier: false,
    conversations: [] as ConversationRow[],
    status: 'ready',
    handshake: {
      instance_id: '',
      may_act: true,
      models: [] as ModelChoice[],
      application_capabilities: [] as string[],
    },
    activity: [],
    loadingConversation: false,
    search: null as SearchPage | null,
    searching: false,
    draftStatus: 'saved',
    suggestions: [],
  },
  version: 0,
  navigate: vi.fn(),
  intent: vi.fn(),
  arrivedMeanwhile: vi.fn(),
  sendingBack: vi.fn(),
  releaseSending: vi.fn(),
  controlsSettled: vi.fn(),
  workspaceFor: vi.fn(),
  waitingMessages: vi.fn(),
  steering: vi.fn(),
  approval: vi.fn(),
  receipt: vi.fn(),
  readConversation: vi.fn(),
  showHistory: vi.fn(),
  showLatest: vi.fn(),
  loadEarlier: vi.fn(),
  selectConversation: vi.fn(),
  loadMoreConversations: vi.fn(),
  conversationActions: vi.fn(),
  reviewConversationAction: vi.fn(),
  executeConversationAction: vi.fn(),
  searchLibrary: vi.fn(),
  close: vi.fn(),
  open: vi.fn(),
  dismiss: vi.fn(),
  download: vi.fn(),
  writeClipboard: vi.fn(),
  openExternal: vi.fn(),
  platformDiscover: vi.fn(),
  drafts: new Map<string, { text: string; attachments: AttachmentView[] }>(),
  setDraft: vi.fn(),
  draftEdits: new Map<string, number>(),
  upload: vi.fn(),
  attachmentThumbnail: vi.fn(() => new Promise<Blob>(() => undefined)),
  composer: vi.fn(),
  refreshWorkspace: vi.fn(),
  refreshListedConversation: vi.fn().mockResolvedValue(undefined),
  notify: vi.fn(),
  goals: vi.fn(),
  reviewGoal: vi.fn(),
  executeGoal: vi.fn(),
  computerUse: vi.fn(),
  computerUsePreview: vi.fn(),
  computerUseCommand: vi.fn(),
  delegatedPage: vi.fn(),
  delegatedRun: vi.fn(),
  pendingApprovals: vi.fn(),
  command: vi.fn(),
  setWatch: vi.fn(),
  forgetConversation: vi.fn(),
  videoProject: vi.fn(),
}));
vi.mock('react-router-dom', () => ({
  Link: ({
    to,
    children,
  }: {
    to: string;
    children?: import('react').ReactNode;
  }) => <a href={to}>{children}</a>,
  useNavigate: () => mock.navigate,
  useLocation: () => ({
    pathname: '/conversations/conversation-a',
    search: '',
  }),
  useInRouterContext: () => false,
}));
vi.mock('../../runtime', () => {
  const runtime = {
    controller: {
      // The first screen is up: its background reads go at once.
      firstScreenSettled: true,
      getSnapshot: () => mock.state,
      getSelectionVersion: () => mock.version,
      dictationScope: () => null,
      voiceControlsScope: () => null,
      dictationCapability: async () => ({
        schema_version: 1,
        browser_dictation_available: false,
        native_capture_available: false,
        reason: 'host_unavailable',
      }),
      getDraft: (id: string) =>
        mock.drafts.get(id) ?? { text: '', attachments: [] },
      setDraft: mock.setDraft,
      draftEdits: (id: string) => mock.draftEdits.get(id) ?? 0,
      upload: mock.upload,
      attachmentThumbnail: mock.attachmentThumbnail,
      composer: mock.composer,
      refreshWorkspace: mock.refreshWorkspace,
      refreshListedConversation: mock.refreshListedConversation,
      goals: mock.goals,
      reviewGoal: mock.reviewGoal,
      executeGoal: mock.executeGoal,
      computerUse: mock.computerUse,
      computerUsePreview: mock.computerUsePreview,
      computerUseCommand: mock.computerUseCommand,
      videoProject: mock.videoProject,
      intent: mock.intent,
      arrivedMeanwhile: mock.arrivedMeanwhile,
      sendingBack: mock.sendingBack,
      releaseSending: mock.releaseSending,
      controlsSettled: mock.controlsSettled,
      stillAsSeen: () => undefined,
      workspaceFor: mock.workspaceFor,
      waitingMessages: mock.waitingMessages,
      steering: mock.steering,
      approval: mock.approval,
      pendingApprovals: mock.pendingApprovals,
      waits: async () => ({ schema_version: 1, items: [] }),
      knowledgeForgetCopies: async () => ({ schema_version: 1, copies: [] }),
      conversationLinks: async () => ({ schema_version: 1, items: [] }),
      outputs: async () => ({
        items: [],
        counts: { made: 0, uploads: 0, working: 0 },
      }),
      skillOffers: async (conversation: string) => ({
        conversation_id: conversation,
        revision: 'none',
        items: [],
      }),
      receipt: mock.receipt,
      readConversation: mock.readConversation,
      showHistory: mock.showHistory,
      showLatest: mock.showLatest,
      loadEarlier: mock.loadEarlier,
      selectConversation: mock.selectConversation,
      loadMoreConversations: mock.loadMoreConversations,
      conversationActions: mock.conversationActions,
      reviewConversationAction: mock.reviewConversationAction,
      executeConversationAction: mock.executeConversationAction,
      searchLibrary: mock.searchLibrary,
      download: mock.download,
      delegatedActivity: (conversationId: string) =>
        mock.delegatedPage(conversationId),
      delegatedRun: (conversationId: string, runId: string) =>
        mock.delegatedRun(conversationId, runId),
      command: mock.command,
      setWatch: mock.setWatch,
      forgetConversation: mock.forgetConversation,
    },
    platform: {
      discover: mock.platformDiscover,
      save: vi.fn(),
      writeClipboard: mock.writeClipboard,
      openExternal: mock.openExternal,
    },
    conversationActionsOwner: {
      get: () => ({ get: () => ({}) }),
    },
  };
  return {
    useClientState: () => mock.state,
    useClientSelector: <T,>(selector: (state: typeof mock.state) => T) =>
      selector(mock.state),
    useRuntime: () => runtime,
    useOptionalRuntime: () => runtime,
  };
});
/** Each time React has to look at a message: it reads what its cards may do. */
const looks = vi.hoisted(() => ({ messages: 0 }));
vi.mock('./TranscriptMessage', async (original) => {
  const real = await original<typeof import('./TranscriptMessage')>();
  const { CardActionsContext } = await import('./TranscriptCards');
  const { memo, useContext } = await import('react');
  return {
    ...real,
    TranscriptMessage: memo(function Counted(
      props: ComponentProps<typeof real.TranscriptMessage>,
    ) {
      useContext(CardActionsContext);
      looks.messages += 1;
      return <real.TranscriptMessage {...props} />;
    }),
  };
});
vi.mock('../../ui/overlays', () => ({
  useNotify: () => () => {},
  useOverlay: () => ({
    close: mock.close,
    open: mock.open,
    dismiss: mock.dismiss,
    notify: mock.notify,
  }),
}));
beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  localStorage.clear();
  setHomeDraft('');
  mock.version = 0;
  mock.state.selectedConversationId = null;
  mock.state.conversation = null;
  mock.state.projection = null;
  mock.state.workspace = null;
  mock.state.history = null;
  mock.state.earlier = [];
  mock.state.earlierAvailable = false;
  mock.state.loadingEarlier = false;
  mock.state.conversations = [];
  mock.state.loadingConversation = false;
  mock.drafts.clear();
  mock.draftEdits.clear();
  mock.setDraft.mockImplementation((id, draft) => {
    mock.drafts.set(id, draft);
    mock.draftEdits.set(id, (mock.draftEdits.get(id) ?? 0) + 1);
  });
  mock.state.search = null;
  mock.state.activity = [];
  mock.state.handshake.instance_id = crypto.randomUUID();
  mock.state.handshake.may_act = true;
  mock.state.handshake.models = [];
  mock.state.handshake.application_capabilities = [];
  mock.platformDiscover.mockResolvedValue({
    status: 'ok',
    value: { kind: 'browser', platform: 'browser', capabilities: [] },
  });
  mock.workspaceFor.mockResolvedValue({ writer_status: '' });
  mock.readConversation.mockImplementation(async (id: string) => chatAs(id));
  mock.pendingApprovals.mockResolvedValue({
    schema_version: 1,
    items: [],
    total: 0,
  });
  mock.controlsSettled.mockResolvedValue(undefined);
  mock.waitingMessages.mockImplementation(async (id: string) => ({
    conversation_id: id,
    generation_id: '',
    items: [],
    has_more: false,
  }));
  mock.selectConversation.mockImplementation(async (id: string) => {
    mock.version++;
    mock.state.selectedConversationId = id;
    mock.state.conversation = { id, title: id, revision: '1', pinned: false };
  });
  mock.delegatedPage.mockImplementation(
    async (conversationId: string): Promise<DelegatedActivityView> => ({
      conversation_id: conversationId,
      parent_conversation_id: null,
      items: [],
      next_cursor: null,
      has_more: false,
    }),
  );
  mock.delegatedRun.mockRejectedValue(
    new Error('No delegated run in this fixture'),
  );
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
/** A chat as Row-Bot has it: never used, unless this says otherwise. */
function chatAs(
  id: string,
  { title = 'New conversation', rows = 0, project = '' } = {},
) {
  return {
    conversation: {
      id,
      title,
      revision: '3',
      pinned: false,
      ...(project ? { project_id: project } : {}),
    },
    history: { rows: Array.from({ length: rows }, () => ({})) },
    draft: { text: '', attachments: [] },
    workspace: {
      resources: [],
      actions: [{ action: 'send', ready: true }],
      controls: {
        model_selection: {
          provider_id: 'fixture',
          model_ref: 'fixture/model',
        },
      },
    },
  };
}
function Conversation(props: Parameters<typeof ConversationView>[0]) {
  const owner = useNewChat();
  return (
    <>
      <button
        onClick={() => void owner.newChat()}
        disabled={owner.creatingChat}
      >
        New chat
      </button>
      <button
        onClick={() =>
          void owner.newChat('What do you remember about my current projects?')
        }
      >
        New chat with example
      </button>
      <button
        onClick={() =>
          void owner.newChat('Create a design: ', undefined, { send: false })
        }
      >
        New chat with a draft
      </button>
      <button
        onClick={() =>
          void owner.newChat('Plan my week', undefined, { home: true })
        }
      >
        Ask from Home
      </button>
      {owner.error && (
        <>
          <p role="alert">{owner.error}</p>
          <button onClick={() => void owner.tryAgain()}>Try again</button>
        </>
      )}
      <ConversationView
        {...props}
        movesToNewChat={owner.movesTyped}
        newChatTakesTyped={owner.takesTyped}
        focusConversationId={owner.focusConversationId}
        onComposerFocused={owner.onComposerFocused}
        firstPrompt={owner.firstPrompt}
        onFirstPromptConsumed={owner.onFirstPromptConsumed}
      />
    </>
  );
}
function conversation() {
  return render(<Conversation onPanel={vi.fn()} />);
}

it('offers earlier messages above the live window only once the selected conversation has opened', async () => {
  mock.state.selectedConversationId = 'conversation-b';
  mock.state.loadingConversation = true;
  mock.state.earlierAvailable = true;
  mock.loadEarlier.mockResolvedValue(undefined);
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  expect(screen.queryByRole('button', { name: 'Earlier messages' })).toBeNull();

  mock.state.conversation = {
    id: 'conversation-b',
    title: 'B',
    revision: '1',
    pinned: false,
  };
  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  expect(screen.queryByRole('button', { name: 'Earlier messages' })).toBeNull();

  mock.state.loadingConversation = false;
  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Earlier messages' }));
  });
  expect(mock.loadEarlier).toHaveBeenCalledOnce();
  expect(mock.showHistory).not.toHaveBeenCalled();
});

it('fences history navigation for a missing or mismatched loaded conversation and during loading', async () => {
  mock.state.selectedConversationId = 'conversation-b';
  mock.state.history = {
    rows: [],
    previous_cursor: 'before',
    next_cursor: 'after',
  } as unknown as TranscriptPage;
  mock.showHistory.mockResolvedValue(undefined);
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  const controls = ['Earlier messages', 'Later messages'].map((name) =>
    screen.getByRole('button', { name }),
  );
  const expectDisabled = () => {
    for (const button of controls) {
      expect(button).toBeDisabled();
      fireEvent.click(button);
    }
    expect(mock.showHistory).not.toHaveBeenCalled();
  };
  expectDisabled();
  mock.state.conversation = {
    id: 'conversation-a',
    title: 'A',
    revision: '1',
    pinned: false,
  };
  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  expectDisabled();
  mock.state.conversation.id = 'conversation-b';
  mock.state.loadingConversation = true;
  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  expectDisabled();
  mock.state.loadingConversation = false;
  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  for (const button of controls) expect(button).toBeEnabled();
  await act(async () => {
    fireEvent.click(controls[0]);
    fireEvent.click(controls[1]);
  });
  expect(mock.showHistory.mock.calls).toEqual([
    [undefined, 'before'],
    [undefined, 'after'],
  ]);
});

function activeConversation(id = 'conversation-a') {
  mock.state.selectedConversationId = id;
  mock.state.conversation = { id, title: id, revision: '1', pinned: false };
  mock.state.projection = {
    rows: [],
    generation: {
      generation_id: 'run-a',
      quiesced: false,
      can_stop: true,
      status: 'running',
    },
  } as unknown as Snapshot;
  mock.drafts.set(id, { text: 'Original queued draft', attachments: [] });
  return commandReceipts.scope(mock.state.handshake.instance_id, id);
}

it('a chat opened while it waits for the code folder says so, until its turn goes on', async () => {
  activeConversation();
  mock.state.conversations = [
    {
      id: 'conversation-a',
      title: 'conversation-a',
      revision: '1',
      pinned: false,
      folder_wait: true,
    },
  ] as typeof mock.state.conversations;
  const view = render(<Conversation onPanel={vi.fn()} />);
  await act(async () => {});
  const line = () => screen.getByRole('group', { name: 'Activity' });
  expect(line()).toHaveTextContent('Waiting for the code folder');
  // The live event is newer than the row.
  mock.state.activity = [
    {
      event: {
        event_id: 'writer-goes-on',
        type: 'agent.activity',
        payload: { run_id: 'chat-run-a', status: 'running', revision: '1' },
      },
    },
  ] as unknown as typeof mock.state.activity;
  await act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
  expect(line()).not.toHaveTextContent('Waiting for the code folder');
});

it('morphs Send into Stop on one button that keeps its place and focus', () => {
  activeConversation();
  const rendered = render(<Conversation onPanel={vi.fn()} />);
  const stop = screen.getByRole('button', { name: 'Stop' });
  expect(stop).toHaveAttribute('data-state', 'stop');
  expect(stop).toHaveAttribute('type', 'button');
  stop.focus();
  mock.state.projection = {
    rows: [],
    generation: null,
  } as unknown as Snapshot;
  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  const send = screen.getByRole('button', { name: 'Send' });
  expect(send).toBe(stop);
  expect(send).toHaveAttribute('data-state', 'send');
  expect(send).toHaveAttribute('type', 'submit');
});

it('says that Stop found no line only until Row-Bot can be reached again (U59)', async () => {
  activeConversation();
  mock.intent.mockRejectedValueOnce(networkFailure());
  await act(async () => conversation());
  vi.useFakeTimers();
  onTestFinished(() => void vi.useRealTimers());
  await press('Stop');
  expect(screen.getByRole('alert')).toHaveTextContent('Disconnected');

  await act(async () => vi.advanceTimersByTimeAsync(4_100));

  expect(screen.queryByRole('alert')).toBeNull();
});

it.each([
  ['the line lost says nothing', networkFailure(), 0],
  ['Row-Bot refused says why', { code: 'operation_pending' }, 1],
])(
  'a read of the message box’s state that %s',
  async (_name, failure, alerts) => {
    withCommands();
    mock.composer.mockRejectedValue(failure);
    vi.useFakeTimers();
    onTestFinished(() => void vi.useRealTimers());
    await act(async () => conversation());

    await act(async () => vi.advanceTimersByTimeAsync(300));

    expect(mock.composer).toHaveBeenCalled();
    expect(screen.queryAllByRole('alert')).toHaveLength(alerts);
  },
);

it('shows a helper’s approval in the chat that started it, with the helper’s name (B348)', async () => {
  activeConversation();
  const waiting = {
    id: 'approval-helper',
    source: 'agent' as const,
    title: 'Catalogue helper',
    what: 'Create a product in Stripe',
    requested_at: '2030-01-01T00:00:00Z',
    expires_at: null,
    conversation_id: 'helper-thread',
    parent_conversation_id: 'conversation-a',
    task_id: null,
  };
  mock.pendingApprovals.mockResolvedValue({
    schema_version: 1,
    items: [
      waiting,
      { ...waiting, id: 'elsewhere', parent_conversation_id: 'other' },
    ],
    total: 2,
  });
  mock.approval.mockResolvedValue({
    id: 'approval-helper',
    status: 'pending',
    revision: '0',
    expires_at: '2030-01-01T00:00:00Z',
    summary: 'Create a product in Stripe.',
    action_label: 'Create a product',
    reason: 'Add the blue mug to the catalogue.',
    risk_class: 'medium',
    scope: 'One product.',
    safe_argument_summary: '{"name":"Blue mug"}',
    requesting_trace_id: 'call-h',
    policy_revision: '1',
    nonce: 'n'.repeat(32),
  } satisfies ApprovalView);

  const view = conversation();
  const card = await screen.findByRole('group', {
    name: 'Catalogue helper needs your approval',
  });
  expect(
    within(card).getByText('Catalogue helper is waiting for your approval.'),
  ).toBeVisible();
  expect(
    await within(card).findByText('Add the blue mug to the catalogue.'),
  ).toBeVisible();
  // Only this chat's helpers: another chat's approval stays there.
  expect(screen.getAllByText(/is waiting for your approval/)).toHaveLength(1);
  view.unmount();
});

it('shows this chat’s own background agent approval in the chat, as Row-Bot (R15)', async () => {
  activeConversation();
  const waiting = {
    id: 'approval-parent',
    source: 'agent' as const,
    title: 'NYC 311 benchmark',
    what: 'Run shell command: python score.py',
    requested_at: '2030-01-01T00:00:00Z',
    expires_at: null,
    conversation_id: 'conversation-a',
    parent_conversation_id: null,
    task_id: null,
  };
  mock.pendingApprovals.mockResolvedValue({
    schema_version: 1,
    items: [
      waiting,
      // Another chat's own agent work stays in that chat.
      { ...waiting, id: 'elsewhere', conversation_id: 'other' },
    ],
    total: 2,
  });
  mock.approval.mockResolvedValue({
    id: 'approval-parent',
    status: 'pending',
    revision: '0',
    expires_at: '2030-01-01T00:00:00Z',
    summary: 'Run shell command: python score.py.',
    action_label: 'Run shell command',
    reason: 'Score the forecasts against the test week.',
    risk_class: 'medium',
    scope: 'One command.',
    safe_argument_summary: '{"command":"python score.py"}',
    requesting_trace_id: 'call-p',
    policy_revision: '1',
    nonce: 'n'.repeat(32),
  } satisfies ApprovalView);

  const view = conversation();
  const card = await screen.findByRole('group', {
    name: 'Row-Bot needs your approval',
  });
  expect(
    within(card).getByText('Row-Bot is waiting for your approval.'),
  ).toBeVisible();
  expect(
    await within(card).findByText('Score the forecasts against the test week.'),
  ).toBeVisible();
  expect(screen.getAllByText(/is waiting for your approval/)).toHaveLength(1);
  view.unmount();
});

it('anchors bounded approval context inline with canonical resolve controls', async () => {
  activeConversation();
  mock.state.projection = {
    ...mock.state.projection!,
    generation: {
      generation_id: 'run-a',
      quiesced: false,
      can_stop: false,
      status: 'waiting_approval',
      approval_id: 'approval-a',
    },
  } as unknown as Snapshot;
  mock.state.activity = [
    {
      cursor: '4',
      event: {
        event_id: 'event-approval',
        type: 'approval.required',
        conversation_id: 'conversation-a',
        projection_revision: '4',
        protocol_version: '1.0',
        server_epoch: 'epoch',
        source: 'runtime',
        source_epoch: 'epoch',
        source_stream_id: 'conversation-a',
        source_sequence_start: '4',
        source_sequence_end: '4',
        payload: {
          status: 'waiting_approval',
          approval_id: 'approval-a',
          action_label: 'fixture_tool',
          reason: 'Read a reviewed local value.',
          risk_class: 'low',
          scope: 'One local read.',
          safe_argument_summary: '{"limit":3}',
          requesting_trace_id: 'call-a',
        },
      },
    },
  ] as never[];
  mock.approval.mockResolvedValue({
    id: 'approval-a',
    status: 'pending',
    revision: '0',
    expires_at: '2030-01-01T00:00:00Z',
    summary: 'Read a reviewed local value.',
    action_label: 'fixture_tool',
    reason: 'Read a reviewed local value.',
    risk_class: 'low',
    scope: 'One local read.',
    safe_argument_summary: '{"limit":3}',
    requesting_trace_id: 'call-a',
    policy_revision: '1',
    nonce: 'n'.repeat(32),
  } satisfies ApprovalView);
  mock.intent.mockResolvedValue({ status: 'accepted' });

  await act(async () => conversation());
  const bar = await screen.findByRole('complementary', {
    name: 'Approval required for fixture_tool',
  });
  expect(bar).toHaveTextContent('Read a reviewed local value.');
  expect(bar).not.toHaveTextContent('Low risk');
  expect(bar).not.toHaveTextContent('One local read.');
  expect(within(bar).getByRole('button', { name: 'Deny' })).toBeVisible();
  expect(within(bar).getByRole('button', { name: 'Details' })).toBeVisible();
  await act(async () =>
    fireEvent.click(within(bar).getByRole('button', { name: 'Details' })),
  );
  expect(mock.open.mock.lastCall?.[0]).toMatchObject({
    title: 'Allow Fixture tool?',
  });
  await act(async () =>
    fireEvent.click(within(bar).getByRole('button', { name: 'Approve' })),
  );
  expect(mock.intent).toHaveBeenCalledWith(
    'approval-a',
    'approval.resolve',
    { decision: 'approve', nonce: 'n'.repeat(32) },
    '0',
  );
  expect(within(bar).getByRole('status')).toHaveTextContent(
    'Approval submitted.',
  );
});

it('a second request right after the first begins with Review again', async () => {
  activeConversation();
  const waitsOn = (approval_id: string) => {
    mock.state.projection = {
      ...mock.state.projection!,
      generation: {
        generation_id: 'run-a',
        quiesced: true,
        can_stop: true,
        status: 'waiting_approval',
        approval_id,
      },
    } as unknown as Snapshot;
  };
  mock.approval.mockImplementation(async (id: string) => ({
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
  }));
  waitsOn('First');
  const view = conversation();
  const first = await screen.findByRole('complementary', { name: /First/ });
  fireEvent.click(within(first).getByRole('button', { name: 'Review' }));
  expect(within(first).getByRole('button', { name: 'Use it' })).toBeVisible();

  waitsOn('Second');
  view.rerender(<Conversation onPanel={vi.fn()} />);
  expect(screen.queryByRole('button', { name: 'Use it' })).toBeNull();
  const second = await screen.findByRole('complementary', { name: /Second/ });
  expect(within(second).getByRole('button', { name: 'Review' })).toBeVisible();
  expect(within(second).queryByRole('button', { name: 'Use it' })).toBeNull();
});

it('a message sent while Row-Bot waits on one question answers it in those words', async () => {
  activeConversation();
  mock.state.projection = {
    ...mock.state.projection!,
    generation: {
      generation_id: 'run-a',
      quiesced: true,
      can_stop: true,
      status: 'waiting_approval',
      approval_id: 'approval-q',
    },
  } as unknown as Snapshot;
  mock.state.activity = [
    {
      cursor: '4',
      event: {
        event_id: 'event-question',
        type: 'approval.required',
        conversation_id: 'conversation-a',
        projection_revision: '4',
        protocol_version: '1.0',
        server_epoch: 'epoch',
        source: 'runtime',
        source_epoch: 'epoch',
        source_stream_id: 'conversation-a',
        source_sequence_start: '4',
        source_sequence_end: '4',
        payload: {
          status: 'waiting_approval',
          approval_id: 'approval-q',
          questions: [
            {
              header: 'Sign in',
              question: 'Sign in to ChatGPT in the browser, then press Done.',
              options: [
                { label: 'Done', recommended: true },
                { label: "I can't" },
              ],
            },
          ],
        },
      },
    },
  ] as never[];
  mock.approval.mockResolvedValue({
    id: 'approval-q',
    status: 'pending',
    revision: '0',
    policy_revision: '1',
    nonce: 'n'.repeat(32),
    questions: [
      {
        header: 'Sign in',
        question: 'Sign in to ChatGPT in the browser, then press Done.',
        options: [{ label: 'Done', recommended: true }, { label: "I can't" }],
      },
    ],
  } satisfies ApprovalView);
  mock.intent.mockResolvedValue({ status: 'accepted' });
  mock.drafts.set('conversation-a', {
    text: 'done, signed in',
    attachments: [],
  });

  await act(async () => conversation());
  await act(async () =>
    fireEvent.submit(screen.getByRole('form', { name: 'Message composer' })),
  );
  await waitFor(() =>
    expect(mock.intent).toHaveBeenCalledWith(
      'approval-q',
      'approval.resolve',
      {
        decision: 'approve',
        nonce: 'n'.repeat(32),
        answers: [{ other: 'done, signed in' }],
      },
      '0',
    ),
  );
  expect(mock.drafts.get('conversation-a')?.text).toBe('');
});

describe('a message sent just after its card was answered (N59)', () => {
  const turn = (generation: object | null) => {
    mock.state.projection = {
      ...mock.state.projection!,
      generation,
    } as unknown as Snapshot;
  };
  const waiting = {
    generation_id: 'run-a',
    quiesced: true,
    can_stop: true,
    status: 'waiting_approval',
    approval_id: 'approval-a',
  };
  async function sendAfterDeny() {
    idleConversation();
    turn(waiting);
    // The card was read while it waited.
    mock.approval.mockResolvedValue({
      id: 'approval-a',
      status: 'pending',
      revision: '0',
      policy_revision: '1',
      nonce: 'n'.repeat(32),
    } satisfies ApprovalView);
    mock.intent.mockImplementation(
      async (_conversation, _type, payload, _revision, commandId) => ({
        command_id: commandId,
        conversation_id: 'conversation-a',
        submission_id: payload.submission_id ?? payload.steering_id,
        status: 'accepted',
      }),
    );
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    mock.approval.mockRejectedValue({ code: 'approval_expired', status: 409 });
    await act(async () => {
      fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message' }), {
        key: 'Enter',
      });
    });
    expect(mock.intent).not.toHaveBeenCalled();
    expect(screen.queryByText(/approval expired/)).toBeNull();
    expect(mock.drafts.get('conversation-a')?.text).toBe(
      'Original queued draft',
    );
    return () =>
      act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
  }

  it.each([
    [
      'waits for the turn that goes on',
      { ...waiting, status: 'running', quiesced: false, approval_id: null },
      'conversation.steer',
    ],
    [
      'is sent once the turn has ended',
      { ...waiting, status: 'completed', approval_id: null },
      'conversation.submit',
    ],
  ])('%s', async (_name, next, type) => {
    const update = await sendAfterDeny();
    turn(next);
    await update();
    await update();
    expect(mock.intent).toHaveBeenCalledTimes(1);
    expect(mock.intent.mock.calls[0].slice(0, 3)).toEqual([
      'conversation-a',
      type,
      expect.objectContaining({ text: 'Original queued draft' }),
    ]);
    expect(mock.drafts.get('conversation-a')?.text).toBe('');
  });

  it('is sent anyway when the turn never goes on, since its card ran out of time', async () => {
    vi.useFakeTimers();
    try {
      await sendAfterDeny();
      await act(async () => vi.advanceTimersByTimeAsync(5000));
      expect(mock.intent).toHaveBeenCalledTimes(1);
      expect(mock.intent.mock.calls[0][1]).toBe('conversation.submit');
    } finally {
      vi.useRealTimers();
    }
  });
});

it('a waiting question card reads as a question in the step line and the status, never an approval (R7)', async () => {
  activeConversation();
  mock.state.projection = {
    ...mock.state.projection!,
    generation: {
      generation_id: 'run-a',
      quiesced: true,
      can_stop: true,
      status: 'waiting_approval',
      approval_id: 'approval-q',
    },
  } as unknown as Snapshot;
  mock.state.activity = [
    {
      cursor: '4',
      event: {
        event_id: 'event-question',
        type: 'approval.required',
        conversation_id: 'conversation-a',
        projection_revision: '4',
        protocol_version: '1.0',
        server_epoch: 'epoch',
        source: 'runtime',
        source_epoch: 'epoch',
        source_stream_id: 'conversation-a',
        source_sequence_start: '4',
        source_sequence_end: '4',
        payload: {
          status: 'waiting_approval',
          approval_id: 'approval-q',
          questions: [
            {
              header: 'Drink',
              question: 'Do you prefer tea or coffee?',
              options: [{ label: 'Tea' }, { label: 'Coffee' }],
            },
          ],
        },
      },
    },
  ] as never[];
  mock.approval.mockReturnValue(new Promise(() => undefined));
  await act(async () => conversation());
  const statuses = screen
    .getAllByRole('status')
    .map((element) => element.textContent ?? '');
  expect(statuses).toContain('Waiting for your answer.');
  expect(statuses.join(' ')).not.toMatch(/approval/i);
  expect(screen.getByRole('group', { name: 'Activity' })).toHaveTextContent(
    'Waiting for your answer',
  );
});

function computerAsking() {
  activeConversation();
  mock.state.projection = {
    ...mock.state.projection!,
    generation: {
      generation_id: 'run-a',
      quiesced: true,
      can_stop: false,
      status: 'waiting_approval',
      approval_id: 'approval-a',
    },
  } as unknown as Snapshot;
  mock.state.activity = [
    {
      cursor: '4',
      event: {
        event_id: 'event-ask',
        type: 'approval.required',
        conversation_id: 'conversation-a',
        projection_revision: '4',
        protocol_version: '1.0',
        server_epoch: 'epoch',
        source: 'runtime',
        source_epoch: 'epoch',
        source_stream_id: 'conversation-a',
        source_sequence_start: '4',
        source_sequence_end: '4',
        payload: {
          status: 'waiting_approval',
          approval_id: 'approval-a',
          action_label: 'Computer activity',
          reason: 'Let Row-Bot use Microsoft Edge in this chat?',
        },
      },
    },
  ] as never[];
}

function computerWorking(patch: Record<string, unknown> = {}) {
  mock.computerUse.mockResolvedValue({
    schema_version: 1,
    conversation_id: 'conversation-a',
    revision: 'c'.repeat(64),
    active: true,
    state: 'working',
    app: 'Microsoft Edge',
    window: 'HomeServe – Make a claim',
    doing: 'Clicked "Leak"',
    has_picture: false,
    problem: null,
    can_stop: true,
    ...patch,
  });
}

it('shows what Row-Bot is doing on the computer, with Stop, in the conversation', async () => {
  activeConversation();
  computerWorking();
  mock.state.handshake.application_capabilities = ['computer:interactive'];
  mock.computerUseCommand.mockResolvedValue({
    schema_version: 1,
    command_id: crypto.randomUUID(),
    action: 'computer_use.stop',
    conversation_id: 'conversation-a',
    status: 'completed',
    code: null,
    computer_use: null,
  });

  await act(async () => conversation());
  const step = await screen.findByRole('region', {
    name: 'Using Microsoft Edge',
  });
  expect(step).toHaveTextContent('Using Microsoft Edge');
  expect(step).toHaveTextContent('HomeServe – Make a claim');
  expect(within(step).getByRole('status')).toHaveTextContent('Clicked "Leak"');
  await act(async () =>
    fireEvent.click(
      within(step).getByRole('button', { name: 'Stop using the computer' }),
    ),
  );
  expect(mock.computerUseCommand).toHaveBeenCalledWith(
    'conversation-a',
    'computer_use.stop',
  );
});

it('keeps the approval card beside the step while computer use waits for an OK', async () => {
  computerAsking();
  computerWorking({ state: 'waiting_approval', doing: '' });
  mock.state.handshake.application_capabilities = ['computer:interactive'];
  mock.approval.mockResolvedValue({
    id: 'approval-a',
    status: 'pending',
    revision: '0',
    expires_at: '2030-01-01T00:00:00Z',
    summary: 'Pay in Microsoft Edge?',
    action_label: 'Computer activity',
    question: 'Pay in Microsoft Edge?',
    reason:
      'Row-Bot will click "Confirm and pay £60" in Microsoft Edge. This can charge you.',
    risk_class: 'high',
    scope: 'Only this requested action will be resolved.',
    safe_argument_summary: '',
    requesting_trace_id: '',
    policy_revision: '1',
    nonce: 'n'.repeat(32),
  } satisfies ApprovalView);

  await act(async () => conversation());
  const step = await screen.findByRole('region', {
    name: 'Using Microsoft Edge',
  });
  expect(within(step).getByRole('status')).toHaveTextContent(
    'Waiting for your OK',
  );
  expect(
    await screen.findByRole('complementary', { name: /Approval required/ }),
  ).toBeVisible();
});

it('keeps the approval card on another device and never asks about the computer', async () => {
  computerAsking();
  mock.approval.mockResolvedValue({
    id: 'approval-a',
    status: 'pending',
    revision: '0',
    expires_at: '2030-01-01T00:00:00Z',
    summary: 'Let Row-Bot use Microsoft Edge in this chat?',
    action_label: 'Computer activity',
    reason: 'Let Row-Bot use Microsoft Edge in this chat?',
    risk_class: 'unknown',
    scope: 'Only this requested action will be resolved.',
    safe_argument_summary: '',
    requesting_trace_id: '',
    policy_revision: '1',
    nonce: 'n'.repeat(32),
  } satisfies ApprovalView);

  await act(async () => conversation());
  expect(
    await screen.findByRole('complementary', { name: /Approval required/ }),
  ).toBeVisible();
  expect(mock.computerUse).not.toHaveBeenCalled();
  expect(screen.queryByRole('region', { name: /^Using / })).toBeNull();
});

it('renders assistant Markdown safely and copies only the visible canonical text', async () => {
  activeConversation();
  mock.state.projection = {
    ...mock.state.projection!,
    // Turn actions appear once the reply has finished streaming.
    generation: {
      generation_id: 'run-a',
      quiesced: true,
      can_stop: false,
      status: 'completed',
    },
    rows: [
      {
        id: 'row-a',
        message_id: 'message-a',
        role: 'assistant',
        blocks: [
          {
            type: 'text',
            text: '# Summary\n\n**Ready** with [docs](https://example.test).\n\n<script>never markup</script>',
          },
        ],
        tool_call_ids: ['tool-a'],
        content_status: 'lazy',
        content_ref: 'content-a',
      },
    ],
  } as unknown as Snapshot;
  mock.writeClipboard.mockResolvedValue({
    status: 'ok',
    value: null,
  });
  await act(async () => {
    conversation();
  });
  const message = screen.getByRole('article', { name: 'Row-Bot message' });
  expect(message.querySelector(':scope > .transcript-content')).not.toBeNull();
  expect(
    within(message).getByRole('heading', { name: 'Summary' }),
  ).toBeVisible();
  expect(within(message).getByText('Ready')).toHaveProperty(
    'tagName',
    'STRONG',
  );
  expect(
    within(message).getByText('<script>never markup</script>'),
  ).toBeVisible();
  expect(message.querySelector('script')).toBeNull();
  // No call count: the activity row carries tools. The author is in the
  // message's name; its turn marker is decorative (B271).
  expect(
    within(message).getByText('Row-Bot').closest('[aria-hidden="true"]'),
  ).not.toBeNull();
  expect(within(message).getByText('Paged content')).toBeVisible();
  await act(async () =>
    fireEvent.click(
      within(message).getByRole('button', { name: 'Copy message' }),
    ),
  );
  expect(mock.writeClipboard).toHaveBeenCalledExactlyOnceWith(
    '# Summary\n\n**Ready** with [docs](https://example.test).\n\n<script>never markup</script>',
  );
  expect(within(message).getByRole('status')).toHaveTextContent(
    'Visible message copied.',
  );
  expect(
    within(message).getByRole('button', { name: 'Copied message' }),
  ).toBeVisible();
});

it('opens the managed browser as a panel and closes the Context sheet it came from', async () => {
  activeConversation();
  const user = userEvent.setup();
  const onPanel = vi.fn();
  await act(async () => {
    render(<Conversation onPanel={onPanel} />);
  });
  await user.click(
    screen.getByRole('button', { name: 'Conversation actions' }),
  );
  await user.click(
    await screen.findByRole('menuitem', { name: 'Open browser' }),
  );
  expect(onPanel).toHaveBeenCalledWith(
    expect.objectContaining({ panel_kind: 'browser.live' }),
  );
  // Below 1024px Context is a sheet: the panel must not open behind it.
  expect(mock.dismiss).toHaveBeenCalledWith('conversation-context');
});

it('opens the Browser pane by itself once when a turn starts using the browser', async () => {
  activeConversation();
  const browsing = {
    group_id: 'group-browser',
    name: 'browser_navigate',
    kind: 'browser',
    group_order: 0,
    status: 'running',
    counts: {},
    items: [],
  } as unknown as NonNullable<TranscriptRow['traces']>[number];
  mock.state.projection = {
    ...mock.state.projection,
    rows: [
      {
        id: 'u1',
        message_id: 'u1',
        role: 'user',
        blocks: [{ type: 'text', text: 'Open github.com/login.' }],
      },
      {
        id: 'a1',
        message_id: 'a1',
        role: 'assistant',
        blocks: [],
        traces: [browsing],
      },
    ],
  } as unknown as Snapshot;
  const onPanel = vi.fn();
  const rendered = render(<Conversation onPanel={onPanel} />);
  await act(async () => {});
  const opened = () =>
    onPanel.mock.calls.filter(
      ([panel]) => panel?.panel_kind === 'browser.live',
    );
  expect(opened()).toHaveLength(1);
  // The person closed it: the same turn doesn't open it again, even when an
  // approval resumes it under a new generation.
  mock.state.projection = {
    ...mock.state.projection,
    generation: {
      ...mock.state.projection!.generation,
      generation_id: 'run-b',
    },
  } as unknown as Snapshot;
  rendered.rerender(<Conversation onPanel={onPanel} />);
  await act(async () => {});
  expect(opened()).toHaveLength(1);
  // Nor when Row-Bot reads a message the person sent meanwhile: it is the same turn.
  mock.state.projection = {
    ...mock.state.projection,
    rows: [
      ...mock.state.projection!.rows,
      {
        id: 'u2',
        message_id: 'u2',
        role: 'user',
        mid_turn: true,
        blocks: [{ type: 'text', text: 'Then star it.' }],
      },
    ],
  } as unknown as Snapshot;
  rendered.rerender(<Conversation onPanel={onPanel} />);
  await act(async () => {});
  expect(opened()).toHaveLength(1);
  // On a narrow window the pane would cover the chat: the step's Open stays.
  rendered.unmount();
  onPanel.mockClear();
  render(<Conversation onPanel={onPanel} contextPlacement="compact" />);
  await act(async () => {});
  expect(opened()).toHaveLength(0);
});

it.each([
  ['keeps', 'assistant:live:pass:one'],
  ['draws anew', undefined],
])(
  '%s a streamed answer’s message as its saved row replaces it, as the server says (live_row_id)',
  async (keeps, liveRowId) => {
    activeConversation();
    const asked = {
      id: 'user:submission:asked',
      message_id: 'asked',
      role: 'user',
      blocks: [{ type: 'text', text: 'Show me the clip.' }],
    };
    const answer = [{ type: 'text', text: 'Here is the clip.' }];
    mock.state.projection = {
      rows: [
        asked,
        { id: 'assistant:live:pass:one', role: 'assistant', blocks: answer },
      ],
      generation: mock.state.projection?.generation ?? null,
    } as unknown as Snapshot;
    let rendered!: ReturnType<typeof conversation>;
    await act(async () => {
      rendered = conversation();
    });
    const streamed = screen.getByText('Here is the clip.').closest('article');

    mock.state.projection = {
      rows: [
        asked,
        {
          id: 'assistant:checkpoint:a',
          message_id: 'a',
          role: 'assistant',
          blocks: answer,
          live_row_id: liveRowId,
        },
      ],
      generation: null,
    } as unknown as Snapshot;
    await act(async () => {
      rendered.rerender(<Conversation onPanel={vi.fn()} />);
    });

    const saved = screen.getByText('Here is the clip.').closest('article');
    expect(saved).not.toBeNull();
    // The same element: what it shows (a video playing in it) carries on.
    expect(saved === streamed).toBe(keeps === 'keeps');
  },
);

it('keeps a saved answer’s message, shown beside its live row for a moment, once the live row goes', async () => {
  // Drawn anew, a visual in it would load a second time (main's browser smoke, after #1825).
  activeConversation();
  const asked = {
    id: 'user:submission:asked',
    message_id: 'asked',
    role: 'user',
    blocks: [{ type: 'text', text: 'Draw the water cycle.' }],
  };
  const live = {
    id: 'assistant:live:pass:one',
    role: 'assistant',
    blocks: [{ type: 'text', text: 'Drawing it…' }],
  };
  const saved = {
    id: 'assistant:checkpoint:a',
    message_id: 'a',
    role: 'assistant',
    blocks: [{ type: 'text', text: 'Here is the water cycle.' }],
    live_row_id: live.id,
  };
  const show = (rows: object[]) => {
    mock.state.projection = {
      rows,
      generation: null,
    } as unknown as Snapshot;
  };
  show([asked, live]);
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  show([asked, saved, live]);
  await act(async () => {
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  const beside = screen
    .getByText('Here is the water cycle.')
    .closest('article');
  expect(beside).not.toBeNull();
  show([asked, saved]);
  await act(async () => {
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(screen.getByText('Here is the water cycle.').closest('article')).toBe(
    beside,
  );
});

it("draws a long turn's first steps once, though they are saved above the rows here", async () => {
  activeConversation();
  const step = (call: string) => ({
    cursor: call,
    event: {
      event_id: `event-${call}`,
      type: 'tool.activity',
      conversation_id: 'conversation-a',
      payload: {
        state: 'tool_done',
        tool_call_id: call,
        tool_name: 'web_search',
        status: 'succeeded',
      },
    },
  });
  mock.state.activity = [step('call-1'), step('call-2')] as never[];
  mock.state.projection = {
    rows: [
      {
        id: 'assistant:checkpoint:m2',
        message_id: 'm2',
        role: 'assistant',
        blocks: [{ type: 'text', text: 'Found it.' }],
        traces: [
          {
            group_id: 'call-2',
            name: 'web_search',
            kind: 'generic',
            group_order: 0,
            status: 'succeeded',
            counts: { succeeded: 1 },
            items: [
              {
                item_id: 'call-2',
                group_id: 'call-2',
                call_id: 'call-2',
                call_order: 0,
                group_order: 0,
                canonical_name: 'web_search',
                group_name: 'web_search',
                group_kind: 'generic',
                status: 'succeeded',
                safe_summary: '',
                summary_truncated: false,
              },
            ],
          },
        ],
      },
    ],
    generation: null,
  } as unknown as Snapshot;
  await act(async () => {
    render(<Conversation onPanel={vi.fn()} />);
  });
  expect(screen.getAllByText(/^Used 1 tool/)).toHaveLength(1);
});

it('opens a video made in the turn in flight from its card', async () => {
  // A card from the turn still in flight opens beside this chat like a settled one.
  activeConversation();
  mock.videoProject.mockResolvedValue({
    project_id: 'project-a',
    title: 'Fernleaf Teas',
    status: 'made',
    number: 1,
    latest: 1,
    versions: [],
    checks_passed: true,
  });
  mock.state.activity = [
    {
      cursor: '5',
      event: {
        event_id: 'event-video',
        type: 'tool.activity',
        conversation_id: 'conversation-a',
        payload: {
          tool_call_id: 'call-video',
          specialization: { kind: 'video_project', project_id: 'project-a' },
        },
      },
    },
  ] as never[];
  await act(async () => {
    render(<Conversation onPanel={vi.fn()} />);
  });
  const card = await screen.findByRole('group', {
    name: 'Fernleaf Teas · video',
  });
  expect(within(card).getByRole('button', { name: 'Open' })).toBeEnabled();
});

it('opens reviewed conversation management from the existing action menu', async () => {
  activeConversation();
  const user = userEvent.setup();
  await act(async () => {
    conversation();
  });
  await user.click(
    screen.getByRole('button', { name: 'Conversation actions' }),
  );
  await user.click(
    await screen.findByRole('menuitem', { name: 'Manage conversation' }),
  );
  const options = mock.open.mock.lastCall?.[0];
  // Titled with the conversation's name; the meta line says its type (B237).
  expect(options.description).toMatch(/^Chat/);
  expect(options.content.props).toMatchObject({
    conversationId: 'conversation-a',
    load: mock.conversationActions,
    review: mock.reviewConversationAction,
    execute: mock.executeConversationAction,
    onDelete: expect.any(Function),
  });

  // A name or pin saved here shows in the chat…
  mock.selectConversation.mockClear();
  options.content.props.onChanged();
  expect(mock.selectConversation).toHaveBeenCalledWith('conversation-a');
  // …but one that finishes saving once another chat is open never brings
  // the person back.
  mock.selectConversation.mockClear();
  mock.state.selectedConversationId = 'conversation-b';
  options.content.props.onChanged();
  expect(mock.selectConversation).not.toHaveBeenCalled();
});

it('publishes how far the composer reaches up from the bottom, so notices float above it', async () => {
  let top = 600;
  vi.spyOn(HTMLFormElement.prototype, 'getClientRects').mockImplementation(
    () => [{}] as unknown as DOMRectList,
  );
  vi.spyOn(
    HTMLFormElement.prototype,
    'getBoundingClientRect',
  ).mockImplementation(() => ({ top }) as DOMRect);
  activeConversation();
  let view!: ReturnType<typeof conversation>;
  await act(async () => {
    view = conversation();
  });
  const root = document.documentElement;
  const clearance = () => root.style.getPropertyValue('--composer-clearance');
  expect(clearance()).toBe(`${window.innerHeight - 600}px`);
  // It grows (a longer draft) or moves (the window, a bottom panel).
  top = 480;
  act(() => {
    window.dispatchEvent(new Event('resize'));
  });
  expect(clearance()).toBe(`${window.innerHeight - 480}px`);
  // Another composer on screen keeps it when this one goes.
  let other!: ReturnType<typeof conversation>;
  await act(async () => {
    other = conversation();
  });
  view.unmount();
  expect(clearance()).toBe(`${window.innerHeight - 480}px`);
  other.unmount();
  expect(clearance()).toBe('');
});

it('has notices float above the line that says why a press failed', async () => {
  const drawn = (element: Element) =>
    element.matches('form') ? 600 : element.matches('.chat-error') ? 540 : null;
  vi.spyOn(Element.prototype, 'getClientRects').mockImplementation(function (
    this: Element,
  ) {
    return (drawn(this) === null ? [] : [{}]) as unknown as DOMRectList;
  });
  vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(
    function (this: Element) {
      return { top: drawn(this) ?? 0 } as DOMRect;
    },
  );
  activeConversation();
  mock.intent.mockRejectedValueOnce(networkFailure());
  await act(async () => conversation());
  const clearance = () =>
    document.documentElement.style.getPropertyValue('--composer-clearance');
  expect(clearance()).toBe(`${window.innerHeight - 600}px`);

  await press('Stop');
  expect(clearance()).toBe(`${window.innerHeight - 540}px`);
  await press('Dismiss error');
  expect(clearance()).toBe(`${window.innerHeight - 600}px`);
});

it('deletes from the details menu after confirmation: the chat closes and is deleted at once, with Undo (B343)', async () => {
  activeConversation();
  const handshake = mock.state.handshake as { client_session_id?: string };
  handshake.client_session_id = 'session-a';
  try {
    mock.command.mockResolvedValue({ status: 'DeleteCompleted' });
    const user = userEvent.setup();
    await act(async () => {
      conversation();
    });
    await user.click(
      screen.getByRole('button', { name: 'Conversation actions' }),
    );
    await user.click(
      await screen.findByRole('menuitem', { name: 'Delete conversation' }),
    );
    const confirmation = mock.open.mock.lastCall?.[0];
    expect(confirmation).toMatchObject({
      kind: 'alert',
      confirmLabel: 'Delete conversation',
    });
    expect(mock.navigate).not.toHaveBeenCalledWith('/');
    await act(async () => confirmation.onConfirm());
    expect(mock.navigate).toHaveBeenCalledWith('/');
    expect(mock.forgetConversation).toHaveBeenCalledWith('conversation-a');
    // Sent at once, so closing the page while Undo shows can't undo it.
    expect(mock.command).toHaveBeenCalledWith(
      'conversation-a',
      expect.objectContaining({
        type: 'conversation.delete',
        expected_revision: '1',
        payload: { undo: true },
      }),
      expect.any(String),
    );
    expect(mock.intent).not.toHaveBeenCalled();
    const [message, , undo] = mock.notify.mock.lastCall!;
    expect(message).toBe("Deleted 'conversation-a'.");
    expect(undo).toMatchObject({ label: 'Undo' });
  } finally {
    delete handshake.client_session_id;
  }
});

it('keeps the context rail quiet: empty Working on and Agents sections stay hidden (B7)', async () => {
  idleConversation();
  await act(async () => conversation());

  const rail = screen.getByRole('complementary', {
    name: 'Conversation details',
  });
  // Delegated activity has loaded with nothing to show.
  await waitFor(() =>
    expect(
      within(rail).getByText('No delegated agents in this conversation.'),
    ).not.toBeVisible(),
  );
  expect(
    within(rail).queryByRole('heading', { name: 'Working on' }),
  ).not.toBeInTheDocument();
  expect(
    within(rail).getByText('Agents', { selector: 'summary' }),
  ).not.toBeVisible();
  // Find and the terminal live in the header (B223).
  expect(
    within(rail).getByRole('button', { name: 'Add resource' }),
  ).toBeVisible();
  expect(
    within(rail).queryByRole('button', { name: 'Interactive terminal' }),
  ).not.toBeInTheDocument();
  expect(
    within(document.querySelector('.conversation-heading')!).queryByRole(
      'button',
      {
        name: 'Add resource',
      },
    ),
  ).not.toBeInTheDocument();
});

it('uses one persistent Conversation details entry point for the compact sheet', async () => {
  idleConversation();
  let rendered!: ReturnType<typeof render>;
  await act(async () => {
    rendered = render(<ConversationView onPanel={vi.fn()} compactContext />);
  });

  expect(
    screen.queryByRole('complementary', { name: 'Conversation details' }),
  ).not.toBeInTheDocument();
  mock.state.loadingConversation = true;
  rendered.rerender(<ConversationView onPanel={vi.fn()} compactContext />);
  const toggle = () =>
    screen.getByRole('button', { name: 'Conversation details' });
  expect(toggle()).toBeDisabled();
  fireEvent.click(toggle());
  expect(mock.open).not.toHaveBeenCalled();
  mock.state.loadingConversation = false;
  rendered.rerender(<ConversationView onPanel={vi.fn()} compactContext />);
  expect(toggle()).toBeEnabled();
  fireEvent.click(toggle());
  expect(mock.open.mock.lastCall?.[0]).toMatchObject({
    kind: 'sheet',
    key: 'conversation-context',
    title: 'Conversation details',
  });
});

function PlacedConversation({
  placement,
}: {
  placement: 'inline' | 'compact';
}) {
  const { host, parking } = useContextHostOwner();
  return (
    <ContextHostContext.Provider value={host}>
      <ConversationView onPanel={vi.fn()} contextPlacement={placement} />
      <div ref={parking} hidden />
    </ContextHostContext.Provider>
  );
}

it('opens Conversation details with one tap after moving between a desktop and a phone layout (B402)', async () => {
  idleConversation();
  withBoundFolder();
  localStorage.removeItem('row-bot.context-hidden.v1');
  let rendered!: ReturnType<typeof render>;
  await act(async () => {
    rendered = render(<PlacedConversation placement="inline" />);
  });
  const details = () =>
    screen.getByRole('complementary', {
      name: 'Conversation details',
      hidden: true,
    });
  const toggle = () =>
    screen.getByRole('button', { name: 'Conversation details' });
  const sheets = () =>
    mock.open.mock.calls.filter(
      ([overlay]) => overlay.key === 'conversation-context',
    ).length;
  // A desktop pins the details open beside the chat.
  expect(details()).toBeVisible();

  // The window narrows to a phone: the chat shows, and one tap opens the sheet.
  rendered.rerender(<PlacedConversation placement="compact" />);
  expect(details()).not.toBeVisible();
  fireEvent.click(toggle());
  expect(sheets()).toBe(1);

  // Wide again, the card shows the details: the sheet closes rather than sit
  // empty over the chat, to come back empty on the phone.
  rendered.rerender(<PlacedConversation placement="inline" />);
  expect(mock.dismiss).toHaveBeenCalledWith('conversation-context');
  expect(details()).toBeVisible();

  rendered.rerender(<PlacedConversation placement="compact" />);
  fireEvent.click(toggle());
  expect(sheets()).toBe(2);
});

function transcriptGeometry(initialHeight = 900) {
  let height = initialHeight;
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(
    function (this: HTMLElement) {
      return this.classList.contains('transcript') ? height : 0;
    },
  );
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(
    function (this: HTMLElement) {
      return this.classList.contains('transcript') ? 100 : 0;
    },
  );
  return (next: number) => {
    height = next;
  };
}

it('follows live rows until the reader scrolls away and resumes only on explicit Latest', async () => {
  activeConversation();
  const height = transcriptGeometry();
  let view!: ReturnType<typeof conversation>;
  await act(async () => {
    view = conversation();
  });
  const log = screen.getByRole('log');
  expect(log.scrollTop).toBe(800);
  height(1100);
  mock.state.projection = { ...mock.state.projection!, rows: [] };
  view.rerender(<Conversation onPanel={vi.fn()} />);
  expect(log.scrollTop).toBe(1000);

  log.scrollTop = 250;
  fireEvent.scroll(log);
  height(1400);
  mock.state.projection = { ...mock.state.projection!, rows: [] };
  view.rerender(<Conversation onPanel={vi.fn()} />);
  expect(log.scrollTop).toBe(250);
  fireEvent.click(screen.getByRole('button', { name: 'Latest messages' }));
  expect(log.scrollTop).toBe(1300);
  expect(screen.queryByRole('button', { name: 'Latest messages' })).toBeNull();
  expect(mock.drafts.get('conversation-a')?.text).toBe('Original queued draft');
  expect(mock.showLatest).not.toHaveBeenCalled();
});

it('stays on the latest row when the layout, not the reader, moves the transcript', async () => {
  activeConversation();
  let client = 100;
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(
    function (this: HTMLElement) {
      return this.classList.contains('transcript') ? 900 : 0;
    },
  );
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(
    function (this: HTMLElement) {
      return this.classList.contains('transcript') ? client : 0;
    },
  );
  await act(async () => {
    conversation();
  });
  const log = screen.getByRole('log');
  expect(log.scrollTop).toBe(800);
  // A panel opens and the composer grows: the transcript is 38px shorter and
  // the browser reports a scroll before any resize callback runs.
  client = 62;
  fireEvent.scroll(log);
  expect(log.scrollTop).toBe(838);
  expect(screen.queryByRole('button', { name: 'Latest messages' })).toBeNull();
  // The reader scrolling away still stops following.
  log.scrollTop = 300;
  fireEvent.scroll(log);
  expect(
    screen.getByRole('button', { name: 'Latest messages' }),
  ).toBeInTheDocument();
});

it('an empty chat taller than its space fades where it hides more, and has no Latest to go to', async () => {
  idleConversation();
  vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(
    function (this: HTMLElement) {
      return this.classList.contains('transcript') ? 560 : 0;
    },
  );
  vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(
    function (this: HTMLElement) {
      return this.classList.contains('transcript') ? 480 : 0;
    },
  );
  await act(async () => {
    conversation();
  });
  expect(screen.getByRole('group', { name: 'Example prompts' })).toBeVisible();
  const log = screen.getByRole('log');
  expect(log).toHaveAttribute('data-clipped', 'end');
  // Halfway down, both edges hide some, and there is no Latest pill to cover
  // the last suggestion.
  log.scrollTop = 40;
  fireEvent.scroll(log);
  expect(log).toHaveAttribute('data-clipped', 'both');
  expect(screen.queryByRole('button', { name: 'Latest messages' })).toBeNull();
  log.scrollTop = 80;
  fireEvent.scroll(log);
  expect(log).toHaveAttribute('data-clipped', 'start');
  expect(screen.queryByRole('button', { name: 'Latest messages' })).toBeNull();
});

it('preserves an older history position and follows the newest window after leaving history or switching conversation', async () => {
  activeConversation();
  transcriptGeometry();
  let view!: ReturnType<typeof conversation>;
  await act(async () => {
    view = conversation();
  });
  const log = screen.getByRole('log');
  log.scrollTop = 200;
  mock.state.history = { rows: [] } as unknown as TranscriptPage;
  view.rerender(<Conversation onPanel={vi.fn()} />);
  fireEvent.scroll(log);
  mock.state.projection = { ...mock.state.projection!, rows: [] };
  view.rerender(<Conversation onPanel={vi.fn()} />);
  expect(log.scrollTop).toBe(200);
  fireEvent.click(screen.getByRole('button', { name: 'Latest messages' }));
  expect(mock.showLatest).toHaveBeenCalledOnce();
  mock.state.history = null;
  view.rerender(<Conversation onPanel={vi.fn()} />);
  expect(log.scrollTop).toBe(800);
  log.scrollTop = 200;
  fireEvent.scroll(log);
  activeConversation('conversation-b');
  await act(async () => {
    view.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(log.scrollTop).toBe(800);
  expect(screen.queryByRole('button', { name: 'Latest messages' })).toBeNull();
});

it('follows media and pane size changes without moving older readers or accepting disposed observers', async () => {
  const observers: {
    callback: () => void;
    disconnect: ReturnType<typeof vi.fn>;
    observe: ReturnType<typeof vi.fn>;
  }[] = [];
  vi.stubGlobal(
    'ResizeObserver',
    class {
      disconnect = vi.fn();
      observe = vi.fn();
      constructor(callback: () => void) {
        observers.push({
          callback,
          disconnect: this.disconnect,
          observe: this.observe,
        });
      }
    },
  );
  activeConversation();
  const height = transcriptGeometry();
  let view!: ReturnType<typeof conversation>;
  await act(async () => {
    view = conversation();
  });
  const log = screen.getByRole('log');
  // The transcript's observer watches the log and its content.
  const watchesTranscript = (observer: (typeof observers)[number]) =>
    observer.observe.mock.calls.length === 2 &&
    observer.observe.mock.calls.some(([target]) => target === log);
  const first = observers.find(watchesTranscript)!;
  height(1200);
  act(() => first.callback());
  expect(log.scrollTop).toBe(1100);
  log.scrollTop = 300;
  fireEvent.scroll(log);
  height(1600);
  act(() => first.callback());
  expect(log.scrollTop).toBe(300);
  activeConversation('conversation-b');
  await act(async () => {
    view.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(first.disconnect).toHaveBeenCalledOnce();
  log.scrollTop = 123;
  act(() => first.callback());
  expect(log.scrollTop).toBe(123);
  const latest = [...observers].reverse().find(watchesTranscript)!;
  view.unmount();
  act(() => latest.callback());
  expect(latest.disconnect).toHaveBeenCalledOnce();
  expect(log.scrollTop).toBe(123);
});

/** A folder bound to the chat, so its details have something to show. */
function withBoundFolder() {
  mock.state.workspace!.resources = [
    {
      resource_ref: 'conversation-a:binding',
      conversation_revision: '1',
      binding: {
        binding_id: 'binding',
        kind: 'workspace',
        resource_id: 'workspace',
        role: 'primary',
        revision: '2',
      },
      title: 'Project',
      resource_revision: '3',
      available: true,
    },
  ] as unknown as ConversationWorkspace['resources'];
}

function idleConversation() {
  activeConversation();
  mock.state.projection = null;
  mock.state.workspace = {
    conversation_id: 'conversation-a',
    revision: '1',
    controls: {
      model_selection: { provider_id: 'fixture', model_ref: 'fixture/model' },
      runtime_mode: 'chat_only',
      profile_id: '',
      approval_mode: 'approve',
    },
    resources: [],
    profiles: [],
    actions: [{ action: 'send', ready: true }],
  } as unknown as ConversationWorkspace;
  return commandReceipts.scope(
    mock.state.handshake.instance_id,
    'conversation-a',
    'submit',
  );
}

it('takes a card’s or panel’s words only once a turn has ended, never mid-answer (R30)', async () => {
  idleConversation();
  mock.intent.mockResolvedValue({ status: 'accepted' });
  // Row-Bot is answering: the server would refuse a new message, so a
  // product card's Compare is not sent (its buttons wait, disabled).
  mock.state.projection = {
    rows: [],
    generation: {
      generation_id: 'run-a',
      quiesced: false,
      can_stop: true,
      status: 'running',
    },
  } as unknown as Snapshot;
  const rendered = render(<Conversation onPanel={vi.fn()} />);
  await act(async () => {});
  let taken = true;
  act(() => {
    taken = sendPrompt('conversation-a', 'Compare the Teapot with the others.');
  });
  expect(taken).toBe(false);
  expect(mock.intent).not.toHaveBeenCalledWith(
    'conversation-a',
    'conversation.submit',
    expect.anything(),
    expect.anything(),
    expect.anything(),
    expect.anything(),
  );

  mock.state.projection = { rows: [], generation: null } as unknown as Snapshot;
  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  await act(async () => {});
  act(() => {
    taken = sendPrompt('conversation-a', 'Compare the Teapot with the others.');
  });
  expect(taken).toBe(true);
});

it('sends a product card’s Buy as the person’s words marked as a Buy press (J7)', async () => {
  idleConversation();
  mock.intent.mockResolvedValue({ status: 'accepted' });
  render(<Conversation onPanel={vi.fn()} />);
  await act(async () => {});
  act(() => {
    sendPrompt('conversation-a', 'Buy the Teapot, size Large.', { buy: true });
  });
  await act(async () => {});
  const submit = mock.intent.mock.calls.find(
    (call) => call[1] === 'conversation.submit',
  );
  expect(submit?.[2]).toMatchObject({
    text: 'Buy the Teapot, size Large.',
    buy_press: true,
  });
  expect(submit?.[2]).not.toHaveProperty('tapped_choice');
  expect(submit?.[2]).not.toHaveProperty('surface_action');
});

function waitingItem(text = 'Waiting follow-up') {
  return {
    id: 'submission-waiting',
    submission_id: 'submission-waiting',
    generation_id: 'generation-waiting',
    text,
    revision: '2',
    state: 'paused' as const,
    editable: true,
    removable: true,
  };
}

it('drops a send the server refused because a message waits, and offers Send now (B107)', async () => {
  const key = idleConversation();
  mock.state.projection = {
    rows: [
      {
        id: 'user:submission:stopped',
        message_id: 'stopped',
        role: 'user',
        blocks: [{ type: 'text', text: 'Stopped question' }],
      },
    ],
    generation: {
      generation_id: 'run-stopped',
      quiesced: true,
      can_stop: false,
      status: 'stopped',
    },
  } as unknown as Snapshot;
  mock.waitingMessages.mockResolvedValue({
    conversation_id: 'conversation-a',
    generation_id: '',
    items: [waitingItem()],
    has_more: false,
  });
  mock.workspaceFor.mockResolvedValue({ revision: '7', writer_status: '' });
  mock.intent.mockImplementation(async (_id, type) => {
    if (type === 'conversation.submit')
      throw { code: 'queue_pending', status: 409 };
    return { status: 'completed', conversation_id: 'conversation-a' };
  });
  await act(async () => {
    conversation();
  });
  const waiting = await screen.findByRole(
    'region',
    { name: 'Waiting messages' },
    { timeout: 2000 },
  );
  expect(waiting).toHaveTextContent('1 message waiting');
  // The stopped notice points at the waiting message instead of offering a
  // Send again the server would refuse.
  expect(screen.queryByRole('button', { name: 'Send again' })).toBeNull();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  const alert = screen.getByRole('alert');
  expect(alert).toHaveTextContent(
    'A message is waiting to be sent. Send it now, or discard it first.',
  );
  // Refused before anything ran: no claim blocks the composer, no pending
  // "sending" bubble, no check button.
  expect(commandReceipts.read(key)).toBeNull();
  expect(
    screen.queryByRole('article', {
      name: 'You message, sending',
    }),
  ).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Check if it was sent' }),
  ).toBeNull();
  expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled();
  await act(async () => {
    fireEvent.click(within(alert).getByRole('button', { name: 'Send now' }));
  });
  expect(mock.intent).toHaveBeenLastCalledWith(
    'conversation-a',
    'conversation.queue.dispatch',
    { submission_id: 'submission-waiting', expected_queue_revision: '2' },
    '7',
  );
});

it('sends a stopped waiting message for exactly what its list showed, by its own button only (U113)', async () => {
  idleConversation();
  const stopped = (shown: string, now: string) => ({
    conversation_id: 'conversation-a',
    generation_id: '',
    items: [
      {
        ...waitingItem('And then this'),
        stopped: {
          reason: 'changed',
          kind: 'workspace',
          shown,
          changes: [{ folder: 'Garden', part: 'network', before: 'off', now }],
        },
      },
    ],
    has_more: false,
  });
  mock.waitingMessages.mockResolvedValue(stopped('as-listed', 'ask'));
  render(<Conversation onPanel={vi.fn()} />);
  const waiting = await screen.findByRole('region', {
    name: 'Waiting messages',
  });
  // It changed once more: refused, and the list shows how it is now.
  mock.waitingMessages.mockResolvedValue(stopped('as-it-is', 'on'));
  mock.intent.mockRejectedValueOnce({ code: 'resource_target_changed' });
  await act(async () => {
    fireEvent.click(within(waiting).getByRole('button', { name: 'Send now' }));
  });
  expect(mock.intent.mock.calls.map((call) => call[2].shown)).toEqual([
    'as-listed',
  ]);
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent(/^Your message wasn't sent, because/);
  expect(within(alert).queryByRole('button', { name: 'Send now' })).toBeNull();
  await within(waiting).findByText('on');
  await act(async () => {
    fireEvent.click(within(waiting).getByRole('button', { name: 'Send now' }));
  });
  expect(mock.intent.mock.lastCall![2].shown).toBe('as-it-is');
});

it('queues a file with the message it was sent with, and leaves the composer empty', async () => {
  activeConversation();
  const notes = {
    attachment_ref: 'conversation-a:00000000-0000-4000-8000-000000000001',
    name: 'notes.txt',
    mime_type: 'text/plain',
    size_bytes: 12,
    revision: '1',
  } as AttachmentView;
  mock.drafts.set('conversation-a', {
    text: 'Use these notes',
    attachments: [notes],
  });
  mock.intent.mockImplementation(
    async (target, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: target,
      submission_id: payload.steering_id,
      status: 'accepted',
    }),
  );
  mock.waitingMessages.mockResolvedValue({
    conversation_id: 'conversation-a',
    generation_id: '',
    items: [
      {
        ...waitingItem('Use these notes'),
        state: 'queued',
        attachments: [notes],
      },
    ],
    has_more: false,
  });
  render(<Conversation onPanel={vi.fn()} />);
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Queue message' })),
  );
  expect(mock.intent.mock.calls.at(-1)!.slice(1, 3)).toEqual([
    'conversation.steer',
    expect.objectContaining({
      text: 'Use these notes',
      attachment_refs: [notes.attachment_ref],
    }),
  ]);
  expect(mock.drafts.get('conversation-a')).toEqual({
    text: '',
    attachments: [],
  });
  // Its file waits with it, and nothing here takes it out.
  const files = await screen.findByRole(
    'list',
    { name: 'Files sent with this message' },
    { timeout: 2000 },
  );
  expect(files).toHaveTextContent('notes.txt');
  expect(within(files).queryByRole('button', { name: /^Remove/ })).toBeNull();
});

it('shows a message in one place: waiting, or in the chat once Row-Bot read it', async () => {
  activeConversation();
  // The list as it was read before Row-Bot took the message.
  mock.waitingMessages.mockResolvedValue({
    conversation_id: 'conversation-a',
    generation_id: '',
    items: [{ ...waitingItem('Make it blue'), state: 'queued' }],
    has_more: false,
  });
  const rendered = render(<Conversation onPanel={vi.fn()} />);
  expect(
    await screen.findByRole(
      'region',
      { name: 'Waiting messages' },
      { timeout: 2000 },
    ),
  ).toHaveTextContent('Make it blue');
  mock.state.projection = {
    ...mock.state.projection,
    rows: [
      ...mock.state.projection!.rows,
      {
        id: 'user:submission:submission-waiting',
        message_id: 'submission-waiting',
        role: 'user',
        mid_turn: true,
        blocks: [{ type: 'text', text: 'Make it blue' }],
      },
    ],
  } as unknown as Snapshot;
  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  expect(screen.queryByRole('region', { name: 'Waiting messages' })).toBeNull();
  expect(screen.getAllByText('Make it blue')).toHaveLength(1);
});

it('leaves no Check message once a send is accepted, though the chat was selected again meanwhile (B107)', async () => {
  const key = idleConversation();
  let accept!: () => void;
  mock.intent.mockImplementation(
    (_conversation, _type, payload, _revision, commandId) =>
      new Promise((resolve) => {
        accept = () =>
          resolve({
            command_id: commandId,
            conversation_id: 'conversation-a',
            submission_id: payload.submission_id,
            status: 'accepted',
          });
      }),
  );
  await act(async () => conversation());
  fireEvent.change(screen.getByRole('textbox', { name: 'Message' }), {
    target: { value: 'Hello there' },
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(commandReceipts.read(key)).not.toBeNull();
  // On its way, as every send is for a moment: there is nothing to check.
  expect(
    screen.queryByRole('button', { name: 'Check if it was sent' }),
  ).toBeNull();
  // The same chat is selected again while the send is on its way.
  mock.version += 1;
  await act(async () => accept());
  expect(commandReceipts.read(key)).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Check if it was sent' }),
  ).toBeNull();
});

it('clears Check message from a composer remounted mid-send once the send is accepted (B107)', async () => {
  const key = idleConversation();
  let accept!: () => void;
  mock.intent.mockImplementation(
    (_conversation, _type, payload, _revision, commandId) =>
      new Promise((resolve) => {
        accept = () =>
          resolve({
            command_id: commandId,
            conversation_id: 'conversation-a',
            submission_id: payload.submission_id,
            status: 'accepted',
          });
      }),
  );
  let first!: ReturnType<typeof conversation>;
  await act(async () => {
    first = conversation();
  });
  fireEvent.change(screen.getByRole('textbox', { name: 'Message' }), {
    target: { value: 'Hello there' },
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  // A phone-to-desktop switch mid-send mounts a new composer, which finds the
  // unconfirmed send and offers to check it.
  first.unmount();
  await act(async () => conversation());
  expect(
    screen.getByRole('button', { name: 'Check if it was sent' }),
  ).toBeEnabled();
  await act(async () => accept());
  expect(commandReceipts.read(key)).toBeNull();
  expect(
    screen.queryByRole('button', { name: 'Check if it was sent' }),
  ).toBeNull();
});

describe.each(['a wide', 'a compact'] as const)(
  'an unconfirmed action in %s composer',
  (width) => {
    beforeEach(() => {
      vi.stubGlobal(
        'ResizeObserver',
        class {
          callback: ResizeObserverCallback;
          constructor(callback: ResizeObserverCallback) {
            this.callback = callback;
          }
          observe(target: Element) {
            if (target.classList.contains('composer'))
              this.callback(
                [
                  {
                    contentRect: { width: width === 'a wide' ? 900 : 340 },
                  } as ResizeObserverEntry,
                ],
                this as unknown as ResizeObserver,
              );
          }
          disconnect() {}
        },
      );
    });
    afterEach(() => vi.unstubAllGlobals());

    it.each([
      [
        'submit',
        'Check if it was sent',
        "Row-Bot couldn't confirm whether your message was sent.",
        "Row-Bot still can't tell whether your message was sent.",
      ],
      [
        'steering',
        'Check if it’s waiting',
        "Row-Bot couldn't confirm whether your message is waiting.",
        "Row-Bot still can't tell whether your message is waiting.",
      ],
      [
        'resume',
        'Check if it resumed',
        "Row-Bot couldn't confirm whether Resume went through.",
        "Row-Bot still can't tell whether Resume went through.",
      ],
    ] as const)(
      'is said and checked in one place, the alert: %s',
      async (kind, label, unconfirmed, still) => {
        const key =
            kind === 'submit'
              ? idleConversation()
              : kind === 'steering'
                ? activeConversation()
                : interruptedConversation(),
          saved = {
            commandId: crypto.randomUUID(),
            steeringId: kind === 'resume' ? null : crypto.randomUUID(),
          };
        commandReceipts.reserve(key, saved);
        mock.receipt.mockResolvedValueOnce({
          command_id: saved.commandId,
          conversation_id: 'conversation-a',
          status: 'admitting',
        });
        await act(async () => conversation());
        const alert = screen.getByRole('alert');
        expect(alert).toHaveTextContent(unconfirmed);
        // One button, on phone and desktop; nothing to dismiss, since it is the only way on.
        expect(screen.getAllByRole('button', { name: label })).toHaveLength(1);
        expect(within(alert).getAllByRole('button')).toHaveLength(1);
        expect(
          screen.queryByRole('button', { name: 'Message actions' }),
        ).toBeNull();

        await act(async () => {
          fireEvent.click(within(alert).getByRole('button', { name: label }));
        });
        expect(screen.getByRole('alert')).toHaveTextContent(still);
        expect(commandReceipts.read(key)).toEqual(saved);
        expect(
          within(screen.getByRole('alert'))
            .getAllByRole('button')
            .map((button) => button.textContent),
        ).toEqual(['Check again', 'Stop checking']);

        mock.receipt.mockResolvedValueOnce({
          command_id: saved.commandId,
          conversation_id: 'conversation-a',
          status: 'accepted',
        });
        await act(async () => {
          fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
        });
        expect(screen.queryByRole('alert')).toBeNull();
        expect(commandReceipts.read(key)).toBeNull();
        expect(mock.intent).not.toHaveBeenCalled();
      },
    );
  },
);

it.each([
  ['an older record that never ends', { status: 'admitting' }],
  ['a check that fails', new TypeError('Failed to fetch')],
])('lets a chat stuck on a check send again: %s', async (_, answer) => {
  const key = idleConversation(),
    saved = {
      commandId: crypto.randomUUID(),
      steeringId: crypto.randomUUID(),
    };
  commandReceipts.reserve(key, saved);
  if (answer instanceof Error) mock.receipt.mockRejectedValue(answer);
  else
    mock.receipt.mockResolvedValue({
      command_id: saved.commandId,
      conversation_id: 'conversation-a',
      ...answer,
    });
  await act(async () => conversation());
  expect(screen.queryByRole('button', { name: 'Stop checking' })).toBeNull();
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it was sent' }),
    );
  });
  fireEvent.click(
    within(screen.getByRole('alert')).getByRole('button', {
      name: 'Stop checking',
    }),
  );
  // Asked first: until then the chat still waits.
  expect(commandReceipts.read(key)).toEqual(saved);
  await act(async () => {
    mock.open.mock.calls.at(-1)?.[0].onConfirm();
  });
  expect(screen.queryByRole('alert')).toBeNull();
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.intent).not.toHaveBeenCalled();

  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent.mock.calls[0][1]).toBe('conversation.submit');
  expect(mock.intent.mock.calls[0][4]).not.toBe(saved.commandId);
});

it('asks to check a send whose answer was lost, not to reconnect', async () => {
  idleConversation();
  mock.intent.mockRejectedValue(new TypeError('Failed to fetch'));
  await act(async () => conversation());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  const alert = screen.getByRole('alert');
  expect(alert).toHaveTextContent(
    "Row-Bot couldn't confirm whether your message was sent.",
  );
  expect(
    within(alert).getByRole('button', { name: 'Check if it was sent' }),
  ).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Reconnect' })).toBeNull();
});

it('drops a claim whose check reads a refusal instead of looping on Check (B107)', async () => {
  const key = idleConversation(),
    saved = { commandId: crypto.randomUUID(), steeringId: crypto.randomUUID() };
  commandReceipts.reserve(key, saved);
  mock.receipt.mockResolvedValue({
    command_id: saved.commandId,
    conversation_id: 'conversation-a',
    status: 'rejected',
    code: 'generation_active',
  });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it was sent' }),
    );
  });
  expect(mock.receipt).toHaveBeenCalledWith(saved.commandId);
  expect(mock.intent).not.toHaveBeenCalled();
  expect(commandReceipts.read(key)).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Row-Bot is still answering. Wait for it to finish, or stop it first.',
  );
  expect(
    screen.queryByRole('button', { name: 'Check if it was sent' }),
  ).toBeNull();
  expect(screen.queryByRole('button', { name: 'Stop checking' })).toBeNull();
});

function interruptedConversation() {
  idleConversation();
  mock.state.projection = {
    rows: [],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
    },
  } as unknown as Snapshot;
  return commandReceipts.scope(
    mock.state.handshake.instance_id,
    'conversation-a',
    'resume',
  );
}

it('offers interrupted recovery in the transcript with a cause and next steps, at any width', async () => {
  interruptedConversation();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(private callback: ResizeObserverCallback) {}
      observe(target: Element) {
        if (target.classList.contains('composer'))
          this.callback(
            [{ contentRect: { width: 480 } } as ResizeObserverEntry],
            this as unknown as ResizeObserver,
          );
      }
      disconnect() {}
    },
  );
  mock.intent.mockImplementation(
    async (_id, _type, _payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'conversation-a',
      status: 'accepted',
    }),
  );
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent('The response was interrupted');
  expect(
    within(log).getByRole('button', { name: 'Switch model' }),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Message actions' })).toBeNull();
  await userEvent
    .setup()
    .click(within(log).getByRole('button', { name: 'Resume' }));
  expect(mock.intent.mock.calls[0][1]).toBe('conversation.resume');
});

it('a sign-in that can no longer be used asks to reconnect instead of offering Resume (B351)', async () => {
  interruptedConversation();
  mock.state.activity = [
    {
      cursor: '5',
      event: {
        event_id: 'event-sign-in',
        type: 'generation.error',
        topic: 'conversation-a',
        conversation_id: 'conversation-a',
        projection_revision: '5',
        protocol_version: '1.0',
        server_epoch: 'epoch',
        source: 'runtime',
        source_epoch: 'epoch',
        source_stream_id: 'conversation-a',
        source_sequence_start: '5',
        source_sequence_end: '5',
        payload: { code: 'sign_in_required', provider: 'ChatGPT' },
      },
    },
  ] as unknown as typeof mock.state.activity;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent('Sign in to ChatGPT again');
  expect(log).not.toHaveTextContent('The response was interrupted');
  expect(within(log).queryByRole('button', { name: 'Resume' })).toBeNull();
  await userEvent
    .setup()
    .click(within(log).getByRole('button', { name: 'Sign in again' }));
  expect(mock.navigate).toHaveBeenLastCalledWith(
    '/settings/models?provider=fixture',
  );
});

it("an interrupted reply says the provider's own reason, such as a plan's limit", async () => {
  interruptedConversation();
  const words =
    'Claude is limiting requests right now. Wait a moment, then try again.';
  mock.state.activity = [
    {
      cursor: '5',
      event: {
        event_id: 'event-limit',
        type: 'generation.error',
        topic: 'conversation-a',
        conversation_id: 'conversation-a',
        projection_revision: '5',
        protocol_version: '1.0',
        server_epoch: 'epoch',
        source: 'runtime',
        source_epoch: 'epoch',
        source_stream_id: 'conversation-a',
        source_sequence_start: '5',
        source_sequence_end: '5',
        payload: { code: 'provider_unavailable', message: words },
      },
    },
  ] as unknown as typeof mock.state.activity;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent(words);
  expect(log).not.toHaveTextContent('Resume to continue where it stopped');
  expect(within(log).getByRole('button', { name: 'Resume' })).toBeVisible();
});

it('any failed reply says why, such as no credits left (I4)', async () => {
  interruptedConversation();
  const reason =
    'Out of credits — add credits with the provider, or switch to another model.';
  mock.state.activity = [
    {
      cursor: '5',
      event: {
        event_id: 'event-credits',
        type: 'generation.error',
        topic: 'conversation-a',
        conversation_id: 'conversation-a',
        projection_revision: '5',
        protocol_version: '1.0',
        server_epoch: 'epoch',
        source: 'runtime',
        source_epoch: 'epoch',
        source_stream_id: 'conversation-a',
        source_sequence_start: '5',
        source_sequence_end: '5',
        payload: { code: 'generation_failed', message: reason },
      },
    },
  ] as unknown as typeof mock.state.activity;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent(reason);
  expect(log).not.toHaveTextContent('Resume to continue where it stopped');
  // A screen reader hears that it stopped, then why.
  expect(
    screen.getByText(`The response was interrupted. ${reason}`, {
      exact: true,
    }),
  ).toBeInTheDocument();
});

it('after a reload the interrupted reply still says why it stopped', async () => {
  interruptedConversation();
  const reason =
    'Cerebras rejected the chat request (HTTP 400): the template refused it.';
  mock.state.projection = {
    rows: [],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
      failure_reason: reason,
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  expect(screen.getByRole('log', { name: 'Conversation' })).toHaveTextContent(
    reason,
  );
});

it('a reply Claude took back offers the question again, never Resume', async () => {
  interruptedConversation();
  const reason =
    'Claude stopped this reply under its usage rules and took it back. You can put it differently, or choose another model. Your next messages here go to the model without this question.';
  mock.state.projection = {
    rows: [
      {
        id: 'user:submission:asked',
        message_id: 'asked',
        role: 'user',
        blocks: [{ type: 'text', text: 'Why are there tides?' }],
      },
      {
        id: 'assistant:checkpoint:back',
        message_id: 'back',
        role: 'assistant',
        blocks: [{ type: 'text', text: '⏹️ *[Taken back]*' }],
      },
    ],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
      failure_reason: reason,
      withdrawn: true,
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(within(log).getByText('Taken back')).toBeVisible();
  expect(log).toHaveTextContent(reason);
  expect(log).not.toHaveTextContent('The response was interrupted');
  expect(within(log).queryByRole('button', { name: 'Resume' })).toBeNull();
  expect(
    within(log).getByRole('button', { name: 'Switch model' }),
  ).toBeVisible();
  expect(within(log).getByRole('button', { name: 'Try again' })).toBeVisible();
  fireEvent.click(within(log).getByRole('button', { name: 'Edit question' }));
  expect(
    await within(log).findByDisplayValue('Why are there tides?'),
  ).toBeVisible();
});

it('a reply that broke off keeps its words in the chat, with the notice under them (U125)', async () => {
  interruptedConversation();
  const reason = 'Somewhere stopped this reply with an error.';
  mock.state.projection = {
    rows: [
      {
        id: 'user:submission:asked',
        message_id: 'asked',
        role: 'user',
        blocks: [{ type: 'text', text: 'Why are there tides?' }],
      },
      {
        id: 'assistant:checkpoint:cut',
        message_id: 'cut',
        role: 'assistant',
        blocks: [
          {
            type: 'text',
            text: 'Tides rise because the moon pulls\n\n⏹️ *[Cut off]*',
          },
        ],
      },
    ],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
      failure_reason: reason,
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  const words = within(log).getByText('Tides rise because the moon pulls');
  expect(words).toBeVisible();
  expect(within(log).getByText('Cut off')).toBeVisible();
  expect(log).not.toHaveTextContent('[Cut off]');
  const notice = within(log).getByText('The response was interrupted');
  expect(
    words.compareDocumentPosition(notice) & Node.DOCUMENT_POSITION_FOLLOWING,
  ).toBeTruthy();
  expect(log).toHaveTextContent(reason);
  expect(within(log).getByRole('button', { name: 'Resume' })).toBeVisible();
});

it('after a reload a signed-out model asks for the sign-in again, never Resume', async () => {
  interruptedConversation();
  mock.state.projection = {
    rows: [],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
      failure_reason: 'Sign in to ChatGPT again.',
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent('Sign in to ChatGPT again');
  expect(log).toHaveTextContent('then send your message again.');
  expect(
    within(log).getByRole('button', { name: 'Sign in again' }),
  ).toBeVisible();
  expect(within(log).queryByRole('button', { name: 'Resume' })).toBeNull();
});

const signedOutRun = {
  id: 'user:submission:run-1',
  message_id: 'run-1',
  role: 'user',
  note: 'continuation',
  blocks: [{ id: 'b', type: 'markdown', text: 'Scheduled run' }],
  run_failure: "The run didn't finish: ChatGPT isn't signed in.",
  tool_call_ids: [],
  tool_call_id: '',
};

it("an earlier run that failed keeps its reason when the person's own message needs the sign-in", async () => {
  interruptedConversation();
  mock.state.projection = {
    rows: [
      signedOutRun,
      {
        id: 'user:submission:message-1',
        message_id: 'message-1',
        role: 'user',
        blocks: [{ id: 'c', type: 'markdown', text: 'And now?' }],
        tool_call_ids: [],
        tool_call_id: '',
      },
    ],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
      failure_reason: 'Sign in to ChatGPT again.',
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent("ChatGPT isn't signed in.");
  expect(log).toHaveTextContent('then send your message again.');
});

it('a workflow whose model is signed out says why once, and asks to run it again', async () => {
  interruptedConversation();
  mock.state.projection = {
    rows: [signedOutRun],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
      failure_reason: 'Sign in to ChatGPT again.',
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent("The run didn't finish");
  expect(log).not.toHaveTextContent("ChatGPT isn't signed in.");
  expect(log).toHaveTextContent('then run the workflow again.');
  expect(log).not.toHaveTextContent('send your message');
});

it('a workflow run that tries again by itself says only that', async () => {
  interruptedConversation();
  mock.state.projection = {
    rows: [
      {
        id: 'user:submission:run-1',
        message_id: 'run-1',
        role: 'user',
        note: 'continuation',
        blocks: [{ id: 'b', type: 'markdown', text: 'Scheduled run' }],
        run_retry: 'Trying again in 30 seconds: The provider is busy.',
        tool_call_ids: [],
        tool_call_id: '',
      },
    ],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
      failure_reason: 'The provider is busy.',
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(within(log).getByText('Trying again in 30 seconds')).toBeVisible();
  expect(log).not.toHaveTextContent('interrupted');
  expect(within(log).queryByRole('button', { name: 'Resume' })).toBeNull();
});

it('used-up free messages say when they come back and offer the next steps, not an error', async () => {
  interruptedConversation();
  mock.state.projection = {
    rows: [],
    generation: {
      generation_id: 'interrupted-run',
      quiesced: true,
      can_stop: false,
      status: 'interrupted',
      failure_reason:
        "Today's free messages are used up. They come back at 01:00.",
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent('Today’s free messages are used up');
  expect(log).toHaveTextContent('They come back at 01:00.');
  expect(log).not.toHaveTextContent('The response was interrupted');
  const user = userEvent.setup();
  await user.click(within(log).getByRole('button', { name: 'Add credits' }));
  expect(mock.openExternal).toHaveBeenCalledWith(
    'https://openrouter.ai/settings/credits',
  );
  await user.click(
    within(log).getByRole('button', { name: 'Sign in with a plan' }),
  );
  expect(mock.navigate).toHaveBeenLastCalledWith('/settings/models');
});

it('Claude signed the person out: says so in U11’s words, with Sign in again', async () => {
  interruptedConversation();
  mock.state.activity = [
    {
      cursor: '5',
      event: {
        event_id: 'event-claude-sign-in',
        type: 'generation.error',
        topic: 'conversation-a',
        conversation_id: 'conversation-a',
        projection_revision: '5',
        protocol_version: '1.0',
        server_epoch: 'epoch',
        source: 'runtime',
        source_epoch: 'epoch',
        source_stream_id: 'conversation-a',
        source_sequence_start: '5',
        source_sequence_end: '5',
        payload: { code: 'sign_in_required', provider: 'Claude' },
      },
    },
  ] as unknown as typeof mock.state.activity;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent(
    'Claude signed you outSign in again to keep using your plan.',
  );
  expect(within(log).queryByRole('button', { name: 'Resume' })).toBeNull();
  await userEvent
    .setup()
    .click(within(log).getByRole('button', { name: 'Sign in again' }));
  expect(mock.navigate).toHaveBeenLastCalledWith(
    '/settings/models?provider=fixture',
  );
});

it('says when a stop left the last message unanswered and offers to send it again', async () => {
  idleConversation();
  mock.state.projection = {
    rows: [
      {
        id: 'user:guidance',
        message_id: 'guidance',
        role: 'user',
        blocks: [{ type: 'text', text: 'Keep it under five paragraphs.' }],
      },
    ],
    generation: {
      generation_id: 'stopped-run',
      quiesced: true,
      can_stop: false,
      status: 'stopped',
    },
  } as unknown as Snapshot;
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  expect(log).toHaveTextContent('Stopped before a reply');
  expect(within(log).getByRole('button', { name: 'Send again' })).toBeVisible();
});

it('waits for a model change that is still saving, then sends with it (B109)', async () => {
  idleConversation();
  const other = { provider_id: 'fixture', model_ref: 'fixture/other' };
  let saved!: () => void;
  mock.controlsSettled.mockImplementation(
    () =>
      new Promise<void>((resolve) => {
        saved = () => {
          // What the save wrote back: the new model and a newer revision.
          mock.state.conversation = {
            ...mock.state.conversation!,
            revision: '2',
          };
          mock.state.workspace = {
            ...mock.state.workspace!,
            revision: '2',
            controls: {
              ...mock.state.workspace!.controls,
              model_selection: other,
            },
          } as ConversationWorkspace;
          resolve();
        };
      }),
  );
  mock.intent.mockImplementation(
    async (_conversation, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'conversation-a',
      submission_id: payload.submission_id,
      status: 'accepted',
    }),
  );
  await act(async () => conversation());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.intent).not.toHaveBeenCalled();
  await act(async () => saved());
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.submit',
    expect.objectContaining({
      text: 'Original queued draft',
      model_selection: other,
    }),
    '2',
    expect.any(String),
    { onReceipt: expect.any(Function) },
  );
});

it('keeps only what was typed after sending once the message is accepted', async () => {
  // Found live: a follow-up typed while the send was confirmed joined the sent
  // text, and the whole of it stayed in the composer to be sent again.
  idleConversation();
  let accept!: () => void;
  mock.intent.mockImplementation(
    (_conversation, _type, payload, _revision, commandId) =>
      new Promise((resolve) => {
        accept = () =>
          resolve({
            command_id: commandId,
            conversation_id: 'conversation-a',
            submission_id: payload.submission_id,
            status: 'accepted',
          });
      }),
  );
  await act(async () => conversation());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.intent).toHaveBeenCalledTimes(1);
  fireEvent.change(screen.getByRole('textbox', { name: 'Message' }), {
    target: { value: 'Original queued draft Which one is the oldest?' },
  });
  await act(async () => accept());
  expect(mock.drafts.get('conversation-a')?.text).toBe(
    'Which one is the oldest?',
  );
});

function acceptSubmits() {
  mock.intent.mockImplementation(
    async (_conversation, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'conversation-a',
      submission_id: payload.submission_id,
      status: 'accepted',
    }),
  );
}

it('a press on Send leaves the message field focused, and one click sends once', async () => {
  // Found on a phone: the press took focus from the field, the keyboard
  // closed and the composer moved before the click landed, so it missed.
  idleConversation();
  acceptSubmits();
  await act(async () => conversation());
  const field = screen.getByRole('textbox', { name: 'Message' });
  const send = screen.getByRole('button', { name: 'Send' });
  field.focus();
  expect(fireEvent.pointerDown(send, { button: 0 })).toBe(false);
  expect(fireEvent.mouseDown(send, { button: 0 })).toBe(false);
  expect(field).toHaveFocus();
  fireEvent.pointerUp(send, { button: 0 });
  fireEvent.mouseUp(send, { button: 0 });
  await act(async () => {
    fireEvent.click(send);
  });
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.submit',
    expect.objectContaining({ text: 'Original queued draft' }),
    '1',
    expect.any(String),
    { onReceipt: expect.any(Function) },
  );
  // The keyboard stays up for the next message, as after Enter.
  expect(field).toHaveFocus();
});

it('a tap on Send in a new chat sends what was typed and never adds a suggested prompt', async () => {
  idleConversation();
  acceptSubmits();
  const user = userEvent.setup();
  await act(async () => conversation());
  expect(
    within(screen.getByRole('group', { name: 'Example prompts' })).getAllByRole(
      'button',
    ),
  ).toHaveLength(4);
  const field = screen.getByRole('textbox', { name: 'Message' });
  field.focus();
  const keyboardClosed = vi.fn();
  field.addEventListener('blur', keyboardClosed);
  await user.click(screen.getByRole('button', { name: 'Send' }));
  expect(keyboardClosed).not.toHaveBeenCalled();
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent.mock.calls[0][2]).toMatchObject({
    text: 'Original queued draft',
  });
  expect(mock.setDraft).not.toHaveBeenCalledWith(
    'conversation-a',
    expect.objectContaining({ text: expect.stringContaining('\n\n') }),
  );
});

it('takes what was sent out of the composer as soon as Row-Bot has it, before the chat refreshes', async () => {
  // Found live: an instant reply showed while the sent text still waited in
  // the composer, because it left only once the chat had refreshed after it.
  idleConversation();
  let refreshed!: () => void;
  mock.intent.mockImplementation(
    (_conversation, _type, payload, _revision, commandId, options) => {
      const receipt = {
        command_id: commandId,
        conversation_id: 'conversation-a',
        submission_id: payload.submission_id,
        status: 'accepted',
      };
      options?.onReceipt?.(receipt);
      return new Promise((resolve) => {
        refreshed = () => resolve(receipt);
      });
    },
  );
  await act(async () => conversation());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('');
  await act(async () => refreshed());
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('');
});

it('takes the sent text out of the composer with its bubble, and says it is still sending only after a while', async () => {
  // Launch clips, 14 Dec: while a busy local model took 2.4 s to accept a
  // send, the text sat both in an "Awaiting confirmation" bubble and in the
  // composer, which read as a stuck or doubled send.
  idleConversation();
  mock.intent.mockImplementation(() => new Promise(() => {}));
  await act(async () => conversation());
  vi.useFakeTimers();
  try {
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    });
    const bubble = screen.getByRole('article', {
      name: 'You message, sending',
    });
    expect(bubble).toHaveTextContent('Original queued draft');
    expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('');
    expect(within(bubble).queryByText('Sending…')).toBeNull();
    await act(async () => {
      vi.advanceTimersByTime(3000);
    });
    expect(within(bubble).getByText('Sending…')).toBeVisible();
  } finally {
    vi.useRealTimers();
  }
});

it('says a send it could not confirm is not confirmed yet, its text back in the composer', async () => {
  idleConversation();
  mock.intent.mockImplementation(() => {
    throw new TypeError('lost response');
  });
  await act(async () => conversation());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  const bubble = screen.getByRole('article', { name: 'You message, sending' });
  expect(within(bubble).getByText('Not confirmed yet')).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue(
    'Original queued draft',
  );
});

it('puts a refused send back in the composer, ahead of what was typed since', async () => {
  idleConversation();
  let refuse!: () => void;
  mock.intent.mockImplementation(
    () =>
      new Promise((_resolve, reject) => {
        refuse = () => reject({ code: 'queue_pending', status: 409 });
      }),
  );
  await act(async () => conversation());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveValue('');
  await act(async () => {
    mock.setDraft('conversation-a', { text: 'and one more', attachments: [] });
  });
  await act(async () => refuse());
  expect(mock.drafts.get('conversation-a')?.text).toBe(
    'Original queued draft\n\nand one more',
  );
  expect(screen.getByRole('alert')).toBeVisible();
});

it.each([
  'message_behind_chat',
  'message_behind_resource',
  'message_chat_changed',
  'message_resource_gone',
  'resource_target_changed',
  // As the server says them, should one come through.
  'revision_conflict',
  'resource_revision_conflict',
])(
  'keeps a message that stayed unsent (%s) and says so (U21, U113)',
  async (code) => {
    idleConversation();
    mock.intent.mockRejectedValue({ code });
    await act(async () => conversation());
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    });
    expect(mock.drafts.get('conversation-a')?.text).toBe(
      'Original queued draft',
    );
    expect(screen.getByRole('alert')).toHaveTextContent(
      /^Your message wasn't sent, because .*send it again/,
    );
    expect(screen.getByRole('alert')).not.toHaveTextContent(/Load it again/);
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled();
  },
);

it('sends a message Entered while the chat is still opening once it has opened, never dropping it (R2)', async () => {
  idleConversation();
  const opened = mock.state.workspace;
  // Still opening: the chat's controls have not been read yet.
  mock.state.workspace = null;
  mock.state.loadingConversation = true;
  mock.intent.mockImplementation(
    async (_conversation, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'conversation-a',
      submission_id: payload.submission_id,
      status: 'accepted',
    }),
  );
  let view!: ReturnType<typeof conversation>;
  await act(async () => {
    view = conversation();
  });
  const box = screen.getByRole('textbox', { name: 'Message' });
  await act(async () => {
    fireEvent.keyDown(box, { key: 'Enter' });
  });
  expect(mock.intent).not.toHaveBeenCalled();
  mock.state.workspace = opened;
  mock.state.loadingConversation = false;
  await act(async () => {
    view.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.submit',
    expect.objectContaining({ text: 'Original queued draft' }),
    expect.any(String),
    expect.any(String),
    { onReceipt: expect.any(Function) },
  );
  // Opening again later never sends it a second time.
  await act(async () => {
    view.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(mock.intent).toHaveBeenCalledTimes(1);
});

it.each([
  // What was pressed goes; what is typed after it is the next message's.
  ['typed on', 'Original queued draft, and more', ', and more', 1],
  ['changed', 'Another draft', 'Another draft', 0],
])(
  'a message Entered while the chat was opening, then %s (R2, U170)',
  async (_how, now, left, sent) => {
    idleConversation();
    const opened = mock.state.workspace;
    mock.state.workspace = null;
    mock.state.loadingConversation = true;
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    const box = screen.getByRole('textbox', { name: 'Message' });
    await act(async () => {
      fireEvent.keyDown(box, { key: 'Enter' });
    });
    acceptSubmits();
    fireEvent.change(box, { target: { value: now } });
    mock.state.workspace = opened;
    mock.state.loadingConversation = false;
    await act(async () => {
      view.rerender(<Conversation onPanel={vi.fn()} />);
    });
    expect(mock.intent.mock.calls.map(([, , { text }]) => text)).toEqual(
      sent ? ['Original queued draft'] : [],
    );
    expect(mock.drafts.get('conversation-a')?.text).toBe(left);
  },
);

it('sends the files again with Send again, not their names as text (B136)', async () => {
  idleConversation();
  mock.download.mockResolvedValue(new Blob(['notes'], { type: 'text/plain' }));
  vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:attachment');
  vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
  mock.state.projection = {
    rows: [
      {
        id: 'user:with-file',
        message_id: 'with-file',
        role: 'user',
        blocks: [
          { type: 'text', text: 'Summarise this file' },
          {
            id: 'attachment:one',
            type: 'attachment',
            attachment_ref: 'conversation-a:attachment-one',
            name: 'notes.txt',
            mime_type: 'application/octet-stream',
            size_bytes: 12,
            revision: 'rev-1',
          },
        ],
      },
    ],
    generation: {
      generation_id: 'stopped-run',
      quiesced: true,
      can_stop: false,
      status: 'stopped',
    },
  } as unknown as Snapshot;
  mock.intent.mockImplementation(
    async (_conversation, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'conversation-a',
      submission_id: payload.submission_id,
      status: 'accepted',
    }),
  );
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  await act(async () => {
    fireEvent.click(within(log).getByRole('button', { name: 'Send again' }));
  });
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.submit',
    expect.objectContaining({
      text: 'Summarise this file',
      attachment_refs: ['conversation-a:attachment-one'],
      // Run again in place: the server sets the last turn aside, never a second copy of the message.
      retry: true,
    }),
    '1',
    expect.any(String),
    { onReceipt: expect.any(Function) },
  );
});

it('shows welcome examples without a request and fills the composer with one instead of sending (U17)', async () => {
  idleConversation();
  mock.drafts.set('conversation-a', { text: '', attachments: [] });
  await act(async () => conversation());
  expect(mock.intent).not.toHaveBeenCalled();
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', {
        name: 'Plan a weekly brief',
      }),
    );
  });
  expect(mock.open).not.toHaveBeenCalled();
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-a')?.text).toBe(
    'Set up a weekly research briefing, switched off until I check it',
  );
});

it('creates a conversation and submits a Home example through one user action', async () => {
  idleConversation();
  mock.state.selectedConversationId = null;
  mock.state.conversation = null;
  mock.state.workspace!.conversation_id = 'first-chat';
  mock.state.workspace!.revision = '1';
  mock.intent.mockImplementation(
    async (_conversation, type, payload, _revision, commandId) =>
      type === 'conversation.create'
        ? {
            command_id: commandId,
            conversation_id: 'first-chat',
            status: 'completed',
          }
        : {
            command_id: commandId,
            conversation_id: 'first-chat',
            submission_id: payload.submission_id,
            status: 'accepted',
          },
  );
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  expect(mock.intent).not.toHaveBeenCalled();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'New chat with example' }),
    ),
  );
  await act(async () => rendered.rerender(<Conversation onPanel={vi.fn()} />));
  await waitFor(() => expect(mock.intent).toHaveBeenCalledTimes(2));
  expect(mock.intent.mock.calls[0][1]).toBe('conversation.create');
  expect(mock.intent.mock.calls[1][1]).toBe('conversation.submit');
  expect(mock.intent.mock.calls[1][2]).toMatchObject({
    text: 'What do you remember about my current projects?',
    attachment_refs: [],
    write_targets: [],
  });
  expect(mock.drafts.get('first-chat')?.text).toBe('');
});

it('keeps what was typed while New chat is on its way out of the open chat and moves it to the new one, with Enter (F17, U170)', async () => {
  idleConversation();
  mock.drafts.set('conversation-a', { text: 'Old draft', attachments: [] });
  let finish!: () => void;
  mock.intent.mockImplementation(
    (_target, type, _payload, _revision, commandId) =>
      type === 'conversation.create'
        ? new Promise((resolve) => {
            finish = () =>
              resolve({
                command_id: commandId,
                conversation_id: 'made-1',
                status: 'completed',
              });
          })
        : Promise.resolve({ command_id: commandId, status: 'accepted' }),
  );
  let view!: ReturnType<typeof conversation>;
  await act(async () => {
    view = conversation();
  });
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'New chat' })),
  );
  const box = screen.getByRole('textbox', { name: 'Message' });
  fireEvent.change(box, { target: { value: 'Book the dentist' } });
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
  // Nothing is sent into the chat that was open.
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent.mock.calls[0][1]).toBe('conversation.create');
  await act(async () => finish());
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');
  expect(mock.drafts.get('conversation-a')?.text).toBe('Old draft');
  expect(mock.drafts.get('made-1')?.text).toBe('Book the dentist');
  // It goes in the new chat once that has been read.
  mock.state.workspace = {
    ...mock.state.workspace!,
    conversation_id: 'made-1',
  };
  await act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
  expect(mock.intent.mock.calls.slice(1)).toEqual([
    [
      'made-1',
      'conversation.submit',
      expect.objectContaining({ text: 'Book the dentist' }),
      expect.any(String),
      expect.any(String),
      expect.anything(),
    ],
  ]);
});

it.each([
  ['takes the focus as soon as it shows', () => {}, true],
  [
    'still takes the focus from someone who already types',
    () => fireEvent.keyDown(document.body, { key: 'B' }),
    true,
  ],
  [
    'leaves the focus to someone who already pressed something in it',
    () => fireEvent.pointerDown(document.body),
    false,
  ],
  [
    'leaves the focus to someone who already moved on with Tab',
    () => fireEvent.keyDown(document.body, { key: 'Tab' }),
    false,
  ],
] as const)(
  'a new chat’s message field %s',
  async (_name, meanwhile, takes) => {
    idleConversation();
    mock.intent.mockImplementation(
      async (_target, _type, _payload, _revision, commandId) => ({
        command_id: commandId,
        conversation_id: 'made-1',
        status: 'completed',
      }),
    );
    mock.selectConversation.mockResolvedValue(undefined);
    let rendered!: ReturnType<typeof conversation>;
    await act(async () => {
      rendered = conversation();
    });
    await act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'New chat' })),
    );
    expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');
    await act(async () => meanwhile());
    // It shows only now, and its own answer isn't here yet.
    mock.state.selectedConversationId = 'made-1';
    mock.state.conversation = null;
    mock.state.loadingConversation = true;
    await act(async () =>
      rendered.rerender(<Conversation onPanel={vi.fn()} />),
    );
    const field = screen.getByRole('textbox', { name: 'Message' });
    if (takes) expect(field).toHaveFocus();
    else expect(field).not.toHaveFocus();
  },
);

it('leaves a draft the open chat read back from the server in that chat when New chat opens another', async () => {
  idleConversation();
  let finish!: () => void;
  mock.intent.mockImplementation(
    (_target, type, _payload, _revision, commandId) =>
      type === 'conversation.create'
        ? new Promise((resolve) => {
            finish = () =>
              resolve({
                command_id: commandId,
                conversation_id: 'made-1',
                status: 'completed',
              });
          })
        : Promise.resolve({ command_id: commandId, status: 'accepted' }),
  );
  await act(async () => conversation());
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'New chat' })),
  );
  // After a page load the open chat's saved draft arrives from the server
  // while the new chat is on its way: nobody typed it here.
  mock.drafts.set('conversation-a', {
    text: 'Folder registration draft',
    attachments: [],
  });
  await act(async () => finish());

  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');
  expect(mock.drafts.get('made-1')?.text ?? '').toBe('');
  expect(mock.drafts.get('conversation-a')?.text).toBe(
    'Folder registration draft',
  );
  expect(mock.setDraft).not.toHaveBeenCalledWith(
    'conversation-a',
    expect.anything(),
  );
});

it('opens the chat New chat made and nobody used instead of making another', async () => {
  idleConversation();
  mock.state.selectedConversationId = null;
  mock.state.conversation = null;
  const listed = (id: string, title: string, updated_at = '2026-10-08') =>
    ({
      id,
      title,
      revision: '0',
      pinned: false,
      updated_at,
    }) as ConversationRow;
  let made = 0;
  mock.intent.mockImplementation(
    async (_target, _type, _payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: `made-${++made}`,
      status: 'completed',
    }),
  );
  const newChat = () =>
    act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'New chat' })),
    );
  await act(async () => conversation());
  await newChat();
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');
  // An empty chat from before (it may hold a draft saved elsewhere) is left alone.
  mock.state.conversations = [
    listed('used', 'Trip plans'),
    listed('made-1', 'New conversation', '2026-10-01'),
    listed('from-before', 'New conversation', '2026-10-07'),
  ];

  await newChat();
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.selectConversation).toHaveBeenLastCalledWith('made-1');
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-1');

  // A draft, or a first message, makes it used: New chat makes another.
  mock.drafts.set('made-1', { text: 'Half a thought', attachments: [] });
  await newChat();
  expect(mock.intent).toHaveBeenCalledTimes(2);
  expect(mock.intent.mock.calls[1][1]).toBe('conversation.create');
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-2');
  mock.state.conversations = [
    listed('made-1', 'Half a thought'),
    listed('made-2', 'New conversation'),
  ];
  mock.state.selectedConversationId = 'made-2';
  mock.state.projection = {
    rows: [row('made-2-first', 'user', 'Hello')],
  } as unknown as Snapshot;
  await newChat();
  expect(mock.intent).toHaveBeenCalledTimes(3);
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-3');
});

it('New chat never reopens an unused chat that was moved into a project (5.6)', async () => {
  idleConversation();
  mock.state.selectedConversationId = null;
  mock.state.conversation = null;
  let made = 0;
  mock.intent.mockImplementation(
    async (_target, _type, _payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: `made-${++made}`,
      status: 'completed',
    }),
  );
  const newChat = () =>
    act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'New chat' })),
    );
  await act(async () => conversation());
  await newChat();
  mock.state.conversations = [
    {
      id: 'made-1',
      title: 'New conversation',
      revision: '1',
      pinned: false,
      updated_at: '2026-12-22',
      project_id: 'p-writing',
    } as ConversationRow,
  ];

  await newChat();
  expect(mock.intent).toHaveBeenCalledTimes(2);
  expect(mock.intent.mock.calls[1][1]).toBe('conversation.create');
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/made-2');
});

it('opens Find with Ctrl or Cmd+F, so the words meant for it never reach the composer', async () => {
  idleConversation();
  mock.drafts.set('conversation-a', { text: '', attachments: [] });
  await act(async () => conversation());
  const composer = screen.getByRole('textbox', { name: 'Message' });
  composer.focus();
  expect(fireEvent.keyDown(composer, { key: 'f', ctrlKey: true })).toBe(false);
  expect(mock.open).toHaveBeenCalledWith(
    expect.objectContaining({ title: 'Find in conversation' }),
  );
  expect(fireEvent.keyDown(document.body, { key: 'F', metaKey: true })).toBe(
    false,
  );
  expect(mock.open).toHaveBeenCalledTimes(2);

  // Another text field (a panel's editor) or a dialog keeps its own Ctrl+F.
  const editor = document.createElement('textarea');
  const dialog = document.createElement('div');
  dialog.setAttribute('role', 'dialog');
  dialog.tabIndex = -1;
  document.body.append(editor, dialog);
  expect(fireEvent.keyDown(editor, { key: 'f', ctrlKey: true })).toBe(true);
  expect(fireEvent.keyDown(dialog, { key: 'f', ctrlKey: true })).toBe(true);
  editor.remove();
  dialog.remove();
  expect(mock.open).toHaveBeenCalledTimes(2);
  expect(composer).toHaveValue('');
  expect(mock.intent).not.toHaveBeenCalled();
});

it('starts a chat with a draft that waits in the composer and is never sent', async () => {
  idleConversation();
  mock.state.selectedConversationId = null;
  mock.state.conversation = null;
  mock.state.workspace!.conversation_id = 'first-chat';
  mock.intent.mockImplementation(
    async (_target, _type, _payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'first-chat',
      status: 'completed',
    }),
  );
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'New chat with a draft' }),
    ),
  );
  await act(async () => rendered.rerender(<Conversation onPanel={vi.fn()} />));
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent.mock.calls[0][1]).toBe('conversation.create');
  expect(mock.drafts.get('first-chat')?.text).toBe('Create a design: ');
});

it('keeps a Home example as a local draft until a model becomes ready', async () => {
  idleConversation();
  mock.state.selectedConversationId = null;
  mock.state.conversation = null;
  mock.state.workspace!.conversation_id = 'first-chat';
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  mock.intent.mockImplementation(
    async (_target, type, payload, _revision, commandId) =>
      type === 'conversation.create'
        ? {
            command_id: commandId,
            conversation_id: 'first-chat',
            status: 'completed',
          }
        : {
            command_id: commandId,
            conversation_id: 'first-chat',
            submission_id: payload.submission_id,
            status: 'accepted',
          },
  );
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'New chat with example' }),
    ),
  );
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.drafts.get('first-chat')?.text).toBe(
    'What do you remember about my current projects?',
  );
  mock.state.workspace!.actions = [{ action: 'send', ready: true }];
  await act(async () => rendered.rerender(<Conversation onPanel={vi.fn()} />));
  await waitFor(() => expect(mock.intent).toHaveBeenCalledTimes(2));
  expect(mock.intent.mock.calls[1][1]).toBe('conversation.submit');
});

it('sends to the selected workspace from one click with the target fixed in the command', async () => {
  idleConversation();
  mock.state.workspace!.resources = [
    {
      resource_ref: 'conversation-a:binding',
      conversation_revision: '1',
      binding: {
        binding_id: 'binding',
        kind: 'workspace',
        resource_id: 'workspace',
        role: 'primary',
        revision: '2',
      },
      title: 'Project',
      resource_revision: '3',
      available: true,
    },
  ];
  mock.drafts.set('conversation-a', {
    text: 'Update the summary',
    attachments: [],
  });
  mock.intent.mockImplementation(
    async (_conversation, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'conversation-a',
      submission_id: payload.submission_id,
      status: 'accepted',
    }),
  );
  await act(async () => conversation());
  await act(async () =>
    fireEvent.keyDown(screen.getByRole('button', { name: 'Folder target' }), {
      key: 'Enter',
    }),
  );
  fireEvent.click(
    within(screen.getByRole('menu')).getByRole('menuitem', { name: 'Project' }),
  );
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.open).not.toHaveBeenCalled();
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent.mock.calls[0][2]).toMatchObject({
    text: 'Update the summary',
    write_targets: [
      {
        kind: 'workspace',
        binding_id: 'binding',
        resource_id: 'workspace',
        binding_revision: '2',
        resource_revision: '3',
      },
    ],
  });
});

it.each([
  ['with the version the person’s own edit just made', 'here', '4'],
  ['as it was shown when the folder now writes elsewhere', 'elsewhere', '3'],
])('sends %s (U113)', async (_how, scope, version) => {
  idleConversation();
  const resource = {
    binding: {
      binding_id: 'binding',
      kind: 'workspace',
      resource_id: 'workspace',
      role: 'primary',
      revision: '2',
    },
    title: 'Project',
    available: true,
  };
  mock.state.workspace!.resources = [
    { ...resource, resource_revision: '3', write_scope: 'here' },
  ] as never;
  mock.drafts.set('conversation-a', { text: 'Now this', attachments: [] });
  let saved!: () => void;
  mock.controlsSettled.mockImplementationOnce(
    () =>
      new Promise<void>((resolve) => {
        saved = () => {
          mock.state.workspace = {
            ...mock.state.workspace!,
            resources: [
              { ...resource, resource_revision: '4', write_scope: scope },
            ],
          } as never;
          resolve();
        };
      }),
  );
  mock.intent.mockImplementation(
    async (_conversation, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'conversation-a',
      submission_id: payload.submission_id,
      status: 'accepted',
    }),
  );
  await act(async () => conversation());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.intent).not.toHaveBeenCalled();
  await act(async () => saved());
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent.mock.calls[0][2]).toMatchObject({
    write_targets: [{ binding_id: 'binding', resource_revision: version }],
  });
});

it('names the composer and explains why sending is unavailable', async () => {
  idleConversation();
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  mock.drafts.set('conversation-a', {
    text: 'Keep this draft',
    attachments: [],
  });
  await act(async () => conversation());
  const composer = screen.getByRole('form', { name: 'Message composer' });
  const reason = screen.getByText(/choose a model to send/i);
  expect(composer).toContainElement(reason);
  expect(
    screen.getByRole('textbox', { name: 'Message' }),
  ).toHaveAccessibleDescription(new RegExp(`^${reason.textContent ?? ''}`));
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
});

it('changes the model through the compact composer menu and preserves the current draft', async () => {
  idleConversation();
  mock.state.handshake.models = [
    {
      provider_id: 'fixture',
      model_ref: 'fixture/model',
      label: 'Current model',
      available: true,
    },
    {
      provider_id: 'other',
      model_ref: 'other::chosen',
      label: 'Chosen model',
      available: true,
    },
  ];
  mock.intent.mockResolvedValue({ status: 'completed' });
  mock.drafts.set('conversation-a', { text: 'Keep my draft', attachments: [] });
  await act(async () => conversation());
  expect(screen.queryByRole('combobox', { name: 'Model' })).toBeNull();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Model' })),
  );
  const picker = screen.getByRole('dialog', { name: 'Choose a model' });
  expect(
    within(picker).getByRole('combobox', { name: 'Search models' }),
  ).toHaveFocus();
  await act(async () =>
    fireEvent.click(
      within(picker).getByRole('option', { name: 'Chosen model' }),
    ),
  );
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.controls',
    {
      model_selection: { provider_id: 'other', model_ref: 'other::chosen' },
      runtime_mode: 'chat_only',
      profile_id: '',
      approval_mode: 'approve',
    },
    '1',
  );
  expect(mock.drafts.get('conversation-a')?.text).toBe('Keep my draft');
});

it('shows a failed compact approval save in the conversation without changing its draft', async () => {
  idleConversation();
  mock.intent.mockRejectedValue({ code: 'revision_conflict' });
  mock.drafts.set('conversation-a', { text: 'Keep my draft', attachments: [] });
  await act(async () => conversation());
  await act(async () =>
    fireEvent.keyDown(screen.getByRole('button', { name: 'Approvals: Ask' }), {
      key: 'Enter',
    }),
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('menuitem', { name: /^Block/ })),
  );
  expect(mock.intent.mock.calls[0][2].approval_mode).toBe('block');
  expect(screen.getByRole('alert')).toHaveTextContent(/review|changed|retry/i);
  expect(mock.drafts.get('conversation-a')?.text).toBe('Keep my draft');
  // The shield's glyph shows the mode; its description names it.
  expect(
    screen.getByRole('button', { name: 'Approvals: Ask' }),
  ).toHaveAttribute('aria-description', 'Approvals: Ask');
});

it('reserves Resume before dispatch and recovers a lost accepted response after reload without another admission', async () => {
  const key = interruptedConversation();
  mock.intent.mockImplementation((_id, _type, _payload, _revision, command) => {
    expect(commandReceipts.read(key)).toEqual({
      commandId: command,
      steeringId: null,
    });
    throw new TypeError('lost accepted response');
  });
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
  });
  const saved = commandReceipts.read(key)!;
  expect(mock.intent).toHaveBeenCalledExactlyOnceWith(
    'conversation-a',
    'conversation.resume',
    { model_selection: { provider_id: 'fixture', model_ref: 'fixture/model' } },
    '1',
    saved.commandId,
  );
  expect(screen.getByRole('button', { name: 'Resume' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
  rendered.unmount();
  mock.state.projection = null;
  mock.drafts.set('conversation-a', {
    text: 'Keep the edited unsent draft',
    attachments: [],
  });
  mock.receipt.mockResolvedValue({
    command_id: saved.commandId,
    conversation_id: 'conversation-a',
    status: 'accepted',
  });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it resumed' }),
    );
  });
  expect(mock.receipt).toHaveBeenCalledWith(saved.commandId);
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.setDraft).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-a')?.text).toBe(
    'Keep the edited unsent draft',
  );
});

it.each(['throw', 'discard'] as const)(
  'does not Resume when identity storage writes %s',
  async (mode) => {
    interruptedConversation();
    await act(async () => {
      conversation();
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      if (mode === 'throw') throw new Error('private');
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Resume' }));
    });
    expect(mock.intent).not.toHaveBeenCalled();
    expect(mock.setDraft).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(
      "This browser can't store what Row-Bot needs",
    );
  },
);

it('retains a missing Resume receipt until explicit review without replaying it', async () => {
  const key = interruptedConversation(),
    saved = { commandId: crypto.randomUUID(), steeringId: null };
  commandReceipts.reserve(key, saved);
  mock.receipt.mockRejectedValue({ code: 'not_found' });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it resumed' }),
    );
  });
  expect(commandReceipts.read(key)).toEqual(saved);
  expect(mock.intent).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Stop checking' }));
  await act(async () => {
    mock.open.mock.calls.at(-1)?.[0].onConfirm();
  });
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.setDraft).not.toHaveBeenCalled();
});

it('coalesces Resume clicks and fences its late success after A to B to C navigation', async () => {
  const key = interruptedConversation();
  let finish!: (receipt: CommandReceipt) => void;
  mock.intent.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    const button = screen.getByRole('button', { name: 'Resume' });
    fireEvent.click(button);
    fireEvent.click(button);
  });
  const saved = commandReceipts.read(key)!;
  expect(mock.intent).toHaveBeenCalledTimes(1);
  await mock.selectConversation('conversation-b');
  await mock.selectConversation('conversation-c');
  mock.drafts.set('conversation-c', { text: 'C draft', attachments: [] });
  await act(async () => {
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  await act(async () => {
    finish({
      command_id: saved.commandId,
      conversation_id: 'conversation-a',
      status: 'accepted',
    });
  });
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.setDraft).not.toHaveBeenCalled();
  expect(mock.showLatest).not.toHaveBeenCalled();
  expect(mock.navigate).not.toHaveBeenCalled();
  expect(
    screen.queryByRole('button', { name: 'Check if it resumed' }),
  ).not.toBeInTheDocument();
  expect(mock.drafts.get('conversation-c')?.text).toBe('C draft');
});

it('keeps pending Resume on a foreign receipt and blocks Queue while unresolved', async () => {
  const key = interruptedConversation(),
    saved = { commandId: crypto.randomUUID(), steeringId: null };
  commandReceipts.reserve(key, saved);
  activeConversation();
  mock.receipt.mockResolvedValue({
    command_id: saved.commandId,
    conversation_id: 'conversation-b',
    status: 'accepted',
  });
  await act(async () => {
    conversation();
  });
  expect(screen.getByRole('button', { name: 'Queue message' })).toBeDisabled();
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it resumed' }),
    );
  });
  expect(commandReceipts.read(key)).toEqual(saved);
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.setDraft).not.toHaveBeenCalled();
});

it('blocks fresh Resume while an ordinary submission receipt remains unresolved', async () => {
  interruptedConversation();
  commandReceipts.reserve(
    commandReceipts.scope(
      mock.state.handshake.instance_id,
      'conversation-a',
      'submit',
    ),
    { commandId: crypto.randomUUID(), steeringId: crypto.randomUUID() },
  );
  await act(async () => {
    conversation();
  });
  expect(screen.getByRole('button', { name: 'Resume' })).toBeDisabled();
  expect(mock.intent).not.toHaveBeenCalled();
});

it('persists ordinary submit identity before dispatch and recovers a lost response after reload without sending again', async () => {
  const key = idleConversation();
  mock.intent.mockImplementation((_id, _type, payload, _revision, command) => {
    expect(commandReceipts.read(key)).toEqual({
      commandId: command,
      steeringId: payload.submission_id,
    });
    throw new TypeError('lost accepted response');
  });
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  const saved = commandReceipts.read(key)!;
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
  rendered.unmount();
  mock.setDraft.mockClear();
  mock.drafts.set('conversation-a', {
    text: 'Edited current draft',
    attachments: [],
  });
  mock.receipt.mockResolvedValue({
    command_id: saved.commandId,
    submission_id: saved.steeringId,
    conversation_id: 'conversation-a',
    status: 'accepted',
  });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it was sent' }),
    );
  });
  expect(mock.receipt).toHaveBeenCalledWith(saved.commandId);
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.drafts.get('conversation-a')?.text).toBe('Edited current draft');
  expect(mock.setDraft).not.toHaveBeenCalled();
});

it('keeps the admitted user row visible until the exact durable row is observed', async () => {
  idleConversation();
  mock.intent.mockImplementation(
    async (_id, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      submission_id: payload.submission_id,
      conversation_id: 'conversation-a',
      status: 'accepted',
    }),
  );
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  const submissionId = mock.intent.mock.calls[0][2].submission_id;
  expect(
    screen.getByRole('article', { name: 'You message, sending' }),
  ).toHaveTextContent('Original queued draft');

  rendered.rerender(<Conversation onPanel={vi.fn()} />);
  expect(
    screen.getByRole('article', { name: 'You message, sending' }),
  ).toBeVisible();

  mock.state.projection = {
    rows: [
      {
        id: `user:submission:${submissionId}`,
        message_id: submissionId,
        role: 'user',
        blocks: [{ type: 'text', text: 'Original queued draft' }],
      },
    ],
    generation: null,
  } as unknown as Snapshot;
  await act(async () => {
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(
    screen.queryByRole('article', {
      name: 'You message, sending',
    }),
  ).not.toBeInTheDocument();
  expect(screen.getAllByRole('article', { name: 'You message' })).toHaveLength(
    1,
  );
});

it('does not submit when its persisted recovery identity write fails', async () => {
  idleConversation();
  await act(async () => {
    conversation();
  });
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('private');
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.setDraft).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent(
    "This browser can't store what Row-Bot needs",
  );
});

it('fences a late submit result and protects B draft after switching away from A', async () => {
  const key = idleConversation();
  let finish!: (receipt: CommandReceipt) => void;
  mock.intent.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  const saved = commandReceipts.read(key)!;
  mock.setDraft.mockClear(); // Sending took the text out of A's composer.
  mock.drafts.set('conversation-a', { text: 'A edited', attachments: [] });
  await mock.selectConversation('conversation-b');
  mock.drafts.set('conversation-b', { text: 'B draft', attachments: [] });
  await act(async () => {
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  await act(async () => {
    finish({
      command_id: saved.commandId,
      submission_id: saved.steeringId!,
      conversation_id: 'conversation-a',
      status: 'accepted',
    });
  });
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.setDraft).not.toHaveBeenCalled();
  expect(mock.showLatest).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-b')?.text).toBe('B draft');
  expect(
    screen.queryByRole('button', { name: 'Check if it was sent' }),
  ).not.toBeInTheDocument();
});

it('keeps an absent ordinary submit receipt until explicit review without resend', async () => {
  const key = idleConversation(),
    saved = { commandId: crypto.randomUUID(), steeringId: crypto.randomUUID() };
  commandReceipts.reserve(key, saved);
  mock.receipt.mockRejectedValue({ code: 'not_found' });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it was sent' }),
    );
  });
  expect(commandReceipts.read(key)).toEqual(saved);
  expect(mock.intent).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Stop checking' }));
  await act(async () => {
    mock.open.mock.calls.at(-1)?.[0].onConfirm();
  });
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-a')?.text).toBe('Original queued draft');
});

it.each(['throw', 'discard'] as const)(
  'does not create New chat if receipt storage writes %s',
  async (mode) => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      if (mode === 'throw') throw new Error('Private storage detail');
    });
    await act(async () => {
      conversation();
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
    });
    expect(mock.intent).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(
      "This browser can't store what Row-Bot needs",
    );
    expect(screen.getByRole('alert')).not.toHaveTextContent(
      'Private storage detail',
    );
  },
);

it('makes the chat after signing in when New chat was refused while signed out (RM2)', async () => {
  const key = `row-bot.new-chat.${mock.state.handshake.instance_id}`;
  mock.intent.mockRejectedValueOnce({ code: 'sign_in_required' });
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  });
  expect(screen.getByRole('alert')).toHaveTextContent(
    "This window isn't signed in, so it can only look.",
  );
  expect(sessionStorage.getItem(key)).toBeNull();
  // Signing in loads the page again in the same tab.
  rendered.unmount();
  mock.intent.mockImplementation(async (...args: unknown[]) => ({
    command_id: args[4],
    status: 'completed',
    conversation_id: 'created-conversation',
  }));
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  });
  expect(mock.receipt).not.toHaveBeenCalled();
  expect(mock.navigate).toHaveBeenCalledWith(
    '/conversations/created-conversation',
  );
  expect(screen.queryByRole('alert')).toBeNull();
});

it('keeps nothing to check from a window that can only look, even when its answer is lost (RM2)', async () => {
  const key = `row-bot.new-chat.${mock.state.handshake.instance_id}`;
  mock.state.handshake.may_act = false;
  mock.intent.mockRejectedValueOnce(new TypeError('Fixture lost response'));
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  });
  expect(sessionStorage.getItem(key)).toBeNull();
  rendered.unmount();
  mock.state.handshake.may_act = true;
  mock.intent.mockImplementation(async (...args: unknown[]) => ({
    command_id: args[4],
    status: 'completed',
    conversation_id: 'created-conversation',
  }));
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  });
  expect(mock.receipt).not.toHaveBeenCalled();
  expect(mock.navigate).toHaveBeenCalledWith(
    '/conversations/created-conversation',
  );
});

it('fails closed before queue dispatch if its recovery identity cannot be saved', async () => {
  activeConversation();
  await act(async () => {
    conversation();
  });
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new Error('private');
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Queue message' }));
  });
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.setDraft).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent(
    "This browser can't store what Row-Bot needs",
  );
});

it('fails closed if existing receipt storage cannot be read', async () => {
  activeConversation();
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw new Error('private');
  });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Queue message' }));
  });
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.receipt).not.toHaveBeenCalled();
  expect(mock.setDraft).not.toHaveBeenCalled();
});

it('reserves before dispatch, coalesces synchronous clicks and clears only the unchanged draft on acceptance', async () => {
  const key = activeConversation();
  let finish!: (receipt: CommandReceipt) => void;
  mock.intent.mockImplementation((_id, _type, payload, _revision, command) => {
    expect(commandReceipts.read(key)).toEqual({
      commandId: command,
      steeringId: payload.steering_id,
    });
    return new Promise((resolve) => {
      finish = resolve;
    });
  });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    const button = screen.getByRole('button', { name: 'Queue message' });
    fireEvent.click(button);
    fireEvent.click(button);
  });
  const saved = commandReceipts.read(key)!;
  expect(mock.intent).toHaveBeenCalledTimes(1);
  await act(async () => {
    finish({
      command_id: saved.commandId,
      conversation_id: 'conversation-a',
      status: 'accepted',
    });
  });
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.setDraft).toHaveBeenCalledExactlyOnceWith('conversation-a', {
    text: '',
    attachments: [],
  });
});

describe("a message queued right after the person's own change (U131)", () => {
  const REFUSED = new ChangeNotSavedError({ code: 'generation_active' });
  /** Enter, twice, while the change is still being saved. */
  async function queuedMeanwhile() {
    activeConversation();
    mock.intent.mockImplementation(
      async (_conversation, _type, payload, _revision, commandId) => ({
        command_id: commandId,
        conversation_id: 'conversation-a',
        submission_id: payload.steering_id ?? payload.submission_id,
        status: 'accepted',
      }),
    );
    let saved!: (seen: object) => void, failed!: (cause: unknown) => void;
    mock.controlsSettled.mockImplementationOnce(
      () =>
        new Promise((resolve, reject) => {
          saved = resolve;
          failed = reject;
        }),
    );
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    for (let press = 0; press < 2; press += 1)
      await act(async () => {
        fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message' }), {
          key: 'Enter',
        });
      });
    expect(mock.intent).not.toHaveBeenCalled();
    expect(mock.drafts.get('conversation-a')?.text).toBe(
      'Original queued draft',
    );
    return { view, saved, failed };
  }
  const waitingRow = () => mock.intent.mock.calls;

  it('goes once, at the version the change made', async () => {
    const { saved } = await queuedMeanwhile();
    const seen = { approval_mode: 'block', incognito: false };
    await act(async () => {
      mock.state.conversation = { ...mock.state.conversation!, revision: '2' };
      saved(seen);
    });
    expect(waitingRow()).toEqual([
      [
        'conversation-a',
        'conversation.steer',
        expect.objectContaining({ text: 'Original queued draft' }),
        '2',
        expect.any(String),
        { seen },
      ],
    ]);
    expect(mock.drafts.get('conversation-a')?.text).toBe('');
  });

  it('goes as it was at the press; what is typed while it waits stays in the box', async () => {
    const { saved } = await queuedMeanwhile();
    mock.drafts.set('conversation-a', {
      text: 'Original queued draft and more',
      attachments: [],
    });
    await act(async () => saved({ approval_mode: 'block', incognito: false }));
    expect(waitingRow().map(([, , payload]) => payload.text)).toEqual([
      'Original queued draft',
    ]);
    expect(mock.drafts.get('conversation-a')?.text).toBe('and more');
  });

  it('stays in the box with why when the change failed, and goes on the next press', async () => {
    const { failed } = await queuedMeanwhile();
    await act(async () => failed(REFUSED));
    expect(mock.intent).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(REFUSED.message);
    expect(mock.drafts.get('conversation-a')?.text).toBe(
      'Original queued draft',
    );
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Queue message' }));
    });
    expect(mock.intent).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(REFUSED.message)).toBeNull();
  });

  it('is sent as the next message when the reply ended meanwhile', async () => {
    const { view, saved } = await queuedMeanwhile();
    const { conversation: open } = mock.state;
    await act(async () => {
      idleConversation();
      mock.state.conversation = open;
      saved({ approval_mode: 'approve', incognito: false });
    });
    await act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
    expect(waitingRow().map(([, type]) => type)).toEqual([
      'conversation.submit',
    ]);
  });
});

describe('a press as an answer ends (U170)', () => {
  const enter = () =>
    act(async () => {
      fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message' }), {
        key: 'Enter',
      });
    });
  const type = (text: string) =>
    act(async () => {
      fireEvent.change(screen.getByRole('textbox', { name: 'Message' }), {
        target: { value: text },
      });
    });
  const box = () => mock.drafts.get('conversation-a')?.text;
  const sent = () =>
    mock.intent.mock.calls.map(([, kind, payload]) => [kind, payload.text]);
  /** The turn as the page knows it, read by the open chat. */
  async function turn(
    view: ReturnType<typeof conversation>,
    now: 'running' | 'over',
    generation = 'run-a',
  ) {
    await act(async () => {
      mock.state.projection = {
        rows: [],
        generation: {
          generation_id: generation,
          quiesced: now === 'over',
          can_stop: now === 'running',
          status: now === 'running' ? 'running' : 'completed',
        },
      } as unknown as Snapshot;
      view.rerender(<Conversation onPanel={vi.fn()} />);
    });
  }
  /** One message Row-Bot has, whose own reads after it are still on their way. */
  async function justSent() {
    idleConversation();
    let settle!: () => void;
    mock.intent.mockImplementationOnce(
      (_conversation, _type, payload, _revision, commandId, options) =>
        new Promise((resolve) => {
          const receipt = {
            command_id: commandId,
            conversation_id: 'conversation-a',
            submission_id: payload.submission_id,
            status: 'accepted',
          } as CommandReceipt;
          options?.onReceipt?.(receipt);
          settle = () => resolve(receipt);
        }),
    );
    mock.intent.mockImplementation(
      async (_conversation, _type, payload, _revision, commandId) => ({
        command_id: commandId,
        conversation_id: 'conversation-a',
        submission_id: payload.steering_id ?? payload.submission_id,
        status: 'accepted',
      }),
    );
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    await enter();
    expect(box()).toBe('');
    return { view, settle: () => act(async () => settle()) };
  }

  it.each(['Enter', 'Send'])(
    'goes by itself, once, when the send before it is still finishing (%s)',
    async (how) => {
      const { view, settle } = await justSent();
      await turn(view, 'over');
      await type('And the next one');
      if (how === 'Enter') await enter();
      else
        await act(async () =>
          fireEvent.click(screen.getByRole('button', { name: 'Send' })),
        );
      expect(sent()).toHaveLength(1);
      expect(box()).toBe('And the next one');
      await settle();
      expect(sent().slice(1)).toEqual([
        ['conversation.submit', 'And the next one'],
      ]);
      expect(box()).toBe('');
      await turn(view, 'over');
      expect(sent()).toHaveLength(2);
    },
  );

  it.each(['Enter', 'Queue message'])(
    'waits for the answer it was added to when pressed before the send had finished (%s)',
    async (how) => {
      const { view, settle } = await justSent();
      await turn(view, 'running');
      await type('One more thing');
      if (how === 'Enter') await enter();
      else
        await act(async () =>
          fireEvent.click(screen.getByRole('button', { name: how })),
        );
      expect(sent()).toHaveLength(1);
      await settle();
      expect(sent().slice(1)).toEqual([
        ['conversation.steer', 'One more thing'],
      ]);
      expect(box()).toBe('');
    },
  );

  it('sends what was there at the press and keeps what is typed after it', async () => {
    const { view, settle } = await justSent();
    await turn(view, 'over');
    await type('First');
    await enter();
    await type('First and then');
    await settle();
    expect(sent().slice(1)).toEqual([['conversation.submit', 'First']]);
    expect(box()).toBe('and then');
  });

  it('leaves a message alone that was changed while it waited', async () => {
    const { view, settle } = await justSent();
    await turn(view, 'over');
    await type('First');
    await enter();
    await type('Something else');
    await settle();
    expect(sent()).toHaveLength(1);
    expect(box()).toBe('Something else');
  });

  it('never sends twice when Enter is pressed twice', async () => {
    idleConversation();
    mock.controlsSettled.mockImplementationOnce(
      () => new Promise((resolve) => setTimeout(resolve, 20)),
    );
    acceptSubmits();
    await act(async () => conversation());
    await enter();
    await enter();
    await waitFor(() => expect(box()).toBe(''));
    expect(sent()).toHaveLength(1);
  });

  it('becomes the next message when the answer it was added to had just ended', async () => {
    activeConversation();
    const { projection } = mock.state;
    idleConversation();
    mock.state.projection = projection;
    mock.intent.mockRejectedValueOnce({
      code: 'generation_not_steerable',
      status: 409,
    });
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    mock.intent.mockImplementation(
      async (_conversation, _type, payload, _revision, commandId) => ({
        command_id: commandId,
        conversation_id: 'conversation-a',
        submission_id: payload.submission_id,
        status: 'accepted',
      }),
    );
    await enter();
    // This page doesn't know yet that it is over: it waits, and never asks the same answer again.
    expect(sent()).toEqual([['conversation.steer', 'Original queued draft']]);
    expect(box()).toBe('Original queued draft');
    expect(screen.queryByRole('alert')).toBeNull();
    await turn(view, 'over');
    expect(sent().slice(1)).toEqual([
      ['conversation.submit', 'Original queued draft'],
    ]);
    expect(box()).toBe('');
  });

  it('waits in sight while Row-Bot can’t be reached, then goes', async () => {
    idleConversation();
    acceptSubmits();
    mock.state.status = 'reconnecting';
    onTestFinished(() => void (mock.state.status = 'ready'));
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    await enter();
    expect(sent()).toEqual([]);
    expect(
      await screen.findByText(
        'Your message goes as soon as Row-Bot is ready for it.',
        undefined,
        { timeout: 3000 },
      ),
    ).toBeVisible();
    mock.state.status = 'ready';
    await act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
    expect(sent()).toEqual([['conversation.submit', 'Original queued draft']]);
    expect(
      screen.queryByText(
        'Your message goes as soon as Row-Bot is ready for it.',
      ),
    ).toBeNull();
  });

  it('says why a very long message can’t be added to an answer', async () => {
    activeConversation();
    mock.drafts.set('conversation-a', {
      text: 'x'.repeat(16001),
      attachments: [],
    });
    await act(async () => conversation());
    await enter();
    expect(sent()).toEqual([]);
    expect(screen.getByRole('alert')).toHaveTextContent('16,000 characters');
  });

  it('sends a press on Queue whose button went with the answer', async () => {
    activeConversation();
    const { projection } = mock.state;
    idleConversation();
    mock.state.projection = projection;
    acceptSubmits();
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    fireEvent.pointerDown(
      screen.getByRole('button', { name: 'Queue message' }),
    );
    await turn(view, 'over');
    await act(async () => {
      fireEvent.pointerUp(document.body);
    });
    expect(sent()).toEqual([['conversation.submit', 'Original queued draft']]);
    // The page remembers a finger was last; a key ends that.
    fireEvent.keyDown(document.body, { key: 'Shift' });
  });

  const WAITS = 'Your message goes as soon as Row-Bot is ready for it.';
  const NOT_SENT =
    'This message wasn’t sent. Send it again if you still want to.';
  const line = () => document.querySelector('.composer-held')!;
  async function shown() {
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    return view;
  }
  const again = (view: ReturnType<typeof conversation>) =>
    act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
  /** Row-Bot can't be reached, or can again. */
  async function lineIs(
    view: ReturnType<typeof conversation>,
    status: 'reconnecting' | 'ready',
  ) {
    mock.state.status = status;
    onTestFinished(() => void (mock.state.status = 'ready'));
    await again(view);
  }

  it.each([
    ['Row-Bot stays busy', (ms: number) => vi.advanceTimersByTime(ms)],
    [
      'the computer slept, its timers with it',
      (ms: number) => vi.setSystemTime(Date.now() + ms),
    ],
  ])(
    'stops waiting after half a minute, with the text in the box, when %s',
    async (_how, passes) => {
      const { view, settle } = await justSent();
      await turn(view, 'over');
      await type('Is it still raining?');
      vi.useFakeTimers();
      onTestFinished(() => void vi.useRealTimers());
      await enter();
      await act(async () => vi.advanceTimersByTime(2000));
      expect(line()).toHaveTextContent(WAITS);
      await act(async () => passes(30_000));
      await settle();
      await act(async () => vi.advanceTimersByTime(60_000));
      expect(sent()).toHaveLength(1);
      expect(box()).toBe('Is it still raining?');
      expect(line()).toHaveTextContent(NOT_SENT);
      // The person's own press sends it, and the line goes.
      await enter();
      expect(sent().slice(1)).toEqual([
        ['conversation.submit', 'Is it still raining?'],
      ]);
      expect(line()).toBeEmptyDOMElement();
    },
  );

  it('stops waiting after half a minute without a connection', async () => {
    idleConversation();
    acceptSubmits();
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    await lineIs(view, 'reconnecting');
    vi.useFakeTimers();
    onTestFinished(() => void vi.useRealTimers());
    await enter();
    await act(async () => vi.advanceTimersByTime(30_000));
    expect(line()).toHaveTextContent(NOT_SENT);
    await lineIs(view, 'ready');
    await act(async () => vi.advanceTimersByTime(3_600_000));
    expect(sent()).toEqual([]);
    expect(box()).toBe('Original queued draft');
    // Changed, it is a new message: nothing is said about the old one.
    await type('Something else');
    expect(line()).toBeEmptyDOMElement();
  });

  it('stays unsent in its own chat when the person goes to another one', async () => {
    const { view, settle } = await justSent();
    await turn(view, 'over');
    await type('For this chat only');
    await enter();
    const { workspace, projection, conversation: open } = mock.state;
    await mock.selectConversation('conversation-b');
    // Even where the other chat's box says the same.
    mock.drafts.set('conversation-b', {
      text: 'For this chat only',
      attachments: [],
    });
    await again(view);
    await settle();
    expect(sent()).toHaveLength(1);
    expect(mock.drafts.get('conversation-b')?.text).toBe('For this chat only');
    expect(line()).toBeEmptyDOMElement();
    // Back in it, still nothing goes by itself.
    Object.assign(mock.state, {
      selectedConversationId: 'conversation-a',
      conversation: open,
      workspace,
      projection,
    });
    await again(view);
    expect(sent()).toHaveLength(1);
    expect(box()).toBe('For this chat only');
  });

  it('stays unsent in the box when the page closes or reloads', async () => {
    const { view, settle } = await justSent();
    await turn(view, 'over');
    await type('Before the reload');
    await enter();
    view.unmount();
    await settle();
    await act(async () => conversation());
    expect(sent()).toHaveLength(1);
    expect(box()).toBe('Before the reload');
  });

  it('takes its files along, and leaves those added after the press', async () => {
    const file = (name: string) =>
      ({
        attachment_ref: `conversation-a:${name}`,
        name: `${name}.txt`,
        mime_type: 'text/plain',
        size_bytes: 12,
        revision: '1',
      }) as AttachmentView;
    const { view, settle } = await justSent();
    await turn(view, 'over');
    mock.drafts.set('conversation-a', {
      text: '/brand-voice Shorten these',
      attachments: [file('one'), file('two')],
    });
    await again(view);
    await enter();
    mock.drafts.set('conversation-a', {
      text: '/brand-voice Shorten these',
      attachments: [file('one'), file('two'), file('three')],
    });
    await again(view);
    await settle();
    expect(mock.intent.mock.calls.slice(1)).toEqual([
      [
        'conversation-a',
        'conversation.submit',
        expect.objectContaining({
          text: '/brand-voice Shorten these',
          attachment_refs: ['conversation-a:one', 'conversation-a:two'],
        }),
        expect.anything(),
        expect.anything(),
        expect.anything(),
      ],
    ]);
    expect(mock.drafts.get('conversation-a')).toEqual({
      text: '',
      attachments: [file('three')],
    });
  });

  it('keeps going, when that was on at the press, and keeps what is typed after it', async () => {
    withKeepGoing();
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    const infinity = () =>
      screen.getByRole('button', { name: "Keep going until it's done" });
    await type('Fix the two failing tests');
    fireEvent.click(infinity());
    await lineIs(view, 'reconnecting');
    await enter();
    fireEvent.click(infinity());
    await type('Fix the two failing tests and then rest');
    await lineIs(view, 'ready');
    await waitFor(() =>
      expect(mock.executeGoal).toHaveBeenCalledExactlyOnceWith(
        'conversation-a',
        expect.objectContaining({
          payload: expect.objectContaining({
            objective: 'Fix the two failing tests',
          }),
        }),
      ),
    );
    expect(sent()).toEqual([]);
    await waitFor(() => expect(box()).toBe('and then rest'));
  });

  it('goes to no other model than the one it was pressed for', async () => {
    const { view, settle } = await justSent();
    await turn(view, 'over');
    await type('For the first model');
    await enter();
    const { workspace } = mock.state;
    mock.state.workspace = {
      ...workspace!,
      controls: {
        ...workspace!.controls!,
        model_selection: { provider_id: 'fixture', model_ref: 'fixture/other' },
      },
    } as ConversationWorkspace;
    await again(view);
    await settle();
    expect(sent()).toHaveLength(1);
    expect(box()).toBe('For the first model');
    expect(line()).toHaveTextContent(NOT_SENT);
  });

  it('goes with the model chosen just before the press, once that is saved', async () => {
    const { view, settle } = await justSent();
    await turn(view, 'over');
    let saved!: () => void;
    const saving = new Promise<undefined>((resolve) => {
      saved = () => resolve(undefined);
    });
    mock.controlsSettled.mockReturnValue(saving);
    await type('For the new model');
    await enter();
    await settle();
    expect(sent()).toHaveLength(1);
    const { workspace } = mock.state;
    const model = { provider_id: 'fixture', model_ref: 'fixture/other' };
    mock.state.workspace = {
      ...workspace!,
      controls: { ...workspace!.controls!, model_selection: model },
    } as ConversationWorkspace;
    await again(view);
    await act(async () => saved());
    expect(mock.intent.mock.calls.slice(1).map((call) => call[2])).toEqual([
      expect.objectContaining({
        text: 'For the new model',
        model_selection: model,
      }),
    ]);
  });

  it('goes once when the answer to its first try was lost and Enter is pressed again', async () => {
    const key = idleConversation();
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    // Row-Bot has it, but the page never heard so.
    mock.intent.mockRejectedValue(new TypeError('Lost response'));
    mock.receipt.mockRejectedValue(new TypeError('Lost response'));
    await enter();
    const claim = commandReceipts.read(key)!;
    expect(box()).toBe('Original queued draft');
    await lineIs(view, 'reconnecting');
    await enter();
    await enter();
    mock.receipt.mockResolvedValue({
      command_id: claim.commandId,
      conversation_id: 'conversation-a',
      submission_id: claim.steeringId,
      status: 'accepted',
    });
    acceptSubmits();
    await lineIs(view, 'ready');
    await waitFor(() => expect(commandReceipts.read(key)).toBeNull(), {
      timeout: 5000,
    });
    await again(view);
    expect(new Set(mock.intent.mock.calls.map((call) => call[4]))).toEqual(
      new Set([claim.commandId]),
    );
    expect(box()).toBe('');
    expect(line()).toBeEmptyDOMElement();
  });

  it.each(['stopped', 'interrupted', 'waiting_approval'])(
    'stays in the box when the answer it was added to ended %s',
    async (status) => {
      activeConversation();
      const { projection } = mock.state;
      idleConversation();
      mock.state.projection = projection;
      acceptSubmits();
      mock.intent.mockRejectedValueOnce({
        code: 'generation_not_steerable',
        status: 409,
      });
      let view!: ReturnType<typeof conversation>;
      await act(async () => {
        view = conversation();
      });
      // Its card is another test's.
      mock.approval.mockRejectedValue({ code: 'approval_expired' });
      await enter();
      mock.state.projection = {
        rows: [],
        generation: {
          ...projection!.generation!,
          status,
          quiesced: true,
          approval_id: status === 'waiting_approval' ? 'approval-1' : null,
        },
      } as unknown as Snapshot;
      await again(view);
      expect(sent()).toEqual([['conversation.steer', 'Original queued draft']]);
      expect(box()).toBe('Original queued draft');
      expect(line()).toHaveTextContent(NOT_SENT);
    },
  );

  describe('at a card that was there before the press', () => {
    /** The chat waits at a card that isn't a question; its turn may still be closing. */
    async function atCard(quiesced: boolean) {
      withKeepGoing();
      const card = (closed: boolean) => {
        mock.state.projection = {
          rows: [],
          generation: {
            generation_id: 'run-a',
            status: 'waiting_approval',
            approval_id: 'approval-a',
            quiesced: closed,
            can_stop: !closed,
          },
        } as unknown as Snapshot;
      };
      card(quiesced);
      mock.approval.mockResolvedValue({
        id: 'approval-a',
        status: 'pending',
        revision: '0',
        policy_revision: '1',
        nonce: 'n'.repeat(32),
      } satisfies ApprovalView);
      acceptSubmits();
      mock.drafts.set('conversation-a', {
        text: 'Use the other folder',
        attachments: [],
      });
      let view!: ReturnType<typeof conversation>;
      await act(async () => {
        view = conversation();
      });
      return { view, card };
    }

    it('goes once Row-Bot can be reached again', async () => {
      const { view } = await atCard(true);
      await lineIs(view, 'reconnecting');
      await enter();
      await lineIs(view, 'ready');
      await waitFor(() =>
        expect(sent()).toEqual([
          ['conversation.submit', 'Use the other folder'],
        ]),
      );
      expect(line()).toBeEmptyDOMElement();
    });

    it('goes after the turn has closed when it can’t be added to it any more', async () => {
      const { view, card } = await atCard(false);
      mock.intent.mockRejectedValueOnce({
        code: 'generation_not_steerable',
        status: 409,
      });
      await enter();
      expect(sent()).toEqual([['conversation.steer', 'Use the other folder']]);
      expect(line()).toBeEmptyDOMElement();
      expect(box()).toBe('Use the other folder');
      card(true);
      await again(view);
      await waitFor(() =>
        expect(sent().slice(1)).toEqual([
          ['conversation.submit', 'Use the other folder'],
        ]),
      );
      expect(line()).toBeEmptyDOMElement();
    });

    it.each([true, false])(
      'goes without a file that didn’t attach, once that is chosen (U59, turn closed: %s)',
      async (closed) => {
        mock.upload.mockRejectedValueOnce({ code: 'network_unavailable' });
        const { view } = await atCard(closed);
        await act(async () =>
          fireEvent.drop(view.container.querySelector('.composer-field')!, {
            dataTransfer: {
              types: ['Files'],
              files: [new File(['notes'], 'notes.txt', { type: 'text/plain' })],
            },
          }),
        );
        await enter();
        const asked = mock.open.mock.calls.at(-1)![0];
        expect(asked).toMatchObject({ confirmLabel: 'Send without it' });
        expect(sent()).toEqual([]);
        await act(async () => asked.onConfirm());
        await waitFor(() => expect(sent()).toHaveLength(1));
        expect(sent()[0][0]).toBe(
          closed ? 'conversation.submit' : 'conversation.steer',
        );
        expect(line()).toBeEmptyDOMElement();
      },
    );
  });

  it('stays in the box when the person presses Stop while it waits', async () => {
    const { view, settle } = await justSent();
    await turn(view, 'running');
    await type('Too late');
    await enter();
    mock.state.projection = {
      ...mock.state.projection!,
      generation: {
        ...mock.state.projection!.generation!,
        status: 'stopping',
        cancel_requested: true,
      },
    } as Snapshot;
    await again(view);
    await settle();
    await turn(view, 'over');
    expect(sent()).toHaveLength(1);
    expect(box()).toBe('Too late');
    expect(line()).toHaveTextContent(NOT_SENT);
  });

  it('stays in the box from the press on Stop on, also before the page hears of the end', async () => {
    const { view, settle } = await justSent();
    await turn(view, 'running');
    await type('Too late');
    await enter();
    await act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'Stop' })),
    );
    expect(line()).toHaveTextContent(NOT_SENT);
    // The send is still finishing: another press waits for it as before.
    await type('But this one');
    await enter();
    expect(mock.intent.mock.calls.map((call) => call[1])).toEqual([
      'conversation.submit',
      'conversation.stop',
    ]);
    await settle();
    expect(mock.intent.mock.calls.slice(2).map((call) => call[2].text)).toEqual(
      ['But this one'],
    );
    expect(box()).toBe('');
  });

  it('still goes after an answer that had been stopped before the press', async () => {
    const { view, settle } = await justSent();
    mock.state.projection = {
      rows: [],
      generation: { generation_id: 'run-a', quiesced: true, status: 'stopped' },
    } as unknown as Snapshot;
    await again(view);
    await type('Try it this way');
    await enter();
    await settle();
    expect(sent().slice(1)).toEqual([
      ['conversation.submit', 'Try it this way'],
    ]);
  });

  it.each([
    ['opens in time', 20_000, 1],
    ['takes longer than half a minute to open', 31_000, 0],
  ])(
    'waits in sight in a chat that is still opening, which %s',
    async (_how, takes, goes) => {
      idleConversation();
      acceptSubmits();
      const opened = mock.state.workspace;
      mock.state.workspace = null;
      mock.state.loadingConversation = true;
      let view!: ReturnType<typeof conversation>;
      await act(async () => {
        view = conversation();
      });
      vi.useFakeTimers();
      onTestFinished(() => void vi.useRealTimers());
      await enter();
      await act(async () => vi.advanceTimersByTime(2000));
      expect(line()).toHaveTextContent(WAITS);
      await act(async () => vi.advanceTimersByTime(takes - 2000));
      if (!goes) expect(line()).toHaveTextContent(NOT_SENT);
      mock.state.workspace = opened;
      mock.state.loadingConversation = false;
      await again(view);
      await act(async () => vi.advanceTimersByTime(60_000));
      expect(sent()).toHaveLength(goes);
      expect(box()).toBe(goes ? '' : 'Original queued draft');
    },
  );

  it.each(['Enter', 'Send'])(
    'goes by itself, once, when pressed before a new chat has opened (%s)',
    async (how) => {
      idleConversation();
      acceptSubmits();
      const opened = mock.state.workspace;
      mock.state.workspace = null;
      mock.state.loadingConversation = true;
      let view!: ReturnType<typeof conversation>;
      await act(async () => {
        view = conversation();
      });
      await type('Straight away');
      const send = screen.getByRole('button', { name: 'Send' });
      if (how === 'Enter') await enter();
      else await act(async () => fireEvent.click(send));
      expect(sent()).toEqual([]);
      expect(box()).toBe('Straight away');
      // Nothing is amiss with the model: the chat just isn't read yet.
      expect(screen.queryByText(/choose a model to send/i)).toBeNull();
      mock.state.workspace = opened;
      mock.state.loadingConversation = false;
      await again(view);
      expect(sent()).toEqual([['conversation.submit', 'Straight away']]);
      expect(box()).toBe('');
      await again(view);
      expect(sent()).toHaveLength(1);
    },
  );

  it('says that it wasn’t sent when the chat opens without a model', async () => {
    idleConversation();
    const opened = {
      ...mock.state.workspace!,
      actions: [{ action: 'send', ready: false }],
    } as typeof mock.state.workspace;
    mock.state.workspace = null;
    mock.state.loadingConversation = true;
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    const send = screen.getByRole('button', { name: 'Send' });
    await act(async () => fireEvent.click(send));
    mock.state.workspace = opened;
    mock.state.loadingConversation = false;
    await again(view);
    expect(sent()).toEqual([]);
    expect(box()).toBe('Original queued draft');
    expect(line()).toHaveTextContent(NOT_SENT);
    expect(send).toBeDisabled();
  });

  describe('in a chat with a kept draft that is still opening', () => {
    /** What the chat turns out to be doing once it has been read. */
    const DOES = {
      'is answering': { status: 'running', quiesced: false, can_stop: true },
      'waits at a card': { status: 'waiting_approval', quiesced: true },
      'asks one question': { status: 'waiting_approval', quiesced: true },
    };
    const goes = {
      'is answering': ['conversation.steer', 'Original queued draft'],
      'waits at a card': ['conversation.submit', 'Original queued draft'],
      'asks one question': ['approval.resolve', undefined],
    };
    it.each(
      (Object.keys(DOES) as (keyof typeof DOES)[]).flatMap((does) =>
        (['Enter', 'Send'] as const).map((how) => [does, how] as const),
      ),
    )('which %s: %s goes the same way, once', async (does, how) => {
      idleConversation();
      acceptSubmits();
      const opened = mock.state.workspace;
      mock.state.workspace = null;
      mock.state.loadingConversation = true;
      const view = await shown();
      if (how === 'Enter') await enter();
      else
        await act(async () =>
          fireEvent.click(screen.getByRole('button', { name: 'Send' })),
        );
      expect(sent()).toEqual([]);
      mock.approval.mockResolvedValue({
        id: 'approval-a',
        status: 'pending',
        revision: '0',
        policy_revision: '1',
        nonce: 'n'.repeat(32),
        questions:
          does === 'asks one question'
            ? [{ header: 'Folder', question: 'Which folder?', options: [] }]
            : [],
      } satisfies ApprovalView);
      mock.state.projection = {
        rows: [],
        generation: {
          generation_id: 'run-a',
          approval_id: does === 'is answering' ? null : 'approval-a',
          ...DOES[does],
        },
      } as unknown as Snapshot;
      mock.state.workspace = opened;
      mock.state.loadingConversation = false;
      await again(view);
      await waitFor(() => expect(box()).toBe(''));
      await again(view);
      expect(sent()).toEqual([goes[does]]);
      // The chat's approval level wasn't known at the press: nothing is amiss with that.
      expect(screen.queryByRole('alert')).toBeNull();
      expect(line()).toBeEmptyDOMElement();
    });
  });

  describe('while New chat is on its way', () => {
    /** New chat was pressed here; `made` has its answer, and `opened` the chat read. */
    async function newChatComing(page?: ReturnType<typeof conversation>) {
      let answer!: (refused?: unknown) => void;
      const create = new Promise<void>((resolve, reject) => {
        answer = (refused) => (refused ? reject(refused) : resolve());
      });
      mock.intent.mockImplementation(
        async (conversation, type, payload, _revision, commandId) => {
          const making = type === 'conversation.create';
          if (making) await create;
          return {
            command_id: commandId,
            conversation_id: making ? 'made-1' : conversation,
            submission_id: payload.steering_id ?? payload.submission_id,
            status: making ? 'completed' : 'accepted',
          };
        },
      );
      const workspace = mock.state.workspace;
      mock.selectConversation.mockImplementation(async (id: string) => {
        mock.state.selectedConversationId = id;
        mock.state.conversation = null;
        mock.state.workspace = null;
        mock.state.projection = null;
        mock.state.loadingConversation = true;
      });
      const view = page ?? (await shown());
      await act(async () =>
        fireEvent.click(screen.getByRole('button', { name: 'New chat' })),
      );
      return {
        view,
        made: () => act(async () => answer()),
        refused: () => act(async () => answer({ code: 'network_unavailable' })),
        async opened(id = 'made-1') {
          mock.state.conversation = {
            id,
            title: id,
            revision: '1',
            pinned: false,
          };
          const composer = workspace!.composer && {
            ...workspace!.composer,
            conversation_id: id,
          };
          if (composer) mock.composer.mockResolvedValue(composer);
          mock.state.workspace = {
            ...workspace!,
            conversation_id: id,
            composer,
          };
          mock.state.loadingConversation = false;
          await again(view);
        },
      };
    }
    /** Every message Row-Bot got, with its chat. */
    const messages = () =>
      mock.intent.mock.calls
        .filter(([, type]) => type !== 'conversation.create')
        .map(([chat, type, { text }]) => [chat, type, text]);
    /** The field that takes what is typed before the new chat's own is there. */
    const ahead = () =>
      document.querySelector<HTMLTextAreaElement>(
        'textarea.visually-hidden[aria-label]',
      )!;
    const typeAhead = (text: string) =>
      act(async () => {
        ahead().value = text;
      });
    const enterAhead = () =>
      act(async () => void fireEvent.keyDown(ahead(), { key: 'Enter' }));
    const press = (how: string) =>
      how === 'Enter'
        ? enter()
        : act(async () =>
            fireEvent.click(screen.getByRole('button', { name: how })),
          );

    it.each([
      ['idle', 'Enter'],
      ['idle', 'Send'],
      ['answering', 'Enter'],
      ['answering', 'Queue message'],
    ])(
      'a press in the box of an open chat that is %s goes in the new one, once (%s)',
      async (is, how) => {
        idleConversation();
        const { made, opened, view } = await newChatComing();
        if (is === 'answering') await turn(view, 'running');
        await type('Book the dentist');
        await press(how);
        expect(messages()).toEqual([]);
        await made();
        expect(messages()).toEqual([]);
        await opened();
        expect(messages()).toEqual([
          ['made-1', 'conversation.submit', 'Book the dentist'],
        ]);
        expect(mock.drafts.get('made-1')?.text).toBe('');
        expect(box()).toBe('Original queued draft');
        await again(view);
        expect(messages()).toHaveLength(1);
      },
    );

    it('Enter goes with what was typed before any message field was there', async () => {
      idleConversation();
      const { made, opened, view } = await newChatComing();
      await typeAhead('Book the dentist');
      await enterAhead();
      await typeAhead('Book the dentist for Monday');
      await made();
      await again(view);
      await opened();
      expect(messages()).toEqual([
        ['made-1', 'conversation.submit', 'Book the dentist'],
      ]);
      expect(mock.drafts.get('made-1')?.text).toBe('for Monday');
    });

    it.each(['the open chat', 'no field yet'])(
      'text changed after the press waits for the person (typed in %s)',
      async (where) => {
        idleConversation();
        const { made, opened, view } = await newChatComing();
        const [write, press] =
          where === 'the open chat' ? [type, enter] : [typeAhead, enterAhead];
        await write('Book the dentist');
        await press();
        await write('Call the dentist');
        await made();
        await again(view);
        await opened();
        expect(messages()).toEqual([]);
        expect(mock.drafts.get('made-1')?.text).toBe('Call the dentist');
      },
    );

    it.each([
      [20_000, 1],
      [31_000, 0],
    ])(
      'waits in sight in the new chat, half a minute from the press (%i ms)',
      async (takes, goes) => {
        idleConversation();
        const { made, opened } = await newChatComing();
        vi.useFakeTimers();
        onTestFinished(() => void vi.useRealTimers());
        await type('Book the dentist');
        await enter();
        await act(async () => vi.advanceTimersByTime(10_000));
        // Where it was pressed, too, until the new chat is there.
        expect(line()).toHaveTextContent(WAITS);
        await made();
        await act(async () => vi.advanceTimersByTime(1000));
        expect(line()).toHaveTextContent(WAITS);
        await act(async () => vi.advanceTimersByTime(takes - 11_000));
        if (!goes) expect(line()).toHaveTextContent(NOT_SENT);
        await opened();
        expect(messages()).toHaveLength(goes);
        expect(mock.drafts.get('made-1')?.text).toBe(
          goes ? '' : 'Book the dentist',
        );
      },
    );

    it('says that it wasn’t sent when no new chat could be made', async () => {
      idleConversation();
      const { refused } = await newChatComing();
      await type('Book the dentist');
      await enter();
      await refused();
      expect(messages()).toEqual([]);
      expect(box()).toBe('Book the dentist');
      expect(line()).toHaveTextContent(NOT_SENT);
    });

    it('goes with Keep going as it was pressed', async () => {
      withKeepGoing();
      const { made, opened } = await newChatComing();
      await type('Fix the two failing tests');
      await press("Keep going until it's done");
      await enter();
      await made();
      await opened();
      await waitFor(() =>
        expect(mock.executeGoal).toHaveBeenCalledExactlyOnceWith(
          'made-1',
          expect.objectContaining({
            payload: expect.objectContaining({
              objective: 'Fix the two failing tests',
            }),
          }),
        ),
      );
      expect(messages()).toEqual([]);
    });

    it('says that a draft from before New chat, which stays, wasn’t sent by Enter', async () => {
      idleConversation();
      const { made, opened } = await newChatComing();
      await enter();
      await made();
      await opened();
      expect(messages()).toEqual([]);
      expect(mock.drafts.get('made-1')?.text ?? '').toBe('');
      expect(line()).toBeEmptyDOMElement();
      mock.state.selectedConversationId = 'conversation-a';
      await opened('conversation-a');
      expect(box()).toBe('Original queued draft');
      expect(line()).toHaveTextContent(NOT_SENT);
      expect(messages()).toEqual([]);
    });

    it('a message that already waited in the open chat still goes there', async () => {
      const { view, settle } = await justSent();
      await turn(view, 'over');
      await type('Meant for this chat');
      await enter();
      const { made, opened } = await newChatComing(view);
      await settle();
      await made();
      await opened();
      expect(messages()).toEqual([
        ['conversation-a', 'conversation.submit', 'Original queued draft'],
        ['conversation-a', 'conversation.submit', 'Meant for this chat'],
      ]);
      expect(mock.drafts.get('made-1')?.text ?? '').toBe('');
    });

    it('a press in another chat opened meanwhile goes there', async () => {
      idleConversation();
      const { made, opened } = await newChatComing();
      mock.state.selectedConversationId = 'conversation-b';
      mock.drafts.set('conversation-b', { text: 'And here', attachments: [] });
      await opened('conversation-b');
      await enter();
      expect(messages()).toEqual([
        ['conversation-b', 'conversation.submit', 'And here'],
      ]);
      await made();
      expect(messages()).toHaveLength(1);
    });
  });

  it('counts the half minute from the press when the chat opened without a connection', async () => {
    idleConversation();
    acceptSubmits();
    const opened = mock.state.workspace;
    mock.state.workspace = null;
    mock.state.loadingConversation = true;
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    vi.useFakeTimers();
    onTestFinished(() => void vi.useRealTimers());
    await enter();
    await act(async () => vi.advanceTimersByTime(20_000));
    mock.state.workspace = opened;
    mock.state.loadingConversation = false;
    await lineIs(view, 'reconnecting');
    expect(line()).toHaveTextContent(WAITS);
    await act(async () => vi.advanceTimersByTime(11_000));
    expect(line()).toHaveTextContent(NOT_SENT);
    await lineIs(view, 'ready');
    expect(sent()).toEqual([]);
  });

  it('has its line on the page before it says anything, so that it is read out', async () => {
    const { view } = await justSent();
    await turn(view, 'over');
    const region = line();
    expect(region).toHaveAttribute('role', 'status');
    expect(region).toBeEmptyDOMElement();
    await type('Next');
    await enter();
    await waitFor(() => expect(region).toHaveTextContent(WAITS), {
      timeout: 3000,
    });
    expect(line()).toBe(region);
  });
});

it("doesn't send under the old level when the change made just before failed (U131)", async () => {
  idleConversation();
  const refused = new ChangeNotSavedError({ code: 'generation_active' });
  mock.controlsSettled.mockRejectedValueOnce(refused);
  await act(async () => conversation());
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.intent).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent(refused.message);
  expect(mock.drafts.get('conversation-a')?.text).toBe('Original queued draft');
});

it('retains the exact pending identity when a queue receipt belongs to another conversation', async () => {
  const key = activeConversation(),
    saved = { commandId: crypto.randomUUID(), steeringId: crypto.randomUUID() };
  commandReceipts.reserve(key, saved);
  mock.receipt.mockResolvedValue({
    command_id: saved.commandId,
    conversation_id: 'conversation-b',
    status: 'accepted',
  });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it’s waiting' }),
    );
  });
  expect(commandReceipts.read(key)).toEqual(saved);
  expect(mock.setDraft).not.toHaveBeenCalled();
  expect(mock.intent).not.toHaveBeenCalled();
});

it('checks the exact lost queue receipt after remount and run completion, preserving a current draft', async () => {
  const key = activeConversation();
  mock.intent.mockRejectedValue(new TypeError('Lost response'));
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Queue message' }));
  });
  const saved = commandReceipts.read(key)!;
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.steer',
    {
      text: 'Original queued draft',
      steering_id: saved.steeringId,
      attachment_refs: [],
    },
    '1',
    saved.commandId,
    { seen: undefined },
  );
  expect(screen.getByRole('button', { name: 'Queue message' })).toBeDisabled();
  rendered.unmount();
  mock.state.projection = null;
  mock.drafts.set('conversation-a', {
    text: 'New edited draft',
    attachments: [],
  });
  mock.receipt.mockResolvedValue({
    command_id: saved.commandId,
    conversation_id: 'conversation-a',
    submission_id: saved.steeringId,
    status: 'accepted',
  });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it’s waiting' }),
    );
  });
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.receipt).toHaveBeenCalledWith(saved.commandId);
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.drafts.get('conversation-a')?.text).toBe('New edited draft');
  expect(mock.setDraft).not.toHaveBeenCalled();
});

it('fences A queue completion after switching through B to C and preserves edits', async () => {
  const key = activeConversation();
  let finish!: (receipt: CommandReceipt) => void;
  mock.intent.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Queue message' }));
  });
  const saved = commandReceipts.read(key)!;
  mock.drafts.set('conversation-a', {
    text: 'A edited while pending',
    attachments: [],
  });
  await mock.selectConversation('conversation-b');
  await mock.selectConversation('conversation-c');
  mock.drafts.set('conversation-c', { text: 'C draft', attachments: [] });
  await act(async () => {
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  await act(async () => {
    finish({
      command_id: saved.commandId,
      conversation_id: 'conversation-a',
      submission_id: saved.steeringId!,
      status: 'accepted',
    });
  });
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.setDraft).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-a')?.text).toBe(
    'A edited while pending',
  );
  expect(mock.drafts.get('conversation-c')?.text).toBe('C draft');
  expect(
    screen.queryByRole('button', { name: 'Check if it’s waiting' }),
  ).not.toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('retains an absent queue receipt until an explicit review, without creating another command', async () => {
  const key = activeConversation(),
    saved = { commandId: crypto.randomUUID(), steeringId: crypto.randomUUID() };
  commandReceipts.reserve(key, saved);
  mock.receipt.mockRejectedValue({ code: 'not_found' });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(
      screen.getByRole('button', { name: 'Check if it’s waiting' }),
    );
  });
  expect(mock.intent).not.toHaveBeenCalled();
  expect(commandReceipts.read(key)).toEqual(saved);
  fireEvent.click(screen.getByRole('button', { name: 'Stop checking' }));
  expect(mock.open.mock.calls.at(-1)?.[0].description).toContain(
    'sending it again could make it appear twice',
  );
  await act(async () => {
    mock.open.mock.calls.at(-1)?.[0].onConfirm();
  });
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-a')?.text).toBe('Original queued draft');
});

it('offers media retry after a failed download and releases its object URL on unmount', async () => {
  mock.download
    .mockRejectedValueOnce(new TypeError('fixture disconnected'))
    .mockResolvedValueOnce(new Blob(['image']));
  const create = vi
    .spyOn(URL, 'createObjectURL')
    .mockReturnValue('blob:synthetic-result');
  const revoke = vi
    .spyOn(URL, 'revokeObjectURL')
    .mockImplementation(() => undefined);
  const rendered = render(<Media reference="fixture-media" mime="image/png" />);
  expect(
    await screen.findByRole('button', { name: 'Retry generated result' }),
  ).toBeInTheDocument();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Retry generated result' }),
    ),
  );
  expect(screen.getByAltText('Generated result')).toHaveAttribute(
    'src',
    'blob:synthetic-result',
  );
  expect(
    screen.getByRole('group', { name: 'Generated result' }),
  ).toBeInTheDocument();
  expect(mock.download).toHaveBeenCalledTimes(2);
  rendered.unmount();
  expect(revoke).toHaveBeenCalledWith('blob:synthetic-result');
  create.mockRestore();
  revoke.mockRestore();
});

it('recovers lost New chat response using the saved command ID across remount without creating twice', async () => {
  mock.intent.mockRejectedValue(new TypeError('Fixture lost response'));
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  });
  const identity = mock.intent.mock.calls[0][4];
  expect(
    sessionStorage.getItem(
      `row-bot.new-chat.${mock.state.handshake.instance_id}`,
    ),
  ).toBe(identity);
  rendered.unmount();
  mock.receipt.mockResolvedValue({
    command_id: identity,
    status: 'completed',
    conversation_id: 'created-conversation',
  });
  await act(async () => {
    conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  });
  expect(mock.receipt).toHaveBeenCalledWith(identity);
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.navigate).toHaveBeenCalledWith(
    '/conversations/created-conversation',
  );
  expect(
    sessionStorage.getItem(
      `row-bot.new-chat.${mock.state.handshake.instance_id}`,
    ),
  ).toBeNull();
});

it('owns the new draft before navigation while the initial conversation read is pending', async () => {
  mock.state.selectedConversationId = 'conversation-a';
  mock.state.conversation = {
    id: 'conversation-a',
    title: 'Conversation A',
    revision: '1',
    pinned: false,
  };
  mock.drafts.set('conversation-a', {
    text: 'Retained A draft',
    attachments: [],
  });
  mock.intent.mockImplementation(async (...args: unknown[]) => ({
    command_id: args[4],
    status: 'completed',
    conversation_id: 'conversation-b',
  }));
  let finishOpen!: () => void;
  mock.selectConversation.mockImplementation((id: string) => {
    mock.version++;
    mock.state.selectedConversationId = id;
    mock.state.conversation = null;
    mock.state.loadingConversation = true;
    return new Promise<void>((resolve) => {
      finishOpen = () => {
        mock.state.conversation = {
          id,
          title: id,
          revision: '1',
          pinned: false,
        };
        mock.state.loadingConversation = false;
        resolve();
      };
    });
  });
  const navigationOwners: (string | null)[] = [];
  mock.navigate.mockImplementationOnce(() => {
    navigationOwners.push(mock.state.selectedConversationId);
  });
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }));
  });
  expect(navigationOwners).toEqual(['conversation-b']);
  expect(mock.state.loadingConversation).toBe(true);
  const input = screen.getByRole('textbox', { name: 'Message' });
  fireEvent.change(input, {
    target: { value: 'Typed before B finishes opening' },
  });
  expect(mock.drafts.get('conversation-b')?.text).toBe(
    'Typed before B finishes opening',
  );
  expect(mock.drafts.get('conversation-a')?.text).toBe('Retained A draft');
  await act(async () => {
    finishOpen();
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(input).toHaveValue('Typed before B finishes opening');
  expect(mock.intent).toHaveBeenCalledTimes(1);
});

/** An earlier press whose answer never came back to this page. */
function leftReceipt() {
  const identity = crypto.randomUUID();
  const key = `row-bot.new-chat.${mock.state.handshake.instance_id}`;
  sessionStorage.setItem(key, identity);
  return { identity, key };
}
/** Creates make `made`, and submits are accepted. */
function answersCommands(made: string) {
  mock.intent.mockImplementation(
    async (target, type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: target ?? made,
      ...(type === 'conversation.submit'
        ? { submission_id: payload.submission_id, status: 'accepted' }
        : { status: 'completed' }),
    }),
  );
}
const created = () =>
  mock.intent.mock.calls.filter(([, type]) => type === 'conversation.create');
const press = (name: string) =>
  act(async () => fireEvent.click(screen.getByRole('button', { name })));

it.each([
  ['at work', chatAs('old-chat', { rows: 2 })],
  ['named after its first message', chatAs('old-chat', { title: 'Trip' })],
])(
  'a message from Home starts its own chat when the one an earlier press made is %s',
  async (_how, asRowBotHasIt) => {
    const { identity, key } = leftReceipt();
    mock.receipt.mockResolvedValue({
      command_id: identity,
      status: 'completed',
      conversation_id: 'old-chat',
    });
    mock.readConversation.mockResolvedValue(asRowBotHasIt);
    mock.drafts.set('old-chat', { text: '', attachments: [] });
    answersCommands('own-chat');
    await act(async () => conversation());

    await press('Ask from Home');

    expect(created()).toHaveLength(1);
    expect(created()[0][4]).not.toBe(identity);
    expect(mock.navigate).toHaveBeenCalledExactlyOnceWith(
      '/conversations/own-chat',
    );
    expect(mock.drafts.get('own-chat')?.text).toBe('Plan my week');
    expect(mock.drafts.get('old-chat')?.text).toBe('');
    expect(sessionStorage.getItem(key)).toBeNull();
  },
);

it('a message from Home starts its own chat when this page’s list still shows a chat at work as new', async () => {
  mock.state.selectedConversationId = null;
  answersCommands('first-chat');
  await act(async () => conversation());
  await press('New chat');
  mock.state.selectedConversationId = 'conversation-a';
  mock.state.conversations = [
    { id: 'first-chat', title: 'New conversation' } as ConversationRow,
  ];
  mock.readConversation.mockResolvedValue(chatAs('first-chat', { rows: 1 }));
  answersCommands('own-chat');

  await press('Ask from Home');

  expect(created()).toHaveLength(2);
  expect(mock.navigate).toHaveBeenLastCalledWith('/conversations/own-chat');
  expect(mock.drafts.has('first-chat')).toBe(false);
});

it('runs a New chat Row-Bot never got under its own id, so a late one can’t make two', async () => {
  const { identity, key } = leftReceipt();
  mock.receipt.mockRejectedValue({ code: 'not_found' });
  answersCommands('own-chat');
  await act(async () => conversation());

  await press('Ask from Home');

  expect(created().map((call) => call[4])).toEqual([identity]);
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/own-chat');
  expect(sessionStorage.getItem(key)).toBeNull();
});

it('keeps a message on Home with a clear line when its new chat can’t be confirmed, and Try again makes one chat', async () => {
  setHomeDraft('Plan my week');
  mock.intent.mockRejectedValueOnce(new TypeError('Fixture lost response'));
  await act(async () => conversation());

  await press('Ask from Home');

  expect(screen.getByRole('alert')).toHaveTextContent(
    "Row-Bot couldn't confirm the new chat was made. Your message is kept on Home.",
  );
  expect(mock.navigate).not.toHaveBeenCalled();
  mock.receipt.mockResolvedValue({
    command_id: created()[0][4],
    status: 'completed',
    conversation_id: 'own-chat',
  });
  await press('Try again');
  expect(created()).toHaveLength(1);
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/own-chat');
  expect(mock.drafts.get('own-chat')?.text).toBe('Plan my week');
  expect(screen.queryByRole('alert')).toBeNull();
});

/** Asks from Home, goes elsewhere while the chat is made, then lets its answer come. */
async function leavesWhileMade() {
  let finish!: () => void;
  mock.intent.mockImplementationOnce(
    (_target, _type, _payload, _revision, commandId) =>
      new Promise((resolve) => {
        finish = () =>
          resolve({
            command_id: commandId,
            status: 'completed',
            conversation_id: 'own-chat',
          });
      }),
  );
  await act(async () => conversation());
  await press('Ask from Home');
  // The address says Chats; the page itself is still being drawn.
  const before = window.location.href;
  window.history.pushState(null, '', '/library');
  onTestFinished(() => window.history.replaceState(null, '', before));
  await act(async () => finish());
}

it('sends a message from Home in its own chat when the person goes elsewhere meanwhile, without taking them there', async () => {
  answersCommands('own-chat');
  await leavesWhileMade();

  expect(
    mock.intent.mock.calls.map(([target, type]) => [target, type]),
  ).toEqual([
    [null, 'conversation.create'],
    ['own-chat', 'conversation.submit'],
  ]);
  expect(mock.intent.mock.calls[1][2]).toMatchObject({ text: 'Plan my week' });
  expect(mock.navigate).not.toHaveBeenCalled();
  expect(mock.notify.mock.calls[0][0]).toBe(
    'Row-Bot is answering in a new chat',
  );
  mock.notify.mock.calls[0][2].onAction();
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/own-chat');
  // Nothing is left to open that chat again for a later message.
  expect(sessionStorage.length).toBe(0);
});

it('leaves the message waiting in its own chat when it can’t be sent from elsewhere', async () => {
  const chat = chatAs('own-chat');
  chat.workspace.actions[0].ready = false;
  mock.readConversation.mockResolvedValue(chat);
  answersCommands('own-chat');
  await leavesWhileMade();

  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.drafts.get('own-chat')?.text).toBe('Plan my week');
  expect(mock.notify.mock.calls[0][0]).toBe(
    'Your message is waiting in a new chat',
  );
});

it('keeps an earlier press’s receipt when Row-Bot can’t say what became of it', async () => {
  const { identity, key } = leftReceipt();
  mock.receipt.mockRejectedValue({ code: 'action_denied' });
  answersCommands('own-chat');
  await act(async () => conversation());
  act(() => setHomeDraft('Plan my week'));

  await press('Ask from Home');

  expect(created()).toHaveLength(0);
  expect(sessionStorage.getItem(key)).toBe(identity);
  expect(screen.getByRole('alert')).toHaveTextContent(
    'Your message is kept on Home.',
  );
  expect(homeDraft()).toBe('Plan my week');
});

it('a message from elsewhere Row-Bot didn’t confirm is in its own chat’s composer', async () => {
  setHomeDraft('Plan my week');
  mock.intent.mockImplementation(async () => {
    throw new TypeError('Fixture lost response');
  });
  await leavesWhileMade();

  expect(mock.drafts.get('own-chat')?.text).toBe('Plan my week');
  expect(homeDraft()).toBe('');
  expect(mock.notify.mock.calls[0][0]).toBe(
    "Row-Bot couldn't confirm your message arrived",
  );
});

/** Row-Bot can be reached again, and a moment passes. */
async function comesBack(rendered: ReturnType<typeof conversation>) {
  await act(async () => {
    mock.state.status = 'ready';
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  await act(async () => vi.advanceTimersByTimeAsync(1_100));
}
/** Presses while the line drops: the first command never arrives. */
async function lineDrops(pressed: () => Promise<unknown>) {
  onTestFinished(() => {
    mock.state.status = 'ready';
    vi.useRealTimers();
  });
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  vi.useFakeTimers();
  mock.receipt.mockRejectedValue({ code: 'not_found' });
  mock.intent.mockImplementationOnce(async () => {
    throw new TypeError('Failed to fetch');
  });
  await pressed();
  await act(async () => {
    mock.state.status = 'reconnecting';
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  return rendered;
}

const asksFromHome = () => {
  act(() => setHomeDraft('Plan my week'));
  return press('Ask from Home');
};

it('starts the chat of a message from Home by itself once the line is back, under the id of the lost press (U37)', async () => {
  answersCommands('own-chat');
  const rendered = await lineDrops(asksFromHome);
  expect(screen.getByRole('alert')).toHaveTextContent(
    'It goes by itself once Row-Bot can be reached again, unless you change it.',
  );

  await comesBack(rendered);

  const [lost, again] = created();
  expect(created()).toHaveLength(2);
  expect(again).toEqual(lost);
  expect(mock.navigate).toHaveBeenCalledExactlyOnceWith(
    '/conversations/own-chat',
  );
  expect(homeDraft()).toBe('');
  expect(screen.queryByRole('alert')).toBeNull();
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(created()).toHaveLength(2);
});

it('sends a message from Home that found no line at all once it is back (U37)', async () => {
  mock.state.status = 'reconnecting';
  const rendered = await lineDrops(asksFromHome);
  expect(mock.intent).not.toHaveBeenCalled();
  mock.intent.mockReset();
  answersCommands('own-chat');

  await comesBack(rendered);

  expect(created()).toHaveLength(1);
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/own-chat');
});

it.each(['', 'Plan my month'])(
  'leaves a message changed to “%s” meanwhile on Home, for the person to send (U37)',
  async (changed) => {
    answersCommands('own-chat');
    const rendered = await lineDrops(asksFromHome);
    act(() => setHomeDraft(changed));

    await comesBack(rendered);
    await act(async () => vi.advanceTimersByTimeAsync(60_000));

    expect(created()).toHaveLength(1);
    expect(homeDraft()).toBe(changed);
  },
);

it('sends a chat’s message again by itself under the same ids once the line is back (U37)', async () => {
  const key = idleConversation();
  answersCommands('unused');
  const rendered = await lineDrops(() => press('Send'));
  const claim = commandReceipts.read(key)!;
  // A page opened after this one would know whose text is in the box.
  const mine = ['conversation-a', claim.commandId];
  expect(mock.sendingBack.mock.calls).toEqual([mine]);
  expect(mock.releaseSending).not.toHaveBeenCalled();

  await comesBack(rendered);

  expect(mock.releaseSending).toHaveBeenCalledWith(...mine);
  const sends = mock.intent.mock.calls;
  expect(sends).toHaveLength(2);
  expect(sends[1].slice(0, 5)).toEqual(sends[0].slice(0, 5));
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.drafts.get('conversation-a')?.text).toBe('');
});

it('sends a chat’s message by itself when the line went between the press and its sending (U37)', async () => {
  idleConversation();
  answersCommands('unused');
  const known = mock.state.handshake;
  onTestFinished(() => void (mock.state.handshake = known));
  mock.controlsSettled.mockImplementationOnce(async () => {
    mock.state.status = 'disconnected';
    mock.state.handshake = null as never;
  });
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  vi.useFakeTimers();
  onTestFinished(() => {
    mock.state.status = 'ready';
    vi.useRealTimers();
  });
  mock.receipt.mockRejectedValue({ code: 'not_found' });
  await press('Send');
  expect(mock.intent).not.toHaveBeenCalled();

  mock.state.handshake = known;
  await comesBack(rendered);

  expect(mock.intent).toHaveBeenCalledOnce();
  expect(mock.drafts.get('conversation-a')?.text).toBe('');
});

it.each([
  [
    'with Row-Bot open all the time',
    (ms: number) => vi.advanceTimersByTime(ms),
  ],
  [
    'on a laptop that slept, its timers with it',
    (ms: number) => vi.setSystemTime(Date.now() + ms),
  ],
])(
  'leaves a message from Home there when the line is back over ten minutes later, %s (U37)',
  async (_how, passes) => {
    answersCommands('own-chat');
    const rendered = await lineDrops(asksFromHome);
    await act(async () => passes(10 * 60_000 + 1_000));

    await comesBack(rendered);
    await act(async () => vi.advanceTimersByTimeAsync(60_000));

    expect(created()).toHaveLength(1);
    expect(homeDraft()).toBe('Plan my week');
    const said = screen.getByRole('alert');
    expect(said).toHaveTextContent('Your message is kept on Home.');
    expect(said).not.toHaveTextContent('by itself');

    await press('Try again');

    expect(created()).toHaveLength(2);
    expect(created()[1]).toEqual(created()[0]);
    expect(mock.navigate).toHaveBeenCalledExactlyOnceWith(
      '/conversations/own-chat',
    );
    expect(homeDraft()).toBe('');
  },
);

it('stops promising that a message from Home goes by itself after ten minutes without a line (U37)', async () => {
  answersCommands('own-chat');
  await lineDrops(asksFromHome);
  await act(async () => vi.advanceTimersByTimeAsync(9 * 60_000));
  expect(screen.getByRole('alert')).toHaveTextContent('It goes by itself');

  await act(async () => vi.advanceTimersByTimeAsync(61_000));

  expect(screen.getByRole('alert')).not.toHaveTextContent('by itself');
  expect(screen.getByRole('button', { name: 'Try again' })).toBeVisible();
});

it('counts the ten minutes from the press, not from the last try (U37)', async () => {
  answersCommands('own-chat');
  const rendered = await lineDrops(asksFromHome);
  await act(async () => vi.advanceTimersByTimeAsync(9 * 60_000));
  mock.intent.mockImplementationOnce(async () => {
    throw new TypeError('Failed to fetch');
  });
  await comesBack(rendered);
  expect(created()).toHaveLength(2);
  await act(async () => {
    mock.state.status = 'reconnecting';
    rendered.rerender(<Conversation onPanel={vi.fn()} />);
  });
  await act(async () => vi.advanceTimersByTimeAsync(2 * 60_000));

  await comesBack(rendered);

  expect(created()).toHaveLength(2);
  expect(homeDraft()).toBe('Plan my week');
});

it('keeps a chat’s message in the box when the line is back over ten minutes later, and Send sends it once (U37)', async () => {
  const key = idleConversation();
  const text = mock.drafts.get('conversation-a')!.text;
  answersCommands('unused');
  const rendered = await lineDrops(() => press('Send'));
  await act(async () => vi.advanceTimersByTimeAsync(11 * 60_000));

  await comesBack(rendered);
  await act(async () => vi.advanceTimersByTimeAsync(60_000));

  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.drafts.get('conversation-a')?.text).toBe(text);
  expect(commandReceipts.read(key)).toBeNull();
  expect(screen.getByRole('alert')).toHaveTextContent('nothing was sent');

  await press('Send');

  expect(mock.intent).toHaveBeenCalledTimes(2);
  expect(mock.drafts.get('conversation-a')?.text).toBe('');
});

it.each([
  ['a reply button’s tap', { message_id: 'reply-1', label: 'Yes' }],
  ['a card’s Buy', { buy: true as const }],
])(
  'sends %s again by itself within ten minutes, and never later (U37)',
  async (_what, tapped) => {
    for (const [wait, sends] of [
      [9 * 60_000, 2],
      [11 * 60_000, 1],
    ]) {
      mock.intent.mockReset();
      idleConversation();
      answersCommands('unused');
      const rendered = await lineDrops(async () => {
        await act(async () => {
          expect(sendPrompt('conversation-a', 'Yes please', tapped)).toBe(true);
        });
      });
      await act(async () => vi.advanceTimersByTimeAsync(wait));

      await comesBack(rendered);
      await act(async () => vi.advanceTimersByTimeAsync(60_000));

      expect(mock.intent).toHaveBeenCalledTimes(sends);
      rendered.unmount();
      vi.useRealTimers();
      mock.state.status = 'ready';
    }
  },
);

it('never sends a chat’s message again once its text was changed (U37)', async () => {
  const key = idleConversation();
  answersCommands('unused');
  const rendered = await lineDrops(() => press('Send'));
  mock.drafts.set('conversation-a', {
    text: 'Something else',
    attachments: [],
  });

  await comesBack(rendered);
  await act(async () => vi.advanceTimersByTimeAsync(60_000));

  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(commandReceipts.read(key)).not.toBeNull();
  expect(mock.drafts.get('conversation-a')?.text).toBe('Something else');
  expect(screen.getByRole('button', { name: 'Stop checking' })).toBeVisible();
});

it('finds out without a press about a message from before a reload, which Row-Bot was still taking in (U37)', async () => {
  const key = idleConversation();
  const claim = {
    commandId: crypto.randomUUID(),
    steeringId: crypto.randomUUID(),
  };
  commandReceipts.reserve(key, claim);
  mock.receipt.mockRejectedValueOnce({ code: 'not_found' });
  mock.receipt.mockResolvedValue({
    command_id: claim.commandId,
    conversation_id: 'conversation-a',
    status: 'accepted',
  });
  vi.useFakeTimers();
  onTestFinished(() => void vi.useRealTimers());
  await act(async () => conversation());
  expect(
    screen.getByRole('button', { name: 'Check if it was sent' }),
  ).toBeVisible();

  await act(async () => vi.advanceTimersByTimeAsync(20_100));

  expect(screen.queryByRole('alert')).toBeNull();
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.intent).not.toHaveBeenCalled();
});

it('doesn’t send the box’s text when it is a message that arrived after all (U37)', async () => {
  idleConversation();
  mock.arrivedMeanwhile.mockResolvedValueOnce(true);
  await act(async () => conversation());

  await press('Send');

  expect(mock.arrivedMeanwhile).toHaveBeenCalledWith('conversation-a');
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.notify.mock.calls[0][0]).toContain('already arrived');
});

it('finds a message that did arrive by its receipt, never sending it again (U37)', async () => {
  const key = idleConversation();
  const rendered = await lineDrops(() => press('Send'));
  const { commandId, steeringId } = commandReceipts.read(key)!;
  mock.receipt.mockResolvedValue({
    command_id: commandId,
    conversation_id: 'conversation-a',
    submission_id: steeringId,
    status: 'accepted',
  });

  await comesBack(rendered);

  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(commandReceipts.read(key)).toBeNull();
  expect(mock.drafts.get('conversation-a')?.text).toBe('');
});

it('says so when New chat is pressed while Row-Bot is out of reach', async () => {
  const { status } = mock.state;
  mock.state.status = 'reconnecting';
  await act(async () => conversation());

  await press('Ask from Home');
  mock.state.status = status;

  expect(screen.getByRole('alert')).toHaveTextContent(
    "Row-Bot isn't connected right now. Your message is kept on Home.",
  );
  expect(mock.intent).not.toHaveBeenCalled();
});

it('opens nothing over the chat the person went to, and New chat opens the one it made next', async () => {
  let finish!: (result: CommandReceipt) => void;
  mock.intent.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  await act(async () => {
    conversation();
  });
  await press('New chat');
  mock.version += 2;
  mock.state.selectedConversationId = 'conversation-c';
  await act(async () =>
    finish({
      command_id: mock.intent.mock.calls[0][4],
      status: 'completed',
      conversation_id: 'created-conversation',
    }),
  );
  expect(mock.navigate).not.toHaveBeenCalled();
  mock.state.conversations = [
    {
      id: 'created-conversation',
      title: 'New conversation',
    } as ConversationRow,
  ];
  await press('New chat');
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.navigate).toHaveBeenCalledWith(
    '/conversations/created-conversation',
  );
});

it('admits only one New chat action across rapid shared-owner requests', async () => {
  let finish!: (result: CommandReceipt) => void;
  mock.intent.mockImplementation(
    () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
  );
  await act(async () => conversation());
  await act(async () => {
    const button = screen.getByRole('button', { name: 'New chat' });
    fireEvent.click(button);
    fireEvent.click(button);
  });
  expect(mock.intent).toHaveBeenCalledTimes(1);
  await act(async () =>
    finish({
      command_id: mock.intent.mock.calls[0][4],
      status: 'completed',
      conversation_id: 'created-once',
    }),
  );
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/created-once');
});

it('fences a search hit when A history resolves after selection has moved through B to C', async () => {
  mock.state.search = {
    items: [
      {
        conversation_id: 'conversation-a',
        title: 'A hit',
        message_id: 'message-a',
        row_id: 'user:message-a',
        excerpt: 'Needle',
        checkpoint_revision: '1',
      },
    ],
    has_more: false,
    next_cursor: null,
    revision: 'library-1',
    scanned_messages: 1,
  };
  let finish!: () => void;
  mock.showHistory.mockImplementation(
    () =>
      new Promise<void>((resolve) => {
        finish = resolve;
      }),
  );
  await act(async () => {
    render(<SearchConversations />);
  });
  expect(
    screen.getByRole('list', { name: 'Conversation search results' }),
  ).toBeVisible();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'A hit Needle' }));
  });
  expect(mock.showHistory).toHaveBeenCalledWith('message-a');
  await mock.selectConversation('conversation-b');
  await mock.selectConversation('conversation-c');
  await act(async () => {
    finish();
  });
  expect(mock.navigate).not.toHaveBeenCalled();
  expect(mock.close).not.toHaveBeenCalled();
  expect(mock.state.selectedConversationId).toBe('conversation-c');
});

it('renders a folded create_chart result with its parent message (B4)', async () => {
  activeConversation();
  mock.state.projection = {
    ...mock.state.projection!,
    rows: [
      {
        id: 'assistant:checkpoint:a',
        message_id: 'a',
        role: 'assistant',
        blocks: [{ type: 'text', text: 'Charting the numbers now.' }],
        tool_call_ids: ['call-chart'],
      },
      {
        id: 'tool:checkpoint:b',
        message_id: 'b',
        role: 'tool',
        tool_call_id: 'call-chart',
        trace_parent_id: 'assistant:checkpoint:a',
        blocks: [
          {
            id: 'block:chart',
            type: 'chart',
            figure_json: '{"data":[],"layout":{}}',
            text: 'Sample revenue vs costs',
          },
        ],
      },
    ],
  } as unknown as Snapshot;
  await act(async () => {
    conversation();
  });
  const message = screen.getByRole('article', { name: 'Row-Bot message' });
  expect(
    within(message).getByText('Sample revenue vs costs', {
      selector: '.rich-block-title',
    }),
  ).toBeVisible();
  // Named once: the header, not a caption repeating it under the chart.
  expect(message.querySelector('figcaption')).toBeNull();
  expect(
    screen.queryByRole('article', { name: 'Tool result message' }),
  ).toBeNull();
});

it('opens details on demand below 940px and gives them a rail again only from 980px (U3)', () => {
  // A 1024px window with the sidebar open: the transcript keeps the width.
  expect(isNarrowChat(760, false)).toBe(true);
  expect(isNarrowChat(960, false)).toBe(false);
  // Hysteresis: a narrow chat stays narrow until it is clearly wide.
  expect(isNarrowChat(960, true)).toBe(true);
  expect(isNarrowChat(980, true)).toBe(false);
});

it('says so when an attached image cannot be seen and offers a vision model (decision 11)', async () => {
  idleConversation();
  mock.state.workspace!.model_status = {
    state: 'ready',
    local: false,
    sees_images: false,
  };
  mock.drafts.set('conversation-a', {
    text: 'What is in this picture?',
    attachments: [
      {
        attachment_ref: 'attachment-photo',
        name: 'photo.png',
        mime_type: 'image/png',
        size_bytes: 1024,
        revision: '1',
      },
    ],
  } as never);
  await act(async () => conversation());
  expect(screen.getByText(/can't see images\./)).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', { name: 'Choose a vision model' }),
  );
  expect(mock.navigate).toHaveBeenCalledWith('/settings/models#vision-model');
});

it('names the endpoint setting when Row-Bot can’t tell if its model sees images', async () => {
  idleConversation();
  mock.state.workspace!.model_status = {
    state: 'ready',
    local: true,
    sees_images: false,
    vision_endpoint_id: 'my server',
  };
  mock.drafts.set('conversation-a', {
    text: 'What is in this picture?',
    attachments: [
      {
        attachment_ref: 'attachment-photo',
        name: 'photo.png',
        mime_type: 'image/png',
        size_bytes: 1024,
        revision: '1',
      },
    ],
  } as never);
  await act(async () => conversation());
  expect(screen.queryByText(/can't see images/)).toBeNull();
  expect(
    screen.getByText(/^Row-Bot can't tell if .+ sees images\. If it does/),
  ).toHaveTextContent(/turn on Vision input for its endpoint\.$/);
  expect(
    screen.getByRole('button', { name: 'Choose a vision model' }),
  ).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Open endpoint' }));
  expect(mock.navigate).toHaveBeenCalledWith(
    '/settings/models?vision-input=my%20server',
  );
});

it('offers the fix that matches why the model cannot answer', async () => {
  idleConversation();
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  mock.state.workspace!.model_status = {
    state: 'unavailable',
    reason: "Ollama isn't running",
    fix: 'reconnect',
    local: true,
  };
  await act(async () => conversation());
  expect(
    screen.getByText(/The model is unavailable: Ollama isn't running\./),
  ).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }));
  expect(mock.navigate).toHaveBeenCalledWith(
    '/settings/models?provider=fixture',
  );
});

it('says why the model cannot answer on Choose another model, too', async () => {
  idleConversation();
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  const reason =
    "This server didn't pass Row-Bot's check. Probe it again in Settings › Models";
  mock.state.workspace!.model_status = {
    state: 'unavailable',
    reason,
    fix: 'choose',
    local: true,
  };
  await act(async () => conversation());
  const choose = screen.getByRole('button', { name: 'Choose another model' });
  expect(choose).toHaveAccessibleDescription(`Unavailable — ${reason}`);
  act(() => choose.focus());
  expect(await screen.findByRole('tooltip')).toHaveTextContent(
    `Unavailable — ${reason}`,
  );
});

it('says why Enter sent nothing, in the refused-send banner with its fix (I15)', async () => {
  idleConversation();
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  mock.state.workspace!.model_status = {
    state: 'unavailable',
    reason: "It can't use tools; switch to Chat only or choose another model",
    fix: 'choose',
    local: false,
  };
  mock.drafts.set('conversation-a', {
    text: 'Read example.com',
    attachments: [],
  });
  await act(async () => conversation());
  expect(screen.queryByRole('alert')).toBeNull();
  const box = screen.getByRole('textbox', { name: 'Message' });
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
  const shown = screen.getAllByRole('alert');
  expect(shown).toHaveLength(1);
  expect(shown[0]).toHaveTextContent(
    "It can't use tools; switch to Chat only or choose another model. Nothing was sent; your message is kept.",
  );
  expect(
    within(shown[0]).getByRole('button', { name: 'Choose a model' }),
  ).toBeVisible();
  expect(mock.intent).not.toHaveBeenCalled();
  expect(box).toHaveValue('Read example.com');
});

it('sends the first message while its model is being checked', async () => {
  idleConversation();
  markFirstChat();
  mock.state.workspace!.actions = [{ action: 'send', ready: true }];
  mock.state.workspace!.model_status = {
    state: 'checking',
    reason: 'Row-Bot is checking this model. You can send your message now',
    fix: null,
    local: true,
  };
  mock.intent.mockImplementation(
    async (target, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: target,
      submission_id: payload.submission_id,
      status: 'accepted',
    }),
  );
  await act(async () => conversation());
  expect(
    screen.queryByRole('button', { name: 'Choose another model' }),
  ).toBeNull();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: /What can you do for me/ }),
    ),
  );
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.submit',
    expect.objectContaining({ text: 'What can you do for me?' }),
    expect.anything(),
    expect.anything(),
    expect.anything(),
  );
  expect(screen.queryByRole('alert')).toBeNull();
});

it('keeps the first message to press again when it could not go', async () => {
  idleConversation();
  markFirstChat();
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  mock.state.workspace!.model_status = {
    state: 'unavailable',
    reason: "Ollama isn't running",
    fix: 'reconnect',
    local: true,
  };
  await act(async () => conversation());
  const first = () =>
    screen.getByRole('button', { name: /What can you do for me/ });
  await act(async () => fireEvent.click(first()));
  expect(screen.getByRole('alert')).toHaveTextContent("Ollama isn't running");
  expect(first()).toBeVisible();
});

it('offers to sign in again when the account behind the model stopped working', async () => {
  idleConversation();
  mock.state.workspace!.controls!.model_selection!.provider_id = 'codex';
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  mock.state.workspace!.model_status = {
    state: 'unavailable',
    reason: "ChatGPT isn't connected",
    fix: 'reconnect',
  };
  await act(async () => conversation());
  fireEvent.click(screen.getByRole('button', { name: 'Sign in again' }));
  expect(mock.navigate).toHaveBeenCalledWith('/settings/models?provider=codex');
});

it('sends while the model is unavailable when the backup model answers (#140)', async () => {
  idleConversation();
  // The server says a backup answers: send stays ready.
  mock.state.workspace!.actions = [{ action: 'send', ready: true }];
  mock.state.workspace!.model_status = {
    state: 'unavailable',
    reason: "Ollama isn't running",
    fix: 'reconnect',
    local: true,
    backup_name: 'GPT-6.1-Sol',
  };
  mock.drafts.set('conversation-a', { text: 'Plan my day', attachments: [] });
  await act(async () => conversation());
  expect(
    screen.getByText(
      "fixture/model isn't available, so GPT-6.1-Sol will answer.",
    ),
  ).toBeVisible();
  expect(screen.queryByRole('button', { name: 'Reconnect' })).toBeNull();
  expect(screen.queryByText(/The model is unavailable/)).toBeNull();
  expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled();
});

it('offers Reconnect as before when no backup answers (#140)', async () => {
  idleConversation();
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  mock.state.workspace!.model_status = {
    state: 'unavailable',
    reason: "Ollama isn't running",
    fix: 'reconnect',
    local: true,
    backup_name: '',
  };
  await act(async () => conversation());
  expect(screen.getByRole('button', { name: 'Reconnect' })).toBeVisible();
  expect(screen.queryByText(/will answer\./)).toBeNull();
});

function uploaded(file: File) {
  return {
    attachment_ref: `conversation-a:${file.name}`,
    name: file.name,
    mime_type: file.type,
    size_bytes: file.size,
    revision: '1',
  };
}

it('attaches a pasted screenshot with a readable name (parity row 1)', async () => {
  idleConversation();
  mock.upload.mockImplementation(async (_id: string, file: File) =>
    uploaded(file),
  );
  conversation();
  const composer = screen.getByRole('textbox', { name: 'Message' });
  const shot = new File([new Uint8Array([137, 80, 78, 71])], 'image.png', {
    type: 'image/png',
  });
  await act(async () => {
    fireEvent.paste(composer, {
      clipboardData: { files: [shot], getData: () => '' },
    });
  });
  expect(mock.upload).toHaveBeenCalledOnce();
  const sent = mock.upload.mock.calls[0][1] as File;
  expect(sent.name).toMatch(/^Pasted image \d{4}-\d{2}-\d{2} [\d.]+\.png$/);
  expect(mock.drafts.get('conversation-a')?.attachments).toHaveLength(1);
});

it('attaches several dropped files and names the one over the limit (U18)', async () => {
  idleConversation();
  mock.upload.mockImplementation(async (_id: string, file: File) =>
    uploaded(file),
  );
  const { container } = conversation();
  const field = container.querySelector('.composer-field')!;
  const small = new File(['notes'], 'notes.txt', { type: 'text/plain' });
  const other = new File(['more'], 'more.txt', { type: 'text/plain' });
  const huge = new File(['x'], 'film.mov', { type: 'video/quicktime' });
  Object.defineProperty(huge, 'size', { value: 240 * 1024 * 1024 });
  const dataTransfer = { types: ['Files'], files: [small, other, huge] };
  fireEvent.dragEnter(field, { dataTransfer });
  expect(field).toHaveAttribute('data-dragging', 'true');
  expect(container.querySelector('.composer-drop')).toHaveTextContent(
    'Drop to attach · up to 200 MB each',
  );
  await act(async () => {
    fireEvent.drop(field, { dataTransfer });
  });
  expect(field).not.toHaveAttribute('data-dragging');
  expect(mock.upload.mock.calls.map((call) => (call[1] as File).name)).toEqual([
    'notes.txt',
    'more.txt',
  ]);
  expect(
    screen.getByText(/“film.mov” is 240 MB; files can be up to 200 MB./),
  ).toBeVisible();
});

it('shows each dropped file uploading on its own tile, a failure there, and Retry (B232)', async () => {
  idleConversation();
  let report!: (sent: number) => void;
  let finish!: (value: ReturnType<typeof uploaded>) => void;
  const notes = new File(['notes'], 'notes.txt', { type: 'text/plain' });
  const draft = new File(['draft'], 'draft.txt', { type: 'text/plain' });
  mock.upload
    .mockImplementationOnce(
      (_id: string, _file: File, _signal: AbortSignal, progress) => {
        report = progress;
        return new Promise((resolve) => (finish = resolve));
      },
    )
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    .mockImplementationOnce(async (_id: string, file: File) => uploaded(file));
  const { container } = conversation();
  await act(async () => {
    fireEvent.drop(container.querySelector('.composer-field')!, {
      dataTransfer: { types: ['Files'], files: [notes, draft] },
    });
  });
  const list = screen.getByRole('list', { name: 'Attachments' });
  act(() => report(3));
  expect(
    within(list).getByRole('progressbar', { name: 'Uploading notes.txt' }),
  ).toHaveAttribute('aria-valuenow', '60');
  await act(async () => finish(uploaded(notes)));
  expect(await within(list).findByRole('alert')).toHaveTextContent(
    /^Couldn’t upload draft\.txt\./,
  );
  expect(
    within(list).getByRole('button', { name: 'Preview notes.txt' }),
  ).toBeVisible();
  expect(mock.drafts.get('conversation-a')?.attachments).toMatchObject([
    { name: 'notes.txt' },
  ]);
  const retry = within(list).getByRole('button', { name: 'Retry draft.txt' });
  await waitFor(() => expect(retry).toBeEnabled());
  await act(async () => {
    fireEvent.click(retry);
  });
  await waitFor(() =>
    expect(mock.drafts.get('conversation-a')?.attachments).toMatchObject([
      { name: 'notes.txt' },
      { name: 'draft.txt' },
    ]),
  );
  expect(within(list).queryByRole('alert')).toBeNull();
});

it('keeps a message sent with Enter while its file uploads, and says so (T60)', async () => {
  idleConversation();
  let finish!: (value: ReturnType<typeof uploaded>) => void;
  mock.upload.mockImplementationOnce(
    () => new Promise((resolve) => (finish = resolve)),
  );
  const notes = new File(['notes'], 'notes.txt', { type: 'text/plain' });
  const { container } = conversation();
  await act(async () => {
    fireEvent.drop(container.querySelector('.composer-field')!, {
      dataTransfer: { types: ['Files'], files: [notes] },
    });
  });
  const box = screen.getByRole('textbox', { name: 'Message' });
  const written = mock.drafts.get('conversation-a')!.text;
  expect(written.trim()).not.toBe('');
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
  expect(mock.notify).toHaveBeenCalledWith(
    expect.stringMatching(/^Still uploading notes\.txt\./),
  );
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-a')?.text).toBe(written);

  await act(async () => finish(uploaded(notes)));
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
  expect(mock.intent.mock.calls[0]?.[1]).toBe('conversation.submit');
});

it('asks before a message goes without a file that failed to attach (U59)', async () => {
  idleConversation();
  mock.upload.mockRejectedValueOnce({
    code: 'network_unavailable',
  });
  const notes = new File(['notes'], 'notes.txt', { type: 'text/plain' });
  const { container } = conversation();
  await act(async () => {
    fireEvent.drop(container.querySelector('.composer-field')!, {
      dataTransfer: { types: ['Files'], files: [notes] },
    });
  });
  const list = screen.getByRole('list', { name: 'Attachments' });
  expect(
    within(list).getByText('Not attached. Row-Bot couldn’t be reached.'),
  ).toBeVisible();
  const box = screen.getByRole('textbox', { name: 'Message' });
  const written = mock.drafts.get('conversation-a')!.text;
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
  const asked = mock.open.mock.calls.at(-1)![0];
  expect(asked).toMatchObject({
    kind: 'alert',
    title: 'Send without notes.txt?',
    confirmLabel: 'Send without it',
  });
  // Until that is chosen nothing goes, and the message and the tile stay.
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-a')?.text).toBe(written);
  expect(
    within(list).getByRole('button', { name: 'Retry notes.txt' }),
  ).toBeVisible();

  await act(async () => asked.onConfirm());
  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent.mock.calls[0]?.[1]).toBe('conversation.submit');
  expect(mock.intent.mock.calls[0]?.[2]).toMatchObject({
    text: written,
    attachment_refs: [],
  });
  expect(screen.queryByRole('list', { name: 'Attachments' })).toBeNull();
});

it('sends without asking once a failed file is retried or removed (U59)', async () => {
  idleConversation();
  mock.upload
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    .mockImplementationOnce(async (_id: string, file: File) => uploaded(file));
  const notes = new File(['notes'], 'notes.txt', { type: 'text/plain' });
  const { container } = conversation();
  await act(async () => {
    fireEvent.drop(container.querySelector('.composer-field')!, {
      dataTransfer: { types: ['Files'], files: [notes] },
    });
  });
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Retry notes.txt' })),
  );
  const box = screen.getByRole('textbox', { name: 'Message' });
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
  expect(mock.open).not.toHaveBeenCalled();
  expect(mock.intent.mock.calls[0]?.[2]).toMatchObject({
    attachment_refs: [uploaded(notes).attachment_ref],
  });
});

/** A chat Row-Bot answers in, or not, with a file that failed to attach. */
async function withFailedFile(answering: boolean) {
  idleConversation();
  const running = {
    rows: [],
    generation: {
      generation_id: 'run-a',
      quiesced: false,
      can_stop: true,
      status: 'running',
    },
  } as unknown as Snapshot;
  const setAnswering = (now: boolean) => {
    mock.state.projection = now ? running : null;
  };
  setAnswering(answering);
  mock.intent.mockImplementation(
    async (target, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: target,
      submission_id: payload.steering_id ?? payload.submission_id,
      status: 'accepted',
    }),
  );
  mock.upload.mockRejectedValueOnce({ code: 'network_unavailable' });
  const notes = new File(['notes'], 'notes.txt', { type: 'text/plain' });
  const rendered = conversation();
  await act(async () => {
    fireEvent.drop(rendered.container.querySelector('.composer-field')!, {
      dataTransfer: { types: ['Files'], files: [notes] },
    });
  });
  return {
    enter: () =>
      act(async () => {
        fireEvent.keyDown(screen.getByRole('textbox', { name: 'Message' }), {
          key: 'Enter',
        });
      }),
    /** The turn ends, or another begins. */
    turn: (now: boolean) =>
      act(async () => {
        setAnswering(now);
        rendered.rerender(<Conversation onPanel={vi.fn()} />);
      }),
    rerender: () =>
      act(async () => rendered.rerender(<Conversation onPanel={vi.fn()} />)),
    asked: () => mock.open.mock.calls.at(-1)?.[0],
    sent: () =>
      mock.intent.mock.calls.map(([, type, payload]) => [
        type,
        payload.text,
        payload.attachment_refs,
      ]),
  };
}

it.each(['Enter', 'Queue'])(
  'asks about a failed file while Row-Bot answers too, before the message waits (U59, %s)',
  async (how) => {
    const chat = await withFailedFile(true);
    if (how === 'Enter') await chat.enter();
    else
      await act(async () =>
        fireEvent.click(screen.getByRole('button', { name: 'Queue message' })),
      );
    expect(chat.asked()).toMatchObject({ title: 'Send without notes.txt?' });
    // Go back: nothing went, and everything is still here.
    expect(chat.sent()).toEqual([]);
    expect(mock.drafts.get('conversation-a')?.text).toBe(
      'Original queued draft',
    );
    expect(
      screen.getByRole('button', { name: 'Retry notes.txt' }),
    ).toBeVisible();

    await act(async () => chat.asked().onConfirm());
    expect(chat.sent()).toEqual([
      ['conversation.steer', 'Original queued draft', []],
    ]);
    expect(mock.drafts.get('conversation-a')?.text).toBe('');
  },
);

it('sends without the file as usual when the turn ended while it asked, once the chat is ready (U59)', async () => {
  const chat = await withFailedFile(true);
  await chat.enter();
  // Just after a turn the chat isn't ready to send yet.
  const action = mock.state.workspace!.actions[0];
  action.ready = false;
  await chat.turn(false);
  await act(async () => chat.asked().onConfirm());
  expect(chat.sent()).toEqual([]);
  action.ready = true;
  await chat.rerender();
  expect(chat.sent()).toEqual([
    ['conversation.submit', 'Original queued draft', []],
  ]);
  await chat.rerender();
  expect(chat.sent()).toHaveLength(1);
});

it('leaves the message waiting when a turn began while it asked (U59)', async () => {
  const chat = await withFailedFile(false);
  await chat.enter();
  await chat.turn(true);
  await act(async () => chat.asked().onConfirm());
  expect(chat.sent()).toEqual([
    ['conversation.steer', 'Original queued draft', []],
  ]);
});

it('asks about a failed file for a message Entered while its chat was opening (U59)', async () => {
  const chat = await withFailedFile(true);
  const opened = mock.state.workspace;
  mock.state.workspace = null;
  mock.state.loadingConversation = true;
  await chat.turn(false);
  await chat.enter();
  expect(chat.asked()).toBeUndefined();
  // It opens with Row-Bot answering.
  mock.state.workspace = opened;
  mock.state.loadingConversation = false;
  await chat.turn(true);
  expect(chat.asked()).toMatchObject({ title: 'Send without notes.txt?' });
  expect(chat.sent()).toEqual([]);
});

it('cancels an upload when its tile is removed (B232)', async () => {
  idleConversation();
  let signal!: AbortSignal;
  mock.upload.mockImplementationOnce(
    (_id: string, _file: File, current: AbortSignal) => {
      signal = current;
      return new Promise((_resolve, reject) =>
        current.addEventListener('abort', () =>
          reject(new DOMException('Cancelled', 'AbortError')),
        ),
      );
    },
  );
  const { container } = conversation();
  const notes = new File(['notes'], 'notes.txt', { type: 'text/plain' });
  await act(async () => {
    fireEvent.drop(container.querySelector('.composer-field')!, {
      dataTransfer: { types: ['Files'], files: [notes] },
    });
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Remove notes.txt' }));
  });
  expect(signal.aborted).toBe(true);
  expect(screen.queryByRole('list', { name: 'Attachments' })).toBeNull();
  expect(mock.drafts.get('conversation-a')?.attachments ?? []).toEqual([]);
});

function slashCommands() {
  const command = (id: string, label: string) => ({
    id,
    token: `/${id}`,
    aliases: [],
    label,
    description: label,
    icon: 'flag',
    category: 'Chat',
    argument_mode: 'prefix',
    argument_hint: '',
    handler_kind: id,
    skill_id: null,
  });
  return [
    // Keep going (5.6 K1): /keepgoing, with /goal as its alias.
    {
      ...command('goal', 'Keep going'),
      token: '/keepgoing',
      aliases: ['/goal'],
    },
    command('reasoning', 'Reasoning'),
    command('profile', 'Agent Profile'),
    command('agent', 'Start Agent'),
  ];
}

function withCommands() {
  idleConversation();
  const composer = {
    conversation_id: 'conversation-a',
    composer_revision: 'composer-1',
    library: { availability: 'available', revision: 'library-1' },
    active_skills: [],
    suggestions: [],
    commands: slashCommands(),
  };
  Object.assign(mock.state.workspace!, {
    composer,
    profiles: [{ id: 'writer-profile', label: 'Writer' }],
    reasoning: {
      model_ref: 'fixture/model',
      capability_revision: 'caps-1',
      available: true,
      selection: { kind: 'provider_default' },
      choices: [
        { selection: { kind: 'effort', effort: 'low' }, label: 'Low' },
        { selection: { kind: 'effort', effort: 'high' }, label: 'High' },
      ],
      supports_budget: false,
      budget_min: 0,
      budget_max: 0,
    },
  });
  mock.composer.mockResolvedValue(composer);
  mock.intent.mockResolvedValue({ status: 'completed' });
}

async function sendText(text: string) {
  mock.drafts.set('conversation-a', { text, attachments: [] });
  conversation();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
}

/** A chat whose model can't answer, with /watch among its commands; Enter on ``text``. */
async function enterWithoutModel(text: string) {
  withCommands();
  const composer = mock.state.workspace!.composer!;
  composer.commands = [
    ...composer.commands,
    {
      ...composer.commands[0],
      id: 'watch',
      token: '/watch',
      label: 'Watch',
      handler_kind: 'watch',
    },
  ];
  mock.state.workspace!.actions = [{ action: 'send', ready: false }];
  mock.state.workspace!.model_status = {
    state: 'unavailable',
    reason: "ChatGPT / Codex isn't connected",
    fix: 'reconnect',
    local: false,
  };
  mock.setWatch.mockResolvedValue({ schema_version: 1 });
  mock.drafts.set('conversation-a', { text, attachments: [] });
  await act(async () => conversation());
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', {
    name: 'Message',
  });
  // The caret at the end, as after typing (the slash menu is closed).
  box.setSelectionRange(text.length, text.length);
  fireEvent.select(box);
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
}

it('sets a command watch while the chat model cannot answer: it needs no model (W8)', async () => {
  await enterWithoutModel('/watch 1m `dir`');

  expect(mock.setWatch).toHaveBeenCalledWith('conversation-a', {
    mode: 'command',
    target: 'dir',
    every_minutes: 1,
  });
  expect(screen.queryByRole('alert')).toBeNull();
});

it('sets a page watch while the chat model cannot answer (W8)', async () => {
  await enterWithoutModel('/watch 30m https://example.com/');

  expect(mock.setWatch).toHaveBeenCalledWith('conversation-a', {
    mode: 'page',
    target: 'https://example.com/',
    every_minutes: 30,
  });
});

it('a question watch still needs the model, and says so (W8)', async () => {
  await enterWithoutModel('/watch 15m tell me when the date is announced');

  expect(mock.setWatch).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toHaveTextContent(
    "ChatGPT / Codex isn't connected. Nothing was sent; your message is kept.",
  );
});

it('sets the thinking level from /reasoning high instead of sending it (B112)', async () => {
  withCommands();
  await sendText('/reasoning high');
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.controls',
    expect.objectContaining({
      reasoning: {
        model_ref: 'fixture/model',
        capability_revision: 'caps-1',
        selection: { kind: 'effort', effort: 'high' },
      },
    }),
    '1',
  );
  expect(mock.intent).not.toHaveBeenCalledWith(
    'conversation-a',
    'conversation.submit',
    expect.anything(),
    expect.anything(),
    expect.anything(),
  );
  expect(mock.drafts.get('conversation-a')?.text).toBe('');
});

it('says which levels exist when /reasoning names none, and keeps the text', async () => {
  withCommands();
  await sendText('/reasoning turbo');
  expect(mock.intent).not.toHaveBeenCalled();
  expect(
    screen.getByText(/isn't a thinking level for this model. Try Low, High./),
  ).toBeVisible();
  expect(mock.drafts.get('conversation-a')?.text).toBe('/reasoning turbo');
});

it('shows the thinking level and its choices for a bare /reasoning', async () => {
  withCommands();
  await sendText('/reasoning');
  expect(mock.notify).toHaveBeenCalledWith(
    'Thinking: Provider default. Choices: Low, High.',
  );
  expect(mock.intent).not.toHaveBeenCalled();
  expect(mock.drafts.get('conversation-a')?.text).toBe('');
});

it('switches the profile with /profile', async () => {
  withCommands();
  await sendText('/profile writer');
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.controls',
    expect.objectContaining({ profile_id: 'writer-profile' }),
    '1',
  );
});

it('starts a delegated agent with /agent and its task', async () => {
  withCommands();
  await sendText('/agent Summarise tide tables');
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'agent.start',
    { text: 'Summarise tide tables' },
    '1',
  );
});

it('refuses /agent --reasoning with a level this model lacks, naming its levels (B386)', async () => {
  withCommands();
  await sendText('/agent --reasoning turbo Summarise tide tables');
  expect(mock.intent).not.toHaveBeenCalled();
  expect(
    screen.getByText(/isn't a thinking level for this model. Try Low, High./),
  ).toBeVisible();
});

it('starts a helper at a level this model offers with /agent --reasoning (B386)', async () => {
  withCommands();
  await sendText('/agent --reasoning high Summarise tide tables');
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'agent.start',
    { text: '--reasoning high Summarise tide tables' },
    '1',
  );
});

function withKeepGoing() {
  withCommands();
  mock.goals.mockResolvedValue({
    conversation_id: 'conversation-a',
    current_goal_id: null,
    current_revision: 'none',
    items: [],
  });
  mock.reviewGoal.mockImplementation(async (_id: string, payload) => ({
    ...payload,
    review_id: 'review-1',
  }));
  mock.executeGoal.mockResolvedValue({ status: 'completed' });
}

it.each(['/keepgoing', '/goal'])(
  'keeps going at once with %s, with no turn or time limit (5.6 K1)',
  async (slash) => {
    withKeepGoing();
    await sendText(`${slash} Draft three posts about tides`);
    expect(mock.reviewGoal).toHaveBeenCalledWith(
      'conversation-a',
      expect.objectContaining({
        operation: 'start',
        objective: 'Draft three posts about tides',
      }),
    );
    expect(mock.reviewGoal.mock.calls[0][1]).not.toHaveProperty('max_turns');
    expect(mock.executeGoal.mock.calls[0][1]).toMatchObject({
      type: 'goal.control',
      payload: { operation: 'start', review_id: 'review-1' },
    });
    expect(mock.intent).not.toHaveBeenCalled();
    expect(mock.drafts.get('conversation-a')?.text).toBe('');
  },
);

it('makes the next message the aim with ∞ on, then turns ∞ off (5.6 K1)', async () => {
  withKeepGoing();
  mock.drafts.set('conversation-a', {
    text: 'Fix the two failing tests',
    attachments: [],
  });
  conversation();
  const infinity = screen.getByRole('button', {
    name: "Keep going until it's done",
  });
  expect(infinity).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(infinity);
  expect(infinity).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('textbox', { name: /message/i })).toHaveAttribute(
    'placeholder',
    expect.stringMatching(/keep going/i),
  );
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  await waitFor(() =>
    expect(mock.reviewGoal).toHaveBeenCalledWith(
      'conversation-a',
      expect.objectContaining({
        operation: 'start',
        objective: 'Fix the two failing tests',
      }),
    ),
  );
  // Not sent as an ordinary message: the run's first turn carries it.
  expect(mock.intent).not.toHaveBeenCalled();
  await waitFor(() =>
    expect(
      screen.getByRole('button', { name: "Keep going until it's done" }),
    ).toHaveAttribute('aria-pressed', 'false'),
  );
});

it('takes the attached files with Keep going and clears them from the message box (U19)', async () => {
  withKeepGoing();
  const file = {
    attachment_ref: 'conversation-a:0b0e7d5e-0000-4000-8000-000000000001',
    name: 'notes.txt',
    mime_type: 'text/plain',
    size_bytes: 12,
    revision: '1',
  } as AttachmentView;
  mock.drafts.set('conversation-a', {
    text: '/keepgoing Sort the notes by day',
    attachments: [file],
  });
  conversation();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  await waitFor(() =>
    expect(mock.reviewGoal).toHaveBeenCalledWith(
      'conversation-a',
      expect.objectContaining({
        objective: 'Sort the notes by day',
        attachment_refs: [file.attachment_ref],
      }),
    ),
  );
  await waitFor(() =>
    expect(mock.drafts.get('conversation-a')).toMatchObject({
      text: '',
      attachments: [],
    }),
  );
});

it('asks before /goal … check: starts, saying where the check runs (B3)', async () => {
  withCommands();
  mock.goals.mockResolvedValue({
    conversation_id: 'conversation-a',
    current_goal_id: null,
    current_revision: 'none',
    items: [],
  });
  mock.reviewGoal.mockImplementation(async (_id: string, payload) => ({
    ...payload,
    disclosures: [
      "Each time Row-Bot thinks it's done, it runs `npm run build` in Row-Bot's workspace. It counts as done only when that exits 0.",
    ],
    review_id: 'review-check',
  }));
  mock.executeGoal.mockResolvedValue({ status: 'completed' });
  await sendText('/goal Ship the docs check: npm run build');
  expect(mock.reviewGoal).toHaveBeenCalledWith(
    'conversation-a',
    expect.objectContaining({
      objective: 'Ship the docs',
      check_command: 'npm run build',
    }),
  );
  const asked = mock.open.mock.lastCall?.[0];
  expect(asked).toMatchObject({
    title: 'Keep going with a check?',
    description: 'Ship the docs',
  });
  expect(mock.executeGoal).not.toHaveBeenCalled();
  const shown = render(<>{asked.content}</>);
  expect(shown.container).toHaveTextContent(
    "it runs npm run build in Row-Bot's workspace",
  );
  await act(async () =>
    fireEvent.click(
      within(shown.container).getByRole('button', { name: 'Keep going' }),
    ),
  );
  await waitFor(() => expect(mock.executeGoal).toHaveBeenCalledOnce());
  expect(mock.executeGoal.mock.calls[0][1]).toMatchObject({
    payload: { check_command: 'npm run build', review_id: 'review-check' },
  });
});

it('turns a skill on when the change before it never reached Row-Bot (U37)', async () => {
  withCommands();
  const composer = mock.state.workspace!.composer!;
  composer.commands = [
    {
      ...composer.commands[0],
      id: 'skill:research',
      token: '/deep-research',
      label: 'Deep research',
      category: 'Skills',
      handler_kind: 'activate_skill',
      skill_id: 'deep_research',
    },
  ];
  mock.composer.mockResolvedValue(composer);
  const lost = { commandId: crypto.randomUUID(), steeringId: null };
  const key = commandReceipts.scope(
    mock.state.handshake.instance_id,
    'conversation-a',
    'skill',
  );
  commandReceipts.reserve(key, lost);
  mock.receipt.mockRejectedValue({ code: 'not_found' });
  mock.intent.mockImplementation(
    async (_id, _type, _payload, _revision, commandId: string) => ({
      status: 'completed',
      command_id: commandId,
    }),
  );
  mock.drafts.set('conversation-a', { text: '/deep', attachments: [] });
  await act(async () => conversation());
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', {
    name: 'Message',
  });
  box.setSelectionRange(5, 5);
  fireEvent.select(box);
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));

  expect(mock.intent).toHaveBeenCalledTimes(1);
  expect(mock.intent.mock.calls[0][2]).toMatchObject({
    action: 'activate',
    skill_id: 'deep_research',
  });
  expect(commandReceipts.read(key)).toBeNull();
});

it('says a skill turned on from an empty message is on, with Undo, and shows none of them (5.5.2)', async () => {
  withCommands();
  const before = mock.state.workspace!.composer!;
  before.commands = [
    {
      ...before.commands[0],
      id: 'skill:research',
      token: '/deep-research',
      label: 'Deep research',
      category: 'Skills',
      handler_kind: 'activate_skill',
      skill_id: 'deep_research',
    },
  ];
  const after = {
    ...before,
    composer_revision: 'composer-2',
    active_skills: [
      {
        id: 'deep_research',
        display_name: 'Deep research',
        icon: '🔎',
        description: 'Researches.',
        library_source: 'bundled',
        source: 'pinned',
        removable: true,
      },
    ],
  };
  mock.composer.mockResolvedValue(before);
  mock.intent.mockImplementation(
    async (_id, _type, _payload, _revision, commandId: string) => {
      mock.composer.mockResolvedValue(after);
      return { status: 'completed', command_id: commandId };
    },
  );
  mock.drafts.set('conversation-a', { text: '/deep', attachments: [] });
  await act(async () => conversation());
  const box = screen.getByRole<HTMLTextAreaElement>('textbox', {
    name: 'Message',
  });
  box.setSelectionRange(5, 5);
  fireEvent.select(box);
  await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));

  expect(mock.notify).toHaveBeenCalledWith(
    'Deep research is on in this chat.',
    undefined,
    expect.objectContaining({ label: 'Undo' }),
  );
  expect(screen.queryByText(/Deep research/)).toBeNull();
  // Undo turns it off against the chat's fresh composer revision.
  const undo = mock.notify.mock.calls.at(-1)![2] as { onAction(): void };
  await act(async () => undo.onAction());
  expect(mock.intent).toHaveBeenLastCalledWith(
    'conversation-a',
    'conversation.skills',
    {
      action: 'remove',
      composer_revision: 'composer-2',
      skill_id: 'deep_research',
    },
    '1',
    expect.any(String),
  );
});

function HostedConversation() {
  const { host, parking } = useContextHostOwner();
  return (
    <ContextHostContext.Provider value={host}>
      <ConversationView onPanel={vi.fn()} />
      <div ref={parking} hidden />
    </ContextHostContext.Provider>
  );
}

it('keeps Conversation details open in a wide chat, beside the column, until its toggle hides it (U3)', async () => {
  idleConversation();
  withBoundFolder();
  localStorage.removeItem('row-bot.context-hidden.v1');
  await act(async () => {
    render(<HostedConversation />);
  });
  const workspace = document.querySelector('.chat-workspace')!;
  const details = screen.getByRole('complementary', {
    name: 'Conversation details',
  });
  // It stays open in its rail and the column moves aside for it.
  expect(details.closest('.context-card')).toHaveClass('context-card-pinned');
  expect(workspace).toHaveClass('details-wide', 'details-open');
  const toggle = screen.getByRole('button', { name: 'Conversation details' });
  expect(toggle).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(toggle);
  expect(workspace).toHaveClass('details-wide');
  expect(workspace).not.toHaveClass('details-open');
  expect(details).not.toBeVisible();
  expect(localStorage.getItem('row-bot.context-hidden.v1')).toBe('1');
  fireEvent.click(toggle);
  expect(workspace).toHaveClass('details-open');
  expect(details).toBeVisible();
  expect(localStorage.getItem('row-bot.context-hidden.v1')).toBeNull();
});

it('keeps empty Conversation details out of a wide chat; its toggle still opens them (5.6 K1)', async () => {
  idleConversation();
  localStorage.removeItem('row-bot.context-hidden.v1');
  await act(async () => {
    render(<HostedConversation />);
  });
  const workspace = document.querySelector('.chat-workspace')!;
  const details = screen.getByRole('complementary', {
    name: 'Conversation details',
    hidden: true,
  });
  // Nothing bound, nothing running: no card with only ⋯ and Add resource.
  expect(details).not.toBeVisible();
  expect(workspace).not.toHaveClass('details-open');
  const toggle = screen.getByRole('button', { name: 'Conversation details' });
  expect(toggle).toHaveAttribute('aria-pressed', 'false');
  // Asked for, they open, with the conversation's actions and Add resource.
  fireEvent.click(toggle);
  expect(details).toBeVisible();
  expect(
    within(details).getByRole('button', { name: 'Conversation actions' }),
  ).toBeVisible();
  expect(
    within(details).getByRole('button', { name: 'Add resource' }),
  ).toBeVisible();
  // …and they say what shows here, never an empty pane (U20).
  expect(within(details).getByText(/^Nothing here yet\./)).toBeVisible();
  // Closed again, nothing is remembered as hidden for chats with content.
  fireEvent.click(toggle);
  expect(details).not.toBeVisible();
  expect(localStorage.getItem('row-bot.context-hidden.v1')).toBeNull();
});

function agentsLoadLater() {
  let loaded: () => void = () => undefined;
  mock.delegatedPage.mockImplementation(
    () =>
      new Promise<DelegatedActivityView>(
        (resolve) =>
          (loaded = () =>
            resolve({
              conversation_id: 'conversation-a',
              parent_conversation_id: null,
              items: [
                {
                  run_id: 'run-1',
                  parent_conversation_id: 'conversation-a',
                  child_conversation_id: 'child-1',
                  name: 'Dates check',
                  status: 'running',
                  summary: '',
                  profile_id: '',
                },
              ],
              next_cursor: null,
              has_more: false,
            } as unknown as DelegatedActivityView)),
      ),
  );
  return () => loaded();
}

it('respects a press made while the chat’s details are still loading (5.6 K1)', async () => {
  idleConversation();
  localStorage.removeItem('row-bot.context-hidden.v1');
  const load = agentsLoadLater();
  await act(async () => {
    render(<HostedConversation />);
  });
  const toggle = screen.getByRole('button', { name: 'Conversation details' });
  const details = screen.getByRole('complementary', {
    name: 'Conversation details',
    hidden: true,
  });
  // Pressed before the agents arrive: the details open, and stay open when
  // the agents then load (they never close under the person's press).
  fireEvent.click(toggle);
  expect(details).toBeVisible();
  await act(async () => load());
  expect(details).toBeVisible();
  expect(toggle).toHaveAttribute('aria-pressed', 'true');
  expect(localStorage.getItem('row-bot.context-hidden.v1')).toBeNull();
});

it('keeps details the person closed closed when something arrives later (5.6 K1)', async () => {
  idleConversation();
  localStorage.removeItem('row-bot.context-hidden.v1');
  const load = agentsLoadLater();
  await act(async () => {
    render(<HostedConversation />);
  });
  const toggle = screen.getByRole('button', { name: 'Conversation details' });
  const details = screen.getByRole('complementary', {
    name: 'Conversation details',
    hidden: true,
  });
  fireEvent.click(toggle);
  fireEvent.click(toggle);
  expect(details).not.toBeVisible();
  // A helper's run arrives: it would open empty-looking details by itself,
  // but the person closed them in this chat.
  await act(async () => load());
  expect(details).not.toBeVisible();
  expect(toggle).toHaveAttribute('aria-pressed', 'false');
});

const HELPER_RUNNING = {
  conversation_id: 'conversation-a',
  parent_conversation_id: null,
  items: [
    {
      run_id: 'run-1',
      parent_conversation_id: 'conversation-a',
      child_conversation_id: 'child-1',
      name: 'Dates check',
      status: 'running',
      summary: '',
      profile_id: '',
    },
  ],
  next_cursor: null,
  has_more: false,
} as unknown as DelegatedActivityView;

it('decides whether the details show as the chat paints, and never opens them after (5.6 K1)', async () => {
  idleConversation();
  localStorage.removeItem('row-bot.context-hidden.v1');
  let loaded: (page: DelegatedActivityView) => void = () => undefined;
  mock.delegatedPage.mockImplementation(
    () => new Promise<DelegatedActivityView>((resolve) => (loaded = resolve)),
  );
  await act(async () => {
    render(<HostedConversation />);
  });
  const workspace = document.querySelector('.chat-workspace')!;
  const toggle = screen.getByRole('button', { name: 'Conversation details' });
  // Known at once: closed, and pressing would open them.
  expect(toggle).toHaveAttribute('aria-pressed', 'false');
  expect(toggle).not.toHaveAccessibleDescription();
  // A helper starts after the chat painted: the column stays where it is, and
  // the toggle says there is something new.
  await act(async () => loaded(HELPER_RUNNING));
  expect(workspace).not.toHaveClass('details-open');
  expect(
    screen.getByRole('complementary', {
      name: 'Conversation details',
      hidden: true,
    }),
  ).not.toBeVisible();
  expect(toggle).toHaveAttribute('aria-pressed', 'false');
  expect(toggle).toHaveAccessibleDescription('Something new');
  // Opened, the dot has done its work.
  fireEvent.click(toggle);
  expect(workspace).toHaveClass('details-open');
  expect(toggle).not.toHaveAccessibleDescription();
});

it('opens the chat with its details when they showed last time, in its first paint (5.6 K1)', async () => {
  idleConversation();
  localStorage.removeItem('row-bot.context-hidden.v1');
  mock.delegatedPage.mockResolvedValue(HELPER_RUNNING);
  const first = await act(async () => render(<HostedConversation />));
  const toggle = () =>
    screen.getByRole('button', { name: 'Conversation details' });
  // First time this session: closed, with the dot.
  expect(toggle()).toHaveAccessibleDescription('Something new');
  first.unmount();
  // Opened again, before its helpers are read: open from the start.
  mock.delegatedPage.mockImplementation(
    () => new Promise<DelegatedActivityView>(() => undefined),
  );
  await act(async () => {
    render(<HostedConversation />);
  });
  expect(document.querySelector('.chat-workspace')).toHaveClass('details-open');
  expect(
    screen.getByRole('complementary', { name: 'Conversation details' }),
  ).toBeVisible();
  expect(toggle()).toHaveAttribute('aria-pressed', 'true');
});

it('never opens empty details at the next visit only to close them, also when the person had opened them', async () => {
  idleConversation();
  localStorage.removeItem('row-bot.context-hidden.v1');
  const toggle = () =>
    screen.getByRole('button', { name: 'Conversation details' });
  const first = await act(async () => render(<HostedConversation />));
  // The press holds for this visit.
  fireEvent.click(toggle());
  await act(async () => undefined);
  expect(toggle()).toHaveAttribute('aria-pressed', 'true');
  first.unmount();

  // The next one is closed from its first paint, before anything has loaded.
  mock.delegatedPage.mockImplementation(
    () => new Promise<DelegatedActivityView>(() => undefined),
  );
  await act(async () => {
    render(<HostedConversation />);
  });
  expect(toggle()).toHaveAttribute('aria-pressed', 'false');
  expect(document.querySelector('.chat-workspace')).not.toHaveClass(
    'details-open',
  );
});

it('closes remembered details that hold nothing any more once they load (5.6 K1)', async () => {
  idleConversation();
  localStorage.removeItem('row-bot.context-hidden.v1');
  sessionStorage.setItem(
    'row-bot.details-shown.v1',
    JSON.stringify([['conversation-a', true]]),
  );
  let loaded: (page: DelegatedActivityView) => void = () => undefined;
  mock.delegatedPage.mockImplementation(
    () => new Promise<DelegatedActivityView>((resolve) => (loaded = resolve)),
  );
  await act(async () => {
    render(<HostedConversation />);
  });
  const workspace = document.querySelector('.chat-workspace')!;
  expect(workspace).toHaveClass('details-open');
  await act(async () =>
    loaded({
      ...HELPER_RUNNING,
      items: [],
    } as unknown as DelegatedActivityView),
  );
  expect(workspace).not.toHaveClass('details-open');
  expect(
    screen.getByRole('button', { name: 'Conversation details' }),
  ).not.toHaveAccessibleDescription();
});

const row = (
  id: string,
  role: 'user' | 'assistant',
  text: string,
  extra: Partial<TranscriptRow> = {},
) =>
  ({
    id,
    message_id: id,
    role,
    blocks: [{ type: 'text', text }],
    ...extra,
  }) as unknown as TranscriptRow;

function settledRows(rows: TranscriptRow[]) {
  mock.state.projection = {
    rows,
    generation: {
      generation_id: 'run-a',
      quiesced: true,
      can_stop: false,
      status: 'completed',
    },
  } as unknown as Snapshot;
}

const avatarOf = (seed: string) =>
  render(<AgentAvatar seed={seed} />)
    .container.querySelector('.agent-avatar')!
    .getAttribute('data-avatar');

it('marks each turn’s start with its speaker, never a follow-up (B271)', async () => {
  idleConversation();
  settledRows([
    row('u1', 'user', 'Plan the launch.'),
    row('a1', 'assistant', 'Here is a plan.'),
    row('a2', 'assistant', 'And a timeline.'),
    row('u2', 'user', 'Thanks.'),
    row('a3', 'assistant', 'Glad to help.'),
  ]);
  await act(async () => {
    conversation();
  });
  const marked = screen
    .getAllByRole('article')
    .map((article) => [
      article.getAttribute('data-row-id'),
      article.querySelector('.turn-marker-user')
        ? 'you'
        : article.querySelector('.turn-marker-buddy')
          ? 'buddy'
          : '',
    ]);
  expect(marked).toEqual([
    ['u1', 'you'],
    ['a1', 'buddy'],
    ['a2', ''],
    ['u2', 'you'],
    ['a3', 'buddy'],
  ]);
});

it('links an agent’s own conversation back to its parent and marks its replies with its icon (B242, B271)', async () => {
  idleConversation();
  mock.state.conversation = {
    id: 'conversation-a',
    title: 'Pricing scan',
    revision: '1',
    pinned: false,
    parent_conversation_id: 'parent-a',
  } as typeof mock.state.conversation;
  settledRows([
    row('u1', 'user', 'Also cover euros.'),
    row('a1', 'assistant', 'Adding an EU column.'),
  ]);
  const own: DelegatedRun = {
    run_id: 'run-own',
    parent_conversation_id: 'parent-a',
    child_conversation_id: 'conversation-a',
    name: 'Pricing scan',
    status: 'running',
    summary: '',
    profile_id: 'profile-7',
  };
  mock.delegatedPage.mockImplementation(async (conversationId: string) => ({
    conversation_id: conversationId,
    parent_conversation_id: 'parent-a',
    parent_title: 'Q4 launch plan',
    own_run: own,
    items: [],
    next_cursor: null,
    has_more: false,
  }));
  await act(async () => {
    conversation();
  });
  const back = await screen.findByRole('link', {
    name: 'Back to Q4 launch plan',
  });
  expect(back).toHaveAttribute('href', '/app-v2/conversations/parent-a');
  const reply = screen.getByRole('article', { name: 'Row-Bot message' });
  const icon = reply.querySelector('.turn-marker .agent-avatar');
  // The same icon as the card's "This agent" row and the breadcrumb.
  expect(icon?.getAttribute('data-avatar')).toBe(
    avatarOf(agentSeed('profile-7', 'run-own')),
  );
  expect(
    document
      .querySelector('header.conversation-heading .agent-avatar')
      ?.getAttribute('data-avatar'),
  ).toBe(icon?.getAttribute('data-avatar'));
  // The person's own follow-up keeps the person marker.
  expect(
    screen
      .getByRole('article', { name: 'You message' })
      .querySelector('.turn-marker-user'),
  ).not.toBeNull();
});

it('shows the agents a turn started as stubs that update in place and open each agent (B241)', async () => {
  idleConversation();
  const started = {
    group_id: 'group-agents',
    name: 'delegate_work',
    kind: 'generic',
    group_order: 0,
    status: 'succeeded',
    counts: { succeeded: 2 },
    items: ['run-1', 'run-2'].map((runId, index) => ({
      item_id: `call-${index}`,
      group_id: 'group-agents',
      call_id: `call-${index}`,
      result_message_id: `result-${index}`,
      call_order: index,
      group_order: 0,
      canonical_name: 'delegate_work',
      group_name: 'delegate_work',
      group_kind: 'generic',
      status: 'succeeded',
      safe_input: '',
      safe_summary: '',
      summary_truncated: false,
      content_ref: '',
      specialization: {
        kind: 'delegated_agent',
        agent_runs: [
          {
            run_id: runId,
            display_name: index ? 'Launch email' : 'Pricing scan',
            status: 'queued',
            profile_id: index ? '' : 'profile-7',
          },
        ],
      },
    })),
  } as unknown as NonNullable<TranscriptRow['traces']>[number];
  settledRows([
    row('u1', 'user', 'Get the launch moving.'),
    row('a1', 'assistant', 'I started two agents.', { traces: [started] }),
  ]);
  const feed = (pricing: string, email: string): DelegatedActivityView => ({
    conversation_id: 'conversation-a',
    parent_conversation_id: null,
    items: [
      {
        run_id: 'run-1',
        parent_conversation_id: 'conversation-a',
        child_conversation_id: 'child-1',
        name: 'Pricing scan',
        status: pricing,
        summary: '',
        profile_id: 'profile-7',
      },
      {
        run_id: 'run-2',
        parent_conversation_id: 'conversation-a',
        child_conversation_id: 'child-2',
        name: 'Launch email',
        status: email,
        summary: 'The model could not be reached.',
        profile_id: '',
      },
    ],
    next_cursor: null,
    has_more: false,
  });
  mock.delegatedPage.mockResolvedValue(feed('running', 'running'));
  let view!: ReturnType<typeof conversation>;
  await act(async () => {
    view = conversation();
  });
  const stubs = screen.getByRole('list', { name: 'Agents started' });
  expect(
    await within(stubs).findByRole('button', { name: 'Pricing scan, Working' }),
  ).toBeVisible();
  expect(
    within(stubs).getByRole('button', { name: 'Launch email, Working' }),
  ).toBeVisible();
  // One row for the agents started together, each with the panel's icon.
  expect(
    within(stubs)
      .getByRole('button', { name: /^Pricing scan/ })
      .querySelector('.agent-avatar')
      ?.getAttribute('data-avatar'),
  ).toBe(avatarOf(agentSeed('profile-7', 'run-1')));

  // The feed moves on: the same stubs change in place.
  mock.delegatedPage.mockResolvedValue(feed('completed', 'failed'));
  mock.state.activity = [
    {
      event: {
        type: 'agent.activity',
        event_id: 'agent-event-1',
        payload: { run_id: 'run-2', status: 'failed' },
      },
    },
  ] as unknown as typeof mock.state.activity;
  mock.version++;
  await act(async () => {
    view.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(
    await within(stubs).findByRole('button', { name: 'Pricing scan, Done' }),
  ).toBeVisible();
  const failed = within(stubs).getByRole('button', {
    name: 'Launch email, Failed',
  });
  // A failed stub says why.
  expect(failed).toHaveAttribute(
    'aria-description',
    'The model could not be reached.',
  );
  expect(within(stubs).getAllByRole('listitem')).toHaveLength(2);
  await act(async () => fireEvent.click(failed));
  expect(mock.selectConversation).toHaveBeenCalledWith('child-2');
});

it('re-reads its sidebar row when its agents report in (B302)', async () => {
  await mock.selectConversation('conversation-a');
  const view = conversation();
  mock.refreshListedConversation.mockClear();
  mock.state.activity = [
    {
      event: {
        type: 'agent.activity',
        event_id: 'agent-event-done',
        payload: { run_id: 'run-1', status: 'completed' },
      },
    },
  ] as unknown as typeof mock.state.activity;
  mock.version++;
  await act(async () => {
    view.rerender(<Conversation onPanel={vi.fn()} />);
  });
  expect(mock.refreshListedConversation).toHaveBeenCalledWith(
    'conversation-a',
    expect.any(AbortSignal),
  );
});

it('reads its sidebar row again when a turn ends, not each time a chat opens', async () => {
  idleConversation();
  const view = await act(async () => conversation());
  expect(mock.refreshListedConversation).not.toHaveBeenCalled();
  const turn = async (status: string, quiesced: boolean) => {
    mock.state.projection = {
      ...mock.state.projection!,
      generation: { generation_id: 'turn-1', status, quiesced },
    } as unknown as typeof mock.state.projection;
    mock.version++;
    await act(async () => {
      view.rerender(<Conversation onPanel={vi.fn()} />);
    });
  };
  await turn('running', false);
  expect(mock.refreshListedConversation).not.toHaveBeenCalled();
  await turn('completed', true);
  expect(mock.refreshListedConversation).toHaveBeenCalledTimes(1);
});

it('says an incognito chat is incognito in its header and its composer, and nowhere else (N11)', async () => {
  idleConversation();
  mock.state.conversation = { ...mock.state.conversation!, incognito: true };
  const view = await act(async () => conversation());

  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveAttribute(
    'placeholder',
    'Message Row-Bot (incognito)',
  );
  expect(
    screen.getByRole('img', {
      name: 'Incognito: nothing here is saved to memory',
    }),
  ).toBeVisible();
  // No banner: the chat reads as any other.
  expect(screen.queryByRole('alert')).toBeNull();

  mock.state.conversation = { ...mock.state.conversation!, incognito: false };
  view.rerender(<Conversation onPanel={vi.fn()} />);
  expect(screen.getByRole('textbox', { name: 'Message' })).toHaveAttribute(
    'placeholder',
    'Message Row-Bot…',
  );
  expect(screen.queryByRole('img', { name: /Incognito/ })).toBeNull();
});

it('follows the latest again when the reader sends a message (U34)', async () => {
  idleConversation();
  mock.state.projection = {
    rows: [
      {
        id: 'assistant:earlier',
        message_id: 'earlier',
        role: 'assistant',
        blocks: [{ type: 'text', text: 'An earlier answer.' }],
      },
    ],
    generation: null,
  } as unknown as Snapshot;
  mock.intent.mockImplementation(
    async (_conversation, _type, payload, _revision, commandId) => ({
      command_id: commandId,
      conversation_id: 'conversation-a',
      submission_id: payload.submission_id,
      status: 'accepted',
    }),
  );
  transcriptGeometry();
  await act(async () => conversation());
  const log = screen.getByRole('log', { name: 'Conversation' });
  log.scrollTop = 250;
  fireEvent.scroll(log);
  expect(screen.getByRole('button', { name: 'Latest messages' })).toBeVisible();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  });
  expect(mock.intent).toHaveBeenCalled();
  expect(log.scrollTop).toBe(800);
  expect(screen.queryByRole('button', { name: 'Latest messages' })).toBeNull();
});

it('on a phone opens the folder or deck the chat works on from one tap in its header (D7)', async () => {
  idleConversation();
  const folder = {
    resource_ref: 'conversation-a:binding',
    conversation_revision: '1',
    binding: {
      binding_id: 'binding',
      kind: 'workspace' as const,
      resource_id: 'workspace',
      role: 'primary' as const,
      revision: '2',
    },
    title: 'Release notes',
    resource_revision: '3',
    available: true,
  };
  mock.state.workspace!.resources = [folder];
  const onPanel = vi.fn();
  const rendered = render(<Conversation onPanel={onPanel} headerMenu={[]} />);

  fireEvent.click(
    await screen.findByRole('button', { name: 'Working on Release notes' }),
  );
  expect(onPanel).toHaveBeenCalledWith(
    expect.objectContaining({
      panel_kind: 'workspace.inspector',
      resource_ref: 'conversation-a:binding',
    }),
  );

  // Working on names it, so the composer has no target chip on a phone (B2).
  expect(
    screen.queryByRole('group', { name: 'Resource write targets' }),
  ).not.toBeInTheDocument();

  // A wide layout keeps it in Conversation details, and the chip.
  rendered.rerender(<Conversation onPanel={onPanel} />);
  expect(
    screen.queryByRole('button', { name: /^Working on/ }),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole('group', { name: 'Resource write targets' }),
  ).toBeVisible();
});

it("on a phone Incognito moves from the chat's ⋯ to + › Chat settings, and the details lead with the context line (B2)", async () => {
  idleConversation();
  await act(async () => {
    render(
      <Conversation
        onPanel={vi.fn()}
        headerMenu={[]}
        contextPlacement="compact"
      />,
    );
  });
  const header = screen
    .getAllByRole('banner')
    .find((element) => element.dataset.layout === 'phone')!;
  await userEvent.click(
    within(header).getByRole('button', { name: 'Conversation menu' }),
  );
  const menu = screen.getByRole('menu');
  expect(
    within(menu).queryByRole('menuitem', { name: /Incognito/ }),
  ).toBeNull();
  expect(
    within(menu).queryByRole('menuitemcheckbox', { name: /Incognito/ }),
  ).toBeNull();
  await userEvent.click(
    within(menu).getByRole('menuitem', { name: 'Conversation details' }),
  );
  // The details sheet (the overlay is a test double here) leads with it.
  const sheet = mock.open.mock.calls.find(
    ([overlay]) => overlay.key === 'conversation-context',
  )![0];
  const details = render(<>{sheet.content}</>);
  expect(
    within(details.container).getByRole('region', { name: 'Context' }),
  ).toHaveTextContent('Context will appear after the next response');
  details.unmount();

  await userEvent.click(
    screen.getByRole('button', { name: 'Add files and more' }),
  );
  // The + sheet has no context line or model on a phone.
  expect(
    screen.queryByText('Context will appear after the next response'),
  ).toBeNull();
  await userEvent.click(
    screen.getByRole('menuitem', { name: /^Chat settings/ }),
  );
  mock.intent.mockResolvedValue({ status: 'completed' });
  await userEvent.click(
    screen.getByRole('menuitemcheckbox', { name: /^Incognito/ }),
  );
  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.incognito',
    { incognito: true },
    expect.any(String),
  );
});

it('lists every piece of work under Working on when a chat has several (D7)', async () => {
  idleConversation();
  const resource = (
    id: string,
    kind: 'artifact' | 'workspace',
    title: string,
  ) => ({
    resource_ref: `conversation-a:${id}`,
    conversation_revision: '1',
    binding: {
      binding_id: id,
      kind,
      resource_id: id,
      role: 'primary' as const,
      revision: '2',
    },
    title,
    resource_revision: '3',
    available: true,
  });
  mock.state.workspace!.resources = [
    resource('deck', 'artifact', 'Workshop deck'),
    resource('code', 'workspace', 'Release notes'),
  ];
  const onPanel = vi.fn();
  render(<Conversation onPanel={onPanel} headerMenu={[]} />);

  await userEvent.click(
    await screen.findByRole('button', { name: 'Working on' }),
  );
  await userEvent.click(
    screen.getByRole('menuitem', { name: 'Workshop deck' }),
  );
  expect(onPanel).toHaveBeenCalledWith(
    expect.objectContaining({
      panel_kind: 'artifact.preview',
      resource_ref: 'conversation-a:deck',
    }),
  );
});

it('on a phone the header switches the model and starts a new chat, and only the newest messages keep their icons (D8, D14)', async () => {
  idleConversation();
  mock.state.handshake.models = [
    {
      provider_id: 'fixture',
      model_ref: 'fixture/model',
      label: 'Current model',
      available: true,
    },
  ];
  settledRows([
    row('u1', 'user', 'Plan the launch.'),
    row('a1', 'assistant', 'Here is a plan.'),
    row('u2', 'user', 'Add a timeline.'),
    row('a2', 'assistant', 'Here is the timeline.'),
  ]);
  const onNewChat = vi.fn();
  await act(async () => {
    render(
      <ConversationView
        onPanel={vi.fn()}
        headerMenu={[]}
        onNewChat={onNewChat}
      />,
    );
  });
  const header = screen
    .getAllByRole('banner')
    .find((element) => element.dataset.layout === 'phone')!;
  fireEvent.click(within(header).getByRole('button', { name: 'New chat' }));
  expect(onNewChat).toHaveBeenCalledOnce();

  await act(async () =>
    fireEvent.click(within(header).getByRole('button', { name: /^Model: / })),
  );
  expect(screen.getByRole('dialog', { name: 'Choose a model' })).toBeVisible();

  // Icons under the person's last message and the newest answer only.
  expect(
    screen
      .getAllByRole('toolbar')
      .map((bar) => bar.closest('article')?.getAttribute('data-message-id')),
  ).toEqual(['u2', 'a2']);
});

it('keeps a phone steady when Row-Bot has read a message and not answered it yet', async () => {
  activeConversation();
  mock.state.projection = {
    ...mock.state.projection,
    rows: [
      row('u1', 'user', 'Plan the launch.'),
      row('a1', 'assistant', 'I am reading the plan.'),
      { ...row('u2', 'user', 'Add a timeline.'), mid_turn: true },
    ],
  } as unknown as Snapshot;
  await act(async () => {
    render(<ConversationView onPanel={vi.fn()} headerMenu={[]} />);
  });
  // The step before it is no longer the newest: no icons that go again.
  expect(
    screen
      .getAllByRole('toolbar')
      .map((bar) => bar.closest('article')?.getAttribute('data-message-id')),
  ).toEqual(['u2']);
});

function forkable() {
  idleConversation();
  settledRows([
    row('u1', 'user', 'Plan a trip'),
    row('a1', 'assistant', 'Where to?'),
    row('u2', 'user', 'Lisbon'),
    row('a2', 'assistant', 'May is good.'),
  ]);
  mock.intent.mockImplementation(
    async (target, type, payload, _revision, commandId) =>
      type === 'conversation.fork'
        ? {
            command_id: commandId,
            conversation_id: target,
            status: 'completed',
            forked_conversation_id: 'fork-1',
            draft_attachments: [],
          }
        : {
            command_id: commandId,
            conversation_id: target,
            submission_id: payload.submission_id,
            status: 'accepted',
          },
  );
  mock.selectConversation.mockImplementation(async (id: string) => {
    mock.version++;
    mock.state.selectedConversationId = id;
    mock.state.conversation = { id, title: id, revision: '4', pinned: false };
    mock.state.workspace!.conversation_id = id;
    settledRows([
      row('u1', 'user', 'Plan a trip'),
      row('a1', 'assistant', 'Where to?'),
    ]);
  });
}

it('Edit and resend forks before the message, opens the fork and sends the new text there (B5)', async () => {
  forkable();
  const rendered = render(<Conversation onPanel={vi.fn()} />);
  const lisbon = screen
    .getAllByRole('article', { name: 'You message' })
    .find((item) => item.textContent?.includes('Lisbon'))!;
  await userEvent.click(
    within(lisbon).getByRole('button', { name: 'Edit and resend' }),
  );
  const field = within(lisbon).getByRole('textbox', {
    name: 'Edit your message',
  });
  expect(field).toHaveValue('Lisbon');
  await userEvent.clear(field);
  await userEvent.type(field, 'Porto{Enter}');

  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.fork',
    { at_message_id: 'u2', mode: 'edit' },
    '1',
    expect.any(String),
  );
  expect(mock.selectConversation).toHaveBeenCalledWith('fork-1');
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/fork-1');
  expect(mock.notify).toHaveBeenCalledWith(
    'Forked: the original is unchanged.',
  );
  await act(async () => rendered.rerender(<Conversation onPanel={vi.fn()} />));
  await waitFor(() =>
    expect(mock.intent).toHaveBeenCalledWith(
      'fork-1',
      'conversation.submit',
      expect.objectContaining({ text: 'Porto', attachment_refs: [] }),
      '4',
      expect.any(String),
      { onReceipt: expect.any(Function) },
    ),
  );
  // Nothing was sent to the original.
  expect(
    mock.intent.mock.calls.filter(
      ([target, type]) =>
        target === 'conversation-a' && type === 'conversation.submit',
    ),
  ).toEqual([]);
});

/** Edits the message that started Keep going to "Porto" and sends it; `late` says how much later its fork opens. */
async function resendsKeepGoing(late = 0) {
  withKeepGoing();
  const composer = mock.state.workspace!.composer!;
  forkable();
  mock.state.projection!.rows = mock.state.projection!.rows.map((row) =>
    row.message_id === 'u2' ? { ...row, note: 'keep_going' as const } : row,
  );
  mock.state.workspace!.composer = composer;
  const opens = mock.selectConversation.getMockImplementation()!;
  mock.selectConversation.mockImplementation(async (id: string) => {
    if (late) {
      const clock = vi.spyOn(Date, 'now').mockReturnValue(Date.now() + late);
      onTestFinished(() => clock.mockRestore());
    }
    return opens(id);
  });
  const rendered = render(<Conversation onPanel={vi.fn()} />);
  const lisbon = screen
    .getAllByRole('article', { name: 'You message' })
    .find((item) => item.textContent?.includes('Lisbon'))!;
  await userEvent.click(
    within(lisbon).getByRole('button', { name: 'Edit and resend' }),
  );
  const field = within(lisbon).getByRole('textbox', {
    name: 'Edit your message',
  });
  await userEvent.clear(field);
  await userEvent.type(field, 'Porto{Enter}');
  mock.state.workspace!.composer = { ...composer, conversation_id: 'fork-1' };
  await act(async () => rendered.rerender(<Conversation onPanel={vi.fn()} />));
}

it('Edit and resend of a message that started Keep going starts it again in the fork (U19)', async () => {
  await resendsKeepGoing();
  await waitFor(() =>
    expect(mock.reviewGoal).toHaveBeenCalledWith(
      'fork-1',
      expect.objectContaining({ operation: 'start', objective: 'Porto' }),
    ),
  );
  expect(
    mock.intent.mock.calls.some(([, type]) => type === 'conversation.submit'),
  ).toBe(false);
});

it('Edit and resend of a message that started Keep going waits in the fork, still to keep going on, when the fork opens over ten minutes later', async () => {
  await resendsKeepGoing(10 * 60_000 + 1_000);
  await waitFor(() =>
    expect(
      screen.getByRole('button', { name: /^Keep going/, pressed: true }),
    ).toBeVisible(),
  );
  expect(mock.drafts.get('fork-1')?.text).toBe('Porto');
  expect(mock.reviewGoal).not.toHaveBeenCalled();
  expect(
    mock.intent.mock.calls.some(([, type]) => type === 'conversation.submit'),
  ).toBe(false);
});

it('Fork from here pressed again after its answer was lost asks for the same fork (U37)', async () => {
  forkable();
  mock.intent.mockRejectedValueOnce(new TypeError('Failed to fetch'));
  render(<Conversation onPanel={vi.fn()} />);
  const press = () =>
    userEvent.click(
      within(
        screen
          .getAllByRole('article', { name: 'Row-Bot message' })
          .find((item) => item.textContent?.includes('Where to?'))!,
      ).getByRole('button', { name: 'Fork from here' }),
    );
  await press();
  await press();

  const [lost, again] = mock.intent.mock.calls;
  expect(again).toEqual(lost);
  expect(mock.navigate).toHaveBeenCalledExactlyOnceWith(
    '/conversations/fork-1',
  );
});

it('Fork from here opens a new conversation from a reply, and its first line links back (B5)', async () => {
  forkable();
  const rendered = render(<Conversation onPanel={vi.fn()} />);
  const reply = screen
    .getAllByRole('article', { name: 'Row-Bot message' })
    .find((item) => item.textContent?.includes('Where to?'))!;
  await userEvent.click(
    within(reply).getByRole('button', { name: 'Fork from here' }),
  );

  expect(mock.intent).toHaveBeenCalledWith(
    'conversation-a',
    'conversation.fork',
    { at_message_id: 'a1', mode: 'fork' },
    '1',
    expect.any(String),
  );
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/fork-1');
  mock.state.conversation = {
    id: 'fork-1',
    title: 'Trip (fork)',
    revision: '4',
    pinned: false,
    forked_from: { id: 'conversation-a', title: 'Trip' },
  } as typeof mock.state.conversation;
  await act(async () => rendered.rerender(<Conversation onPanel={vi.fn()} />));
  const note = screen.getByRole('note');
  expect(note).toHaveTextContent('Forked from “Trip” · Open original');
  expect(
    within(note).getByRole('link', { name: 'Open original' }),
  ).toHaveAttribute('href', '/conversations/conversation-a');
  expect(
    mock.intent.mock.calls.some(([, type]) => type === 'conversation.submit'),
  ).toBe(false);
});

it('offers neither action while a reply is under way (B5)', async () => {
  forkable();
  mock.state.projection!.generation = {
    generation_id: 'run-b',
    quiesced: false,
    can_stop: true,
    status: 'running',
  } as Snapshot['generation'];
  render(<Conversation onPanel={vi.fn()} />);
  expect(screen.queryByRole('button', { name: 'Fork from here' })).toBeNull();
  expect(screen.queryByRole('button', { name: 'Edit and resend' })).toBeNull();
});

it('leaves the messages alone while the person types below them', async () => {
  idleConversation();
  mock.state.earlierAvailable = false;
  mock.state.projection = {
    rows: Array.from({ length: 40 }, (_, index) => ({
      id: `row-${index}`,
      message_id: `message-${index}`,
      role: index % 2 ? 'assistant' : 'user',
      blocks: [{ type: 'text', text: `Message ${index}` }],
    })),
    generation: null,
  } as unknown as Snapshot;
  await act(async () => conversation());
  const box = screen.getByRole('textbox', { name: 'Message' });
  expect(screen.getByText('Message 39')).toBeInTheDocument();
  looks.messages = 0;
  for (const text of ['H', 'He', 'Hel', 'Hell', 'Hello'])
    await act(async () => fireEvent.change(box, { target: { value: text } }));
  expect(box).toHaveValue('Hello');
  expect(looks.messages).toBe(0);
});

describe('a long chat', () => {
  function longChat() {
    idleConversation();
    mock.state.earlierAvailable = false;
    mock.state.projection = {
      rows: Array.from({ length: 100 }, (_, index) => ({
        id: `row-${index}`,
        message_id: `message-${index}`,
        role: index % 2 ? 'assistant' : 'user',
        blocks: [{ type: 'text', text: `Message ${index}` }],
      })),
      generation: null,
    } as unknown as Snapshot;
  }
  const drawn = () => screen.getAllByText(/^Message \d+$/).length;
  const height = (pixels: number) =>
    vi
      .spyOn(HTMLElement.prototype, 'scrollHeight', 'get')
      .mockReturnValue(pixels);
  /**
   * The next frame and the half-second limit, held for the test to run: a
   * slow first render would otherwise pass the limit and draw them all.
   */
  function heldUntil() {
    const frames: FrameRequestCallback[] = [];
    const limits: Array<() => void> = [];
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation((next) =>
      frames.push(next),
    );
    const timeout = window.setTimeout.bind(window);
    vi.spyOn(window, 'setTimeout').mockImplementation(((
      next: () => void,
      ms?: number,
      ...rest: unknown[]
    ) =>
      // A negative id: clearing it clears no real timer.
      ms === 500
        ? -limits.push(next)
        : timeout(next, ms, ...rest)) as typeof window.setTimeout);
    return {
      frame: () => act(async () => frames.splice(0).forEach((next) => next(0))),
      limit: () => act(async () => limits.splice(0).forEach((next) => next())),
    };
  }

  it('opens with its newest messages, then draws the ones above without announcing them', async () => {
    longChat();
    height(5000);
    const held = heldUntil();
    await act(async () => conversation());
    expect(drawn()).toBe(16);
    expect(screen.getByText('Message 99')).toBeInTheDocument();
    // The log says it is still being drawn, so nothing reads it half done.
    expect(screen.getByRole('log')).toHaveAttribute('aria-busy', 'true');

    await held.frame();
    expect(drawn()).toBe(100);
    expect(screen.getByRole('log')).not.toHaveAttribute('aria-busy');
    // In order, and apart from what a screen reader reads out as new.
    expect(
      screen.getAllByText(/^Message \d+$/).map((each) => each.textContent),
    ).toEqual(Array.from({ length: 100 }, (_, index) => `Message ${index}`));
    expect(
      screen.getByText('Message 83').closest('[aria-live="off"]'),
    ).not.toBeNull();
    expect(
      screen.getByText('Message 84').closest('[aria-live="off"]'),
    ).toBeNull();
  });

  it.each(['projection', 'earlier'] as const)(
    'keeps a message in its place when its ID changes (%s)',
    async (part) => {
      longChat();
      height(0);
      const rows = mock.state.projection!.rows;
      if (part === 'earlier') {
        // The first half came from scrolling up.
        mock.state.earlier = rows.slice(0, 50);
        mock.state.projection = {
          ...mock.state.projection!,
          rows: rows.slice(50),
        };
      }
      let view!: ReturnType<typeof conversation>;
      await act(async () => {
        view = conversation();
      });
      const order = () =>
        screen.getAllByText(/^Message \d+$/).map((each) => each.textContent);
      const all = Array.from({ length: 100 }, (_, index) => `Message ${index}`);
      expect(order()).toEqual(all);

      const saved = (row: TranscriptRow) =>
        ['Message 20', 'Message 70'].includes(
          (row.blocks[0] as { text: string }).text,
        )
          ? { ...row, id: `saved-${row.id}` }
          : row;
      mock.state.earlier = mock.state.earlier.map(saved);
      mock.state.projection = {
        ...mock.state.projection!,
        rows: mock.state.projection!.rows.map(saved),
      };
      await act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
      expect(order()).toEqual(all);
    },
  );

  it('opens at its newest again, with nothing counted as new, when it is read anew', async () => {
    longChat();
    vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockImplementation(
      function (this: HTMLElement) {
        return this.classList.contains('transcript') ? 5000 : 0;
      },
    );
    vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockImplementation(
      function (this: HTMLElement) {
        return this.classList.contains('transcript') ? 100 : 0;
      },
    );
    let view!: ReturnType<typeof conversation>;
    await act(async () => {
      view = conversation();
    });
    await waitFor(() => expect(drawn()).toBe(100));
    const log = screen.getByRole('log');
    log.scrollTop = 250;
    fireEvent.scroll(log);
    expect(
      screen.getByRole('button', { name: 'Latest messages' }),
    ).not.toHaveAttribute('aria-description');

    // Read anew (a change to it was saved): the same messages come back.
    const rows = mock.state.projection!.rows;
    mock.state.loadingConversation = true;
    mock.state.projection = null;
    await act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
    mock.state.loadingConversation = false;
    mock.state.projection = { rows, generation: null } as unknown as Snapshot;
    await act(async () => view.rerender(<Conversation onPanel={vi.fn()} />));
    await waitFor(() => expect(drawn()).toBe(100));
    const latest = screen.getByRole('log');
    expect(latest.scrollTop).toBe(4900);
    expect(
      screen.queryByRole('button', { name: 'Latest messages' }),
    ).toBeNull();
  });

  it('draws the ones above within half a second though no frame comes (a reply being written)', async () => {
    longChat();
    height(5000);
    const held = heldUntil();
    await act(async () => conversation());
    expect(drawn()).toBe(16);

    await held.limit();
    expect(drawn()).toBe(100);
  });

  it('draws every message at once when the newest don’t fill the window', async () => {
    longChat();
    height(0);
    await act(async () => conversation());
    expect(drawn()).toBe(100);
    expect(screen.getByRole('log')).not.toHaveAttribute('aria-busy');
  });
});

describe('composer keys', () => {
  function typed(box: HTMLElement, text: string) {
    fireEvent.change(box, { target: { value: text } });
    (box as HTMLTextAreaElement).setSelectionRange(text.length, text.length);
  }
  const lastDraft = () => mock.setDraft.mock.calls.at(-1)?.[1]?.text;

  it('continues a list on Enter without sending, and Ctrl+Enter sends', async () => {
    idleConversation();
    await act(async () => conversation());
    const box = screen.getByRole('textbox', { name: 'Message' });
    expect(box).toHaveAttribute('enterkeyhint', 'send');
    typed(box, '- milk');
    await act(async () => fireEvent.keyDown(box, { key: 'Enter' }));
    expect(lastDraft()).toBe('- milk\n- ');
    expect(mock.intent).not.toHaveBeenCalled();

    await act(async () =>
      fireEvent.keyDown(box, { key: 'Enter', ctrlKey: true }),
    );
    expect(mock.intent).toHaveBeenCalledWith(
      'conversation-a',
      'conversation.submit',
      expect.objectContaining({ text: '- milk\n- ' }),
      expect.any(String),
      expect.any(String),
      { onReceipt: expect.any(Function) },
    );
  });

  it('nests a list item with Tab, and lets Tab move on after Escape', async () => {
    idleConversation();
    await act(async () => conversation());
    const box = screen.getByRole('textbox', { name: 'Message' });
    typed(box, '- milk\n- eggs');
    expect(fireEvent.keyDown(box, { key: 'Tab' })).toBe(false);
    expect(lastDraft()).toBe('- milk\n  - eggs');
    fireEvent.keyDown(box, { key: 'Escape' });
    // Not taken: the browser moves focus on.
    expect(fireEvent.keyDown(box, { key: 'Tab' })).toBe(true);
    typed(box, 'Plain words');
    expect(fireEvent.keyDown(box, { key: 'Tab' })).toBe(true);
  });

  it('pastes formatted text as Markdown and plain text as it is', async () => {
    idleConversation();
    mock.drafts.set('conversation-a', { text: '', attachments: [] });
    await act(async () => conversation());
    const box = screen.getByRole('textbox', { name: 'Message' });
    const paste = (data: Record<string, string>) =>
      fireEvent.paste(box, {
        clipboardData: {
          files: [],
          getData: (type: string) => data[type] ?? '',
        },
      });
    expect(
      paste({ 'text/plain': 'plain', 'text/html': '<span>plain</span>' }),
    ).toBe(true);
    expect(
      paste({
        'text/plain': 'One Two',
        'text/html': '<ul><li><b>One</b></li><li>Two</li></ul>',
      }),
    ).toBe(false);
    expect(lastDraft()).toBe('- **One**\n- Two');
  });

  it('on a phone, one with a stylus too, Return adds a line and Send sends', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: ['(pointer: coarse)', '(any-pointer: fine)'].includes(query),
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    try {
      idleConversation();
      mock.drafts.set('conversation-a', { text: 'Line one', attachments: [] });
      await act(async () => conversation());
      const box = screen.getByRole('textbox', { name: 'Message' });
      expect(box).toHaveAttribute('enterkeyhint', 'enter');
      expect(box).toHaveAccessibleDescription(
        'Return adds a line; use Send to send.',
      );
      // Not taken: the keyboard's Return adds the line.
      expect(fireEvent.keyDown(box, { key: 'Enter' })).toBe(true);
      expect(mock.intent).not.toHaveBeenCalled();
      await act(async () =>
        fireEvent.click(screen.getByRole('button', { name: 'Send' })),
      );
      expect(mock.intent).toHaveBeenCalledWith(
        'conversation-a',
        'conversation.submit',
        expect.objectContaining({ text: 'Line one' }),
        expect.any(String),
        expect.any(String),
        { onReceipt: expect.any(Function) },
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });
});

it('says whose plan pays only while the chat uses the official ChatGPT sign-in (C1)', async () => {
  idleConversation();
  mock.state.workspace!.controls!.model_selection = {
    provider_id: 'chatgpt_siwc',
    model_ref: 'model:chatgpt_siwc:gpt-5.5',
  };
  let rendered!: ReturnType<typeof conversation>;
  await act(async () => {
    rendered = conversation();
  });
  expect(screen.getByText('Using ChatGPT plan')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Manage usage' })).toHaveAttribute(
    'href',
    'https://chatgpt.com/settings/usage',
  );
  rendered.unmount();
  // The Codex sign-in uses the plan too, but OpenAI's line is the official programme's.
  idleConversation();
  mock.state.workspace!.controls!.model_selection = {
    provider_id: 'codex',
    model_ref: 'model:codex:gpt-5.5',
  };
  await act(async () => {
    conversation();
  });
  expect(screen.queryByText('Using ChatGPT plan')).toBeNull();
  expect(screen.queryByRole('link', { name: 'Manage usage' })).toBeNull();
});
