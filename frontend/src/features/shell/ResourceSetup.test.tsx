import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { beforeEach, expect, it, onTestFinished, vi } from 'vitest';
import type {
  CommandReceipt,
  ResourceChoice,
  ResourceChoicePage,
} from '../../api/types';
import { DialogFooterContext } from '../../ui/dialog-footer';
import ResourceSetup, { type ResourceSetupEntry } from './ResourceSetup';
import { SetupSessions, setupSessions } from './setup-state';

const mock = vi.hoisted(() => ({
  controller: {
    getSnapshot: vi.fn(),
    getSelectionVersion: vi.fn(),
    deckSetup: vi.fn(),
    artifactSetup: vi.fn(),
    workspaceFor: vi.fn(),
    receipt: vi.fn(),
    intent: vi.fn(),
    library: vi.fn(),
    selectConversation: vi.fn(),
    workspaceFolders: vi.fn(),
    conversationDocuments: vi.fn(async () => undefined),
    savedDocuments: vi.fn(async () => ({ items: [], next_cursor: null })),
  },
  platform: { selectFolder: vi.fn(), discover: vi.fn() },
  navigate: vi.fn(),
  routeKey: 'opening-route',
  selectionVersion: 1,
  handshake: { instance_id: '', client_session_id: 'session' },
  status: undefined as string | undefined,
  lineDown: false,
  overlay: { notify: vi.fn(), open: vi.fn(), close: vi.fn() },
}));
vi.mock('react-router-dom', async (original) => ({
  ...(await original<typeof import('react-router-dom')>()),
  useNavigate: () => mock.navigate,
  useLocation: () => ({ key: mock.routeKey }),
}));
vi.mock('../../runtime', () => ({
  useRuntime: () => ({ controller: mock.controller, platform: mock.platform }),
  useClientState: () => ({
    handshake: mock.lineDown ? null : mock.handshake,
    lastHandshake: mock.handshake,
    status: mock.status,
  }),
}));
vi.mock('../../ui/overlays', () => ({ useOverlay: () => mock.overlay }));
const result = (id: string): CommandReceipt => ({
  command_id: id,
  status: 'completed',
  conversation_id: 'conversation-a',
  binding_id: 'binding-a',
  resource_id: 'deck-a',
  resource_kind: 'artifact',
  resource_revision: 'resource-1',
  setup_command_id: id,
  confirmed_stages: ['created', 'conversation', 'associated', 'bound'],
});

it('keeps an admitting result reconcilable and never offers a duplicate create', async () => {
  const key = setupSessions.scope(mock.handshake.instance_id, 'conversation-a');
  setupSessions.reserve(key, 'pending-command');
  mock.controller.receipt.mockResolvedValue({
    command_id: 'pending-command',
    status: 'admitting',
  });
  await act(async () => {
    view();
  });
  expect(
    screen.getByRole('button', { name: 'Check setup' }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: 'Create Deck' }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: 'Create another' }),
  ).not.toBeInTheDocument();
  expect(mock.controller.intent).not.toHaveBeenCalled();
});

it.each(['Home route', 'A-B-A selection', 'new session'])(
  'retains a late global setup receipt without presentation changes after %s',
  async (change) => {
    let finish!: (receipt: CommandReceipt) => void;
    mock.controller.intent.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    );
    const onPanel = vi.fn();
    const element = () => (
      <MemoryRouter>
        <ResourceSetup conversationId={null} onPanel={onPanel} />
      </MemoryRouter>
    );
    const rendered = render(element());
    await act(async () => {});
    await act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'Create Deck' })),
    );
    const commandId = mock.controller.intent.mock.calls[0][4];
    if (change === 'Home route') mock.routeKey = 'home-route';
    else if (change === 'A-B-A selection') mock.selectionVersion += 2;
    else mock.handshake.client_session_id = 'replacement-session';
    await act(async () => rendered.rerender(element()));
    await act(async () => finish(result(commandId)));
    expect(mock.navigate).not.toHaveBeenCalled();
    expect(onPanel).not.toHaveBeenCalled();
    expect(mock.overlay.notify).toHaveBeenCalledWith(
      'Resource setup completed. Open its conversation when ready.',
    );
    expect(
      setupSessions.read(setupSessions.scope(mock.handshake.instance_id, null))
        .receipt?.command_id,
    ).toBe(commandId);
    await act(async () =>
      fireEvent.click(
        screen.getByRole('button', { name: 'Open conversation' }),
      ),
    );
    expect(mock.navigate).toHaveBeenCalledWith('/conversations/conversation-a');
    expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  },
);

it('never restores an opaque folder grant after reopening with a new handshake', async () => {
  mock.platform.selectFolder.mockResolvedValue({
    status: 'ok',
    value: { kind: 'folder', reference: 'fixture-secret-grant' },
  });
  let rendered!: ReturnType<typeof view>;
  await act(async () => {
    rendered = view();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('radio', { name: 'Code folder' }));
  });
  await act(async () => {
    fireEvent.change(screen.getByLabelText('Folder setup'), {
      target: { value: 'existing_folder' },
    });
    fireEvent.click(
      screen.getByRole('button', { name: 'Choose existing folder' }),
    );
  });
  expect(screen.getByText('Selected: Authorized folder')).toBeInTheDocument();
  const key = setupSessions.scope(mock.handshake.instance_id, 'conversation-a');
  expect(sessionStorage.getItem(key)).not.toContain('fixture-secret-grant');
  rendered.unmount();
  mock.handshake.client_session_id = 'replacement-session';
  await act(async () => {
    view();
  });
  expect(
    screen.queryByText('Selected: Selected fixture'),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole('button', { name: 'Register folder' }),
  ).toBeDisabled();
  expect(mock.controller.intent).not.toHaveBeenCalled();
});
function view(
  conversationId: string | null = 'conversation-a',
  initialEntry?: ResourceSetupEntry,
) {
  return render(
    <MemoryRouter>
      <ResourceSetup
        conversationId={conversationId}
        onPanel={vi.fn()}
        initialEntry={initialEntry}
      />
    </MemoryRouter>,
  );
}
const discovered = (kind: 'pywebview' | 'browser') => ({
  status: 'ok' as const,
  value: {
    kind,
    platform:
      kind === 'pywebview' ? ('windows' as const) : ('browser' as const),
    capabilities: kind === 'pywebview' ? ['select_folder'] : [],
  },
});
beforeEach(() => {
  vi.clearAllMocks();
  sessionStorage.clear();
  mock.platform.discover.mockResolvedValue(discovered('pywebview'));
  mock.handshake.instance_id = crypto.randomUUID();
  mock.status = undefined;
  mock.routeKey = 'opening-route';
  mock.selectionVersion = 1;
  mock.controller.getSelectionVersion.mockImplementation(
    () => mock.selectionVersion,
  );
  mock.navigate.mockReset();
  mock.controller.selectConversation.mockReset();
  mock.controller.selectConversation.mockResolvedValue(undefined);
  mock.controller.getSnapshot.mockReturnValue({
    selectedConversationId: 'conversation-a',
  });
  mock.controller.deckSetup.mockResolvedValue({
    mode: 'deck',
    default_template: 'blank_deck',
    default_canvas: '16:9',
    default_name: 'Untitled Deck',
    templates: [{ id: 'blank_deck', label: 'Blank Deck' }],
    canvases: [{ id: '16:9', label: 'Wide' }],
    default_brand: 'Default brand',
  });
  mock.controller.workspaceFor.mockResolvedValue({
    conversation_id: 'conversation-a',
    revision: '4',
    controls: {
      model_selection: {
        provider_id: 'fixture',
        model_ref: 'fixture::shown-model',
      },
      profile_id: 'profile-a',
      runtime_mode: 'agent',
      approval_mode: 'ask',
    },
    profiles: [{ id: 'profile-a', label: 'Shown profile' }],
    resources: [
      {
        resource_ref: 'conversation-a:binding-a',
        resource_revision: 'resource-1',
        title: 'Saved Deck',
        available: true,
        binding: {
          binding_id: 'binding-a',
          kind: 'artifact',
          resource_id: 'deck-a',
          revision: '1',
          role: 'context',
        },
      },
    ],
    actions: [{ action: 'generate', ready: true }],
  });
  mock.controller.intent.mockImplementation(
    async (_target, _kind, _payload, _revision, id) => result(id),
  );
});

it.each([
  ['document', 'Document'],
  ['landing', 'Landing page'],
  ['app_mockup', 'App mockup'],
  ['storyboard', 'Storyboard'],
])(
  'creates %s with its own advertised defaults and no generation',
  async (mode, label) => {
    mock.controller.artifactSetup.mockResolvedValue({
      mode,
      templates: [{ id: `blank_${mode}`, label: 'Blank' }],
      canvases: [{ id: 'native', label: 'Native canvas' }],
      default_template: `blank_${mode}`,
      default_canvas: 'native',
      default_name: `Untitled ${label}`,
      default_brand: 'Default brand',
    });
    await act(async () => view());
    await act(async () =>
      fireEvent.change(screen.getByLabelText('Design type'), {
        target: { value: mode },
      }),
    );
    expect(mock.controller.artifactSetup).toHaveBeenCalledWith(
      mode,
      expect.any(AbortSignal),
    );
    await act(async () =>
      fireEvent.click(screen.getByRole('button', { name: `Create ${label}` })),
    );
    expect(mock.controller.intent).toHaveBeenCalledTimes(1);
    expect(mock.controller.intent.mock.calls[0][2]).toMatchObject({
      kind: 'artifact',
      intent: 'create',
      artifact: { mode, template_id: `blank_${mode}`, aspect_ratio: 'native' },
    });
    expect(mock.controller.intent.mock.calls[0][2]).not.toHaveProperty('deck');
  },
);

it('switches to the canvas a template is made for, which Advanced can still change', async () => {
  mock.controller.artifactSetup.mockResolvedValue({
    mode: 'app_mockup',
    templates: [
      { id: 'blank_app_mockup', label: 'Blank App Mockup', canvas: 'phone' },
      {
        id: 'dashboard_desktop',
        label: 'Dashboard — Desktop SaaS',
        canvas: 'desktop',
      },
      { id: 'no_canvas', label: 'Any canvas', canvas: '' },
    ],
    canvases: [
      { id: 'phone', label: 'Phone · 390×844' },
      { id: 'desktop', label: 'Desktop · 1440×900' },
    ],
    default_template: 'blank_app_mockup',
    default_canvas: 'phone',
    default_name: 'Untitled App mockup',
    default_brand: 'Default brand',
  });
  await act(async () => view());
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Design type'), {
      target: { value: 'app_mockup' },
    }),
  );
  expect(screen.getByLabelText('Canvas')).toHaveValue('phone');
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Template'), {
      target: { value: 'dashboard_desktop' },
    }),
  );
  expect(screen.getByLabelText('Canvas')).toHaveValue('desktop');
  // A template without a canvas of its own keeps the one chosen.
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Template'), {
      target: { value: 'no_canvas' },
    }),
  );
  expect(screen.getByLabelText('Canvas')).toHaveValue('desktop');
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Template'), {
      target: { value: 'dashboard_desktop' },
    }),
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Create App mockup' })),
  );
  expect(mock.controller.intent.mock.calls[0][2]).toMatchObject({
    artifact: {
      mode: 'app_mockup',
      template_id: 'dashboard_desktop',
      aspect_ratio: 'desktop',
    },
  });
});

it('says the desktop app is reconnecting, not that it needs the desktop window (B231)', async () => {
  mock.platform.selectFolder.mockResolvedValue({
    status: 'unavailable',
    reason: 'native_reconnecting',
  });
  await act(async () => view(null, { kind: 'workspace', mode: 'create' }));
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Folder setup'), {
      target: { value: 'empty_folder' },
    }),
  );
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Choose parent folder' }),
    ),
  );
  expect(
    screen.getByText(
      'Desktop features are reconnecting. Try again in a moment.',
    ),
  ).toBeInTheDocument();
  expect(screen.queryByText(/requires the local desktop window/)).toBeNull();
});

it('requires an explicit name and parent before creating one empty workspace', async () => {
  mock.platform.selectFolder.mockResolvedValue({
    status: 'ok',
    value: { kind: 'folder', reference: 'parent-grant' },
  });
  await act(async () => view(null, { kind: 'workspace', mode: 'create' }));
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Folder setup'), {
      target: { value: 'empty_folder' },
    }),
  );
  const create = screen.getByRole('button', { name: 'Create empty workspace' });
  expect(create).toBeDisabled();
  await act(async () =>
    fireEvent.change(screen.getByLabelText('New folder name'), {
      target: { value: 'New project' },
    }),
  );
  expect(create).toBeDisabled();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Choose parent folder' }),
    ),
  );
  expect(create).toBeEnabled();
  expect(mock.controller.intent).not.toHaveBeenCalled();
  await act(async () => fireEvent.click(create));
  expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  expect(mock.controller.intent.mock.calls[0][2]).toMatchObject({
    kind: 'workspace',
    intent: 'create',
    folder_grant: 'parent-grant',
    empty_workspace: { folder_name: 'New project' },
  });
  expect(
    sessionStorage.getItem(
      setupSessions.scope(mock.handshake.instance_id, null),
    ),
  ).not.toContain('parent-grant');
});

it('clones only after a URL and local parent are chosen, with one command', async () => {
  mock.platform.selectFolder.mockResolvedValue({
    status: 'ok',
    value: { kind: 'folder', reference: 'clone-parent-grant' },
  });
  await act(async () => view(null, { kind: 'workspace', mode: 'create' }));
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Folder setup'), {
      target: { value: 'clone_repository' },
    }),
  );
  const clone = screen.getByRole('button', { name: 'Clone repository' });
  expect(clone).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Repository URL'), {
    target: { value: 'https://example.test/team/demo.git' },
  });
  expect(clone).toBeDisabled();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Choose parent folder' }),
    ),
  );
  expect(clone).toBeEnabled();
  expect(mock.controller.intent).not.toHaveBeenCalled();
  await act(async () => fireEvent.click(clone));
  // A new conversation starts at Ask: the download is confirmed first.
  const confirm = screen.getByRole('group', { name: 'Confirm the download' });
  expect(confirm).toHaveTextContent(
    'Clone demo? Row-Bot downloads it from example.test into the folder you chose',
  );
  expect(mock.controller.intent).not.toHaveBeenCalled();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Clone' })),
  );
  expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  expect(mock.controller.intent.mock.calls[0][2]).toMatchObject({
    kind: 'workspace',
    intent: 'create',
    folder_grant: 'clone-parent-grant',
    clone_workspace: { repo_url: 'https://example.test/team/demo.git' },
    confirm_network: true,
  });
  expect(
    sessionStorage.getItem(
      setupSessions.scope(mock.handshake.instance_id, null),
    ),
  ).not.toContain('clone-parent-grant');
});

it('continues an unregistered folder using renewed authority without an undefined revision field', async () => {
  const original = crypto.randomUUID();
  const partial: CommandReceipt = {
    command_id: original,
    setup_command_id: original,
    status: 'partial',
    resource_kind: 'workspace',
    resource_id: 'new-folder',
    conversation_id: 'conversation-a',
    folder_reselection_required: true,
    confirmed_stages: [],
  };
  const key = setupSessions.scope(mock.handshake.instance_id, 'conversation-a');
  setupSessions.reserve(key, original);
  setupSessions.confirm(key, original, partial);
  mock.controller.receipt.mockResolvedValue(partial);
  mock.platform.selectFolder.mockResolvedValue({
    status: 'ok',
    value: { kind: 'folder', reference: 'renewed-parent' },
  });
  await act(async () => view());
  expect(screen.getByRole('button', { name: 'Continue setup' })).toBeDisabled();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Choose parent folder again' }),
    ),
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Continue setup' })),
  );
  expect(mock.controller.intent.mock.calls[0].slice(0, 4)).toEqual([
    'conversation-a',
    'resource.continue',
    { setup_command_id: original, folder_grant: 'renewed-parent' },
    '4',
  ]);
  expect(mock.controller.intent.mock.calls[0][2]).not.toHaveProperty(
    'expected_resource_revision',
  );
  // Finished: the window closes on the folder, and the next one is new.
  expect(mock.overlay.close).toHaveBeenCalledOnce();
  expect(setupSessions.read(key).commandId).toBeNull();
});

it('says a created design is ready without listing internal stages', async () => {
  const key = setupSessions.scope(mock.handshake.instance_id, 'conversation-a');
  setupSessions.reserve(key, 'done-command');
  mock.controller.receipt.mockResolvedValue(result('done-command'));
  await act(async () => {
    view();
  });
  expect(await screen.findByText('Design ready')).toBeVisible();
  expect(screen.queryByText('associated')).toBeNull();
  expect(screen.queryByText(/Resource deck-a/)).toBeNull();
});

it('retains loaded defaults when the selected design mode is selected again', async () => {
  await act(async () => view());
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Design type'), {
      target: { value: 'deck' },
    }),
  );
  expect(screen.getByRole('button', { name: 'Create Deck' })).toBeEnabled();
  expect(mock.controller.deckSetup).toHaveBeenCalledTimes(1);
});

it('offers the design templates up front, not under Advanced', async () => {
  await act(async () => view());
  expect(screen.getByLabelText('Template')).toBeVisible();
  expect(
    screen.getByRole('option', { name: 'Blank Deck' }),
  ).toBeInTheDocument();
  // The canvas stays an advanced choice.
  expect(screen.getByLabelText('Canvas')).not.toBeVisible();
});

it('opens the exact Home resource through canonical setup after refreshing its library identity', async () => {
  const saved: ResourceChoice = {
    resource_id: 'home-deck',
    kind: 'artifact',
    name: 'Home Deck',
    revision: 'home-revision',
    origin_status: 'available',
    origin_conversation_id: 'home-origin',
    available: true,
  };
  mock.controller.library.mockResolvedValue({
    items: [saved],
    next_cursor: null,
  });
  mock.controller.intent.mockImplementation(
    async (_target, _kind, _payload, _revision, id) => ({
      ...result(id),
      conversation_id: 'home-origin',
      resource_id: saved.resource_id,
      resource_revision: saved.revision,
    }),
  );
  await act(async () =>
    view(null, { kind: 'artifact', mode: 'existing', resource: saved }),
  );
  expect(
    screen.getByRole('button', { name: 'Home Deck Resource ID: home-deck' }),
  ).toHaveAttribute('aria-pressed', 'true');
  expect(mock.controller.intent).not.toHaveBeenCalled();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Open resource' })),
  );
  expect(mock.controller.intent).toHaveBeenCalledWith(
    null,
    'resource.setup',
    {
      kind: 'artifact',
      intent: 'open',
      resource_id: saved.resource_id,
      expected_resource_revision: saved.revision,
    },
    '0',
    expect.any(String),
  );
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/home-origin');
});

it('repairs a missing resource origin from one click through the durable setup command', async () => {
  const saved: ResourceChoice = {
    resource_id: 'orphan-deck',
    kind: 'artifact',
    name: 'Orphan Deck',
    revision: 'resource-revision',
    origin_status: 'repair_required',
    origin_conversation_id: 'missing-origin',
    available: true,
  };
  mock.controller.library.mockResolvedValue({
    items: [saved],
    next_cursor: null,
  });
  mock.controller.intent.mockImplementation(
    async (_target, _kind, _payload, _revision, id) => ({
      ...result(id),
      resource_id: saved.resource_id,
      resource_revision: saved.revision,
    }),
  );
  await act(async () =>
    view(null, { kind: 'artifact', mode: 'existing', resource: saved }),
  );
  expect(mock.controller.intent).not.toHaveBeenCalled();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Repair missing origin' }),
    ),
  );
  expect(mock.overlay.open).not.toHaveBeenCalled();
  expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  expect(mock.controller.intent).toHaveBeenCalledWith(
    null,
    'resource.setup',
    {
      kind: 'artifact',
      intent: 'repair',
      resource_id: saved.resource_id,
      expected_resource_revision: saved.revision,
      expected_origin_id: saved.origin_conversation_id,
    },
    '0',
    expect.any(String),
  );
});

it('opens the folder starter without creating anything or launching a picker automatically', async () => {
  await act(async () => view(null, { kind: 'workspace', mode: 'create' }));
  expect(
    screen.getByRole('button', { name: 'Create draft code folder' }),
  ).toBeEnabled();
  expect(mock.platform.selectFolder).not.toHaveBeenCalled();
  expect(mock.controller.intent).not.toHaveBeenCalled();
});

it('creates a configured draft through one receipt-backed setup command', async () => {
  await act(async () =>
    view('conversation-a', { kind: 'workspace', mode: 'create' }),
  );
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Create draft code folder' }),
    ),
  );
  expect(mock.platform.selectFolder).not.toHaveBeenCalled();
  expect(mock.controller.intent).toHaveBeenCalledWith(
    'conversation-a',
    'resource.setup',
    { kind: 'workspace', intent: 'create', draft_workspace: true },
    expect.any(String),
    expect.any(String),
  );
});

it('names a new draft from the request, or leaves the name to Row-Bot', async () => {
  await act(async () =>
    view('conversation-a', { kind: 'workspace', mode: 'create' }),
  );
  const field = screen.getByRole('textbox', { name: 'Name (optional)' });
  expect(field).toHaveAttribute('placeholder', 'Tiny date app');
  expect(field).toHaveAttribute('maxlength', '120');
  fireEvent.change(field, { target: { value: '  Tiny date app  ' } });
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Create draft code folder' }),
    ),
  );
  expect(mock.controller.intent).toHaveBeenCalledWith(
    'conversation-a',
    'resource.setup',
    {
      kind: 'workspace',
      intent: 'create',
      draft_workspace: true,
      draft_name: 'Tiny date app',
    },
    expect.any(String),
    expect.any(String),
  );
});

const FOLDER_PICKS = ['existing_folder', 'empty_folder', 'clone_repository'];
const crumb = (name: string, path: string) => ({ name, path });
const ROOT_PAGES: Record<string, unknown> = {
  '': {
    path: '',
    name: 'Row-Bot',
    crumbs: [crumb('Row-Bot', '')],
    folders: [{ name: 'tide-app', path: 'tide-app', is_git: true }],
    truncated: false,
    is_root: true,
  },
  'tide-app': {
    path: 'tide-app',
    name: 'tide-app',
    crumbs: [crumb('Row-Bot', ''), crumb('tide-app', 'tide-app')],
    folders: [],
    truncated: false,
    is_root: false,
  },
};

it('without a picker, an existing folder is chosen in Row-Bot’s workspace folder (F19)', async () => {
  mock.platform.discover.mockResolvedValue(discovered('browser'));
  mock.controller.workspaceFolders.mockImplementation(
    async (path: string) => ROOT_PAGES[path],
  );
  mock.controller.workspaceFor.mockResolvedValue({
    revision: '4',
    controls: { approval_mode: 'approve' },
  });
  mock.controller.intent.mockResolvedValue({
    ...result('register-1'),
    resource_kind: 'workspace',
  });
  setupSessions.update(
    setupSessions.scope(mock.handshake.instance_id, 'conversation-a'),
    { kind: 'workspace', workspaceMode: 'existing_folder' },
  );
  await act(async () => view('conversation-a'));
  const setup = screen.getByRole('combobox', { name: 'Folder setup' });
  // Every folder setup works without the desktop app now.
  expect(setup).toHaveValue('existing_folder');
  for (const value of FOLDER_PICKS)
    expect(
      setup.querySelector(`option[value="${value}"]`) as HTMLOptionElement,
    ).toBeEnabled();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Choose existing folder' }),
    ),
  );
  expect(mock.platform.selectFolder).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'Use Row-Bot' })).toBeDisabled();
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'tide-app, Git repository' }),
    ),
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Use tide-app' })),
  );
  expect(screen.getByText('Selected: Row-Bot › tide-app')).toBeVisible();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Register folder' })),
  );
  expect(mock.controller.intent).toHaveBeenCalledWith(
    'conversation-a',
    'resource.setup',
    { kind: 'workspace', intent: 'create', root_folder: 'tide-app' },
    '4',
    expect.any(String),
  );
});

it('without a picker, a clone goes into the folder chosen there after the download is confirmed', async () => {
  mock.platform.discover.mockResolvedValue(discovered('browser'));
  mock.controller.workspaceFolders.mockImplementation(
    async (path: string) => ROOT_PAGES[path],
  );
  await act(async () => view(null, { kind: 'workspace', mode: 'create' }));
  await act(async () =>
    fireEvent.change(screen.getByLabelText('Folder setup'), {
      target: { value: 'clone_repository' },
    }),
  );
  fireEvent.change(screen.getByLabelText('Repository URL'), {
    target: { value: 'git@github.com:team/demo.git' },
  });
  await act(async () =>
    fireEvent.click(
      screen.getByRole('button', { name: 'Choose parent folder' }),
    ),
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Use Row-Bot' })),
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Clone repository' })),
  );
  expect(
    screen.getByRole('group', { name: 'Confirm the download' }),
  ).toHaveTextContent(
    "Clone demo? Row-Bot downloads it from github.com into Row-Bot, with this computer's own Git sign-in.",
  );
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Clone' })),
  );
  expect(mock.controller.intent.mock.calls[0][2]).toEqual({
    kind: 'workspace',
    intent: 'create',
    root_folder: '',
    clone_workspace: { repo_url: 'git@github.com:team/demo.git' },
    confirm_network: true,
  });
});

it('keeps every folder setup in the desktop app', async () => {
  await act(async () =>
    view('conversation-a', { kind: 'workspace', mode: 'create' }),
  );
  const setup = screen.getByRole('combobox', { name: 'Folder setup' });
  for (const value of FOLDER_PICKS)
    expect(
      setup.querySelector(`option[value="${value}"]`) as HTMLOptionElement,
    ).toBeEnabled();
  fireEvent.change(setup, { target: { value: 'existing_folder' } });
  expect(setup).toHaveValue('existing_folder');
  expect(
    screen.getByRole('button', { name: 'Choose existing folder' }),
  ).toBeEnabled();
  expect(mock.controller.workspaceFolders).not.toHaveBeenCalled();
});

it('protects an unresolved setup receipt from a new Home starter', async () => {
  const scope = setupSessions.scope(mock.handshake.instance_id, null);
  setupSessions.reserve(scope, 'pending-before-home');
  mock.controller.receipt.mockResolvedValue({
    command_id: 'pending-before-home',
    status: 'admitting',
  });
  await act(async () => view(null, { kind: 'workspace', mode: 'create' }));
  expect(setupSessions.read(scope).commandId).toBe('pending-before-home');
  expect(setupSessions.read(scope).kind).toBe('artifact');
  expect(
    screen.getByText(/Check the earlier setup before starting another/),
  ).toBeVisible();
  expect(mock.controller.intent).not.toHaveBeenCalled();
});

it.each(['changed', 'missing', 'unavailable'])(
  'requires a fresh selection when the Home resource is %s',
  async (condition) => {
    const saved: ResourceChoice = {
      resource_id: 'home-stale',
      kind: 'artifact',
      name: 'Old Deck',
      revision: 'old-revision',
      origin_status: 'available',
      available: true,
    };
    mock.controller.library.mockResolvedValue({
      items:
        condition === 'missing'
          ? []
          : [
              {
                ...saved,
                revision:
                  condition === 'changed' ? 'new-revision' : saved.revision,
                available: condition !== 'unavailable',
              },
            ],
    });
    await act(async () =>
      view(null, { kind: 'artifact', mode: 'existing', resource: saved }),
    );
    expect(
      screen.getByRole('button', { name: 'Open resource' }),
    ).toBeDisabled();
    expect(
      screen.getByText(/This saved resource changed or is unavailable/),
    ).toBeVisible();
    expect(mock.controller.intent).not.toHaveBeenCalled();
  },
);

it('retains setup inputs when closed and restored without performing a mutation', async () => {
  let rendered!: ReturnType<typeof view>;
  await act(async () => {
    rendered = view();
  });
  fireEvent.change(screen.getByLabelText('Name (optional)'), {
    target: { value: 'Retained title' },
  });
  fireEvent.change(screen.getByLabelText('Brief (optional)'), {
    target: { value: 'Retained brief' },
  });
  rendered.unmount();
  await act(async () => {
    view();
  });
  expect(screen.getByLabelText('Name (optional)')).toHaveValue(
    'Retained title',
  );
  expect(screen.getByLabelText('Brief (optional)')).toHaveValue(
    'Retained brief',
  );
  expect(mock.controller.intent).not.toHaveBeenCalled();
});

it('reopens a lost setup response through its saved receipt without recreating the Deck', async () => {
  mock.controller.intent.mockRejectedValue(new TypeError('Lost response'));
  let rendered!: ReturnType<typeof view>;
  await act(async () => {
    rendered = view();
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Create Deck' }));
  });
  const id = mock.controller.intent.mock.calls[0][4];
  const key = setupSessions.scope(mock.handshake.instance_id, 'conversation-a');
  expect(setupSessions.read(key).commandId).toBe(id);
  rendered.unmount();
  mock.controller.receipt.mockResolvedValue(result(id));
  await act(async () => {
    view();
  });
  expect(mock.controller.receipt).toHaveBeenCalledWith(
    id,
    expect.any(AbortSignal),
  );
  expect(
    screen.getByText(/^(Design ready|Code folder ready|Ready)$/),
  ).toBeInTheDocument();
  expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  expect(
    screen.getByRole('button', { name: 'Create another' }),
  ).toBeInTheDocument();
});

it('makes a design lost before it reached Row-Bot once it is asked again, under the same id (U37)', async () => {
  mock.controller.intent.mockRejectedValueOnce(new TypeError('Failed'));
  let rendered!: ReturnType<typeof view>;
  await act(async () => {
    rendered = view();
  });
  fireEvent.change(screen.getByLabelText('Name (optional)'), {
    target: { value: 'Garden' },
  });
  const create = () =>
    act(async () =>
      fireEvent.click(screen.getByRole('button', { name: 'Create Deck' })),
    );
  await create();
  rendered.unmount();
  mock.controller.receipt.mockRejectedValue({ code: 'not_found' });
  await act(async () => view());
  expect(screen.getByLabelText('Name (optional)')).toHaveValue('Garden');

  mock.controller.intent.mockImplementation(async (...args: unknown[]) =>
    result(args[4] as string),
  );
  await create();

  const [lost, again] = mock.controller.intent.mock.calls;
  expect(again).toEqual(lost);
  expect(screen.queryByRole('alert')).toBeNull();
});

it('brings what went wrong into view, and says in plain words that a setup is open (U132)', async () => {
  const seen = vi.fn<(element: Element) => void>();
  const before = Object.getOwnPropertyDescriptor(
    Element.prototype,
    'scrollIntoView',
  );
  Element.prototype.scrollIntoView = function () {
    seen(this);
  };
  onTestFinished(() => {
    if (before)
      Object.defineProperty(Element.prototype, 'scrollIntoView', before);
    else Reflect.deleteProperty(Element.prototype, 'scrollIntoView');
  });
  mock.status = 'ready';
  mock.controller.intent.mockRejectedValueOnce(new TypeError('Failed'));
  let answer!: (cause: unknown) => void;
  mock.controller.receipt.mockReturnValue(
    new Promise((_, reject) => (answer = reject)),
  );
  await act(async () => view(null, { kind: 'artifact', mode: 'create' }));
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Create Deck' })),
  );
  expect(
    await screen.findByText("Row-Bot hasn't confirmed this setup yet."),
  ).toBeVisible();

  // Asked by itself, a second after the line is back.
  await vi.waitFor(
    () => expect(mock.controller.receipt).toHaveBeenCalled(),
    3_000,
  );
  await act(async () => answer({ code: 'not_found' }));

  const alert = screen.getByRole('alert');
  expect(alert).toHaveTextContent('nothing was made');
  expect(seen).toHaveBeenCalledWith(alert);
});

it('says only "Design ready" once a design whose answer was lost turns out made (U132)', async () => {
  mock.status = 'ready';
  mock.controller.intent.mockRejectedValueOnce(new TypeError('Failed'));
  mock.controller.receipt.mockImplementation(async (id: string) => result(id));
  await act(async () => view(null, { kind: 'artifact', mode: 'create' }));
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Create Deck' })),
  );
  expect(await screen.findByText(/^(Design ready|Ready)$/)).toBeVisible();
  expect(screen.queryByRole('alert')).toBeNull();
});

it('lets a design be made when its press was lost and the page never saw the line go (U37)', async () => {
  mock.status = 'ready';
  mock.controller.intent.mockRejectedValueOnce(new TypeError('Failed'));
  mock.controller.receipt.mockRejectedValue({ code: 'not_found' });
  vi.useFakeTimers();
  onTestFinished(() => void vi.useRealTimers());
  await act(async () => view(null, { kind: 'artifact', mode: 'create' }));
  fireEvent.change(screen.getByLabelText('Name (optional)'), {
    target: { value: 'Garden' },
  });
  const create = () => screen.getByRole('button', { name: 'Create Deck' });
  await act(async () => fireEvent.click(create()));

  await act(async () => vi.advanceTimersByTimeAsync(1_100));

  expect(create()).toBeEnabled();
  expect(screen.getByRole('alert')).toHaveTextContent('nothing was made');
  expect(screen.getByLabelText('Name (optional)')).toHaveValue('Garden');
  mock.controller.intent.mockImplementation(async (...args: unknown[]) =>
    result(args[4] as string),
  );
  await act(async () => fireEvent.click(create()));
  const [lost, again] = mock.controller.intent.mock.calls;
  expect(again).toEqual(lost);
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(mock.controller.intent).toHaveBeenCalledTimes(2);
});

it.each([
  ['New design', 'artifact', 'Create Deck'],
  ['New code folder', 'workspace', 'Create draft code folder'],
] as const)(
  'opens %s after a reload when the setup before it never reached Row-Bot (U37)',
  async (_name, kind, button) => {
    // What a page that is gone left in this tab.
    const scope = setupSessions.scope(mock.handshake.instance_id, null);
    const gone = new SetupSessions(() => sessionStorage);
    gone.update(scope, { name: 'Garden' });
    gone.reserve(scope, 'lost-command');
    mock.status = 'ready';
    mock.controller.receipt.mockRejectedValue({ code: 'not_found' });
    mock.controller.intent.mockImplementation(async (...args: unknown[]) =>
      result(args[4] as string),
    );

    await act(async () => view(null, { kind, mode: 'create' }));

    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByText(/earlier setup/i)).toBeNull();
    expect(screen.getByLabelText(/^Name/)).toHaveValue('Garden');
    const create = screen.getByRole('button', { name: button });
    expect(create).toBeEnabled();
    await act(async () => fireEvent.click(create));
    expect(mock.controller.intent).toHaveBeenCalledOnce();
  },
);

it('creates a design and starts its first draft in one step (U35)', async () => {
  let rendered!: ReturnType<typeof view>;
  await act(async () => {
    rendered = view();
  });
  fireEvent.change(screen.getByLabelText('Brief (optional)'), {
    target: { value: 'First draft brief' },
  });
  // A brief means "draft it now" unless switched off.
  expect(screen.getByRole('switch', { name: 'Draft it now' })).toBeChecked();
  mock.controller.intent
    .mockImplementationOnce(async (_target, _kind, _payload, _revision, id) =>
      result(id),
    )
    .mockImplementationOnce(
      async (_target, _kind, _payload, _revision, id) => ({
        command_id: id,
        status: 'accepted',
      }),
    );
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Create Deck' }));
  });
  expect(mock.controller.intent).toHaveBeenCalledTimes(2);
  expect(mock.controller.intent.mock.calls[0][1]).toBe('resource.setup');
  expect(mock.controller.intent.mock.calls[1][1]).toBe('conversation.submit');
  expect(mock.controller.workspaceFor).toHaveBeenCalledWith('conversation-a');
  expect(mock.controller.intent.mock.calls[1][2]).toMatchObject({
    text: 'First draft brief',
    model_selection: { model_ref: 'fixture::shown-model' },
    write_targets: [
      {
        binding_id: 'binding-a',
        resource_id: 'deck-a',
        resource_revision: 'resource-1',
      },
    ],
  });
  // The dialog closes: the panel shows the draft being written.
  expect(mock.overlay.close).toHaveBeenCalled();
  // Opened again, it's ready for another design, not still on this one (U22).
  rendered.unmount();
  await act(async () => {
    view();
  });
  expect(mock.controller.intent).toHaveBeenCalledTimes(2);
  expect(screen.queryByText('Design ready')).toBeNull();
  expect(screen.getByLabelText('Brief (optional)')).toHaveValue('');
  expect(screen.getByRole('button', { name: 'Create Deck' })).toBeEnabled();
});

it('keeps what was written while the line is down, then closes and starts fresh once the design is made', async () => {
  onTestFinished(() => void (mock.lineDown = false));
  let made!: (receipt: CommandReceipt) => void;
  mock.controller.intent.mockReturnValueOnce(
    new Promise((resolve) => (made = resolve)),
  );
  const again = () => (
    <MemoryRouter>
      <ResourceSetup conversationId="conversation-a" onPanel={vi.fn()} />
    </MemoryRouter>
  );
  const rendered = render(again());
  await act(async () => {});
  fireEvent.change(screen.getByLabelText('Name (optional)'), {
    target: { value: 'Garden' },
  });
  const line = async (down: boolean) => {
    mock.lineDown = down;
    await act(async () => rendered.rerender(again()));
  };
  await line(true);
  expect(screen.getByLabelText('Name (optional)')).toHaveValue('Garden');
  await line(false);

  // And once more while the design is being made.
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Create Deck' })),
  );
  await line(true);
  await line(false);
  await act(async () => made(result(mock.controller.intent.mock.calls[0][4])));

  expect(mock.overlay.close).toHaveBeenCalledOnce();
  expect(mock.overlay.open).not.toHaveBeenCalled();
  rendered.unmount();
  await act(async () => view());
  expect(screen.getByLabelText('Name (optional)')).toHaveValue('');
  expect(screen.getByRole('button', { name: 'Create Deck' })).toBeEnabled();
});

it('starts fresh after a design that was finished in a closed window (U22)', async () => {
  const scope = setupSessions.scope(mock.handshake.instance_id, null);
  setupSessions.reserve(scope, 'made-earlier');
  setupSessions.confirm(scope, 'made-earlier', result('made-earlier'));
  await act(async () => view(null, { kind: 'workspace', mode: 'create' }));
  expect(screen.queryByText(/Check the earlier setup/)).toBeNull();
  expect(setupSessions.read(scope)).toMatchObject({
    kind: 'workspace',
    commandId: null,
    receipt: null,
  });
});

it('creates without drafting when Draft it now is off', async () => {
  await act(async () => {
    view();
  });
  fireEvent.change(screen.getByLabelText('Brief (optional)'), {
    target: { value: 'A brief for later' },
  });
  fireEvent.click(screen.getByRole('switch', { name: 'Draft it now' }));
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Create Deck' }));
  });
  expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  expect(mock.overlay.close).toHaveBeenCalledOnce();
});

it('keeps the dialog, with the reason, when no model is ready to draft', async () => {
  const ready = await mock.controller.workspaceFor('conversation-a');
  mock.controller.workspaceFor.mockResolvedValue({
    ...ready,
    controls: { ...ready.controls, model_selection: null },
  });
  await act(async () => {
    view();
  });
  fireEvent.change(screen.getByLabelText('Brief (optional)'), {
    target: { value: 'First draft brief' },
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Create Deck' }));
  });
  expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  expect(mock.overlay.close).not.toHaveBeenCalled();
  expect(
    screen.getByRole('region', { name: 'First draft generation' }),
  ).toBeInTheDocument();
});

it.each([null, 'conversation-a'])(
  'distinguishes equal resource names and captures the second identity for %s',
  async (conversationId) => {
    const choices: ResourceChoice[] = ['first', 'second'].map((suffix) => ({
      resource_id: `deck-identical-prefix-${suffix}`,
      kind: 'artifact',
      name: 'Untitled Deck',
      revision: `revision-${suffix}`,
      origin_conversation_id: `origin-${suffix}`,
      origin_status: 'available',
      available: true,
    }));
    mock.controller.library.mockResolvedValue({
      items: choices,
      next_cursor: null,
    });
    mock.controller.intent.mockImplementation(
      async (_target, _kind, payload, _revision, id) => ({
        ...result(id),
        conversation_id: conversationId ?? 'origin-second',
        resource_id: payload.resource_id,
        resource_revision: payload.expected_resource_revision,
      }),
    );
    await act(async () => {
      view(conversationId);
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('radio', { name: 'Open saved' }));
    });
    const first = screen.getByRole('button', {
      name: 'Untitled Deck Resource ID: deck-identical-prefix-first',
    });
    const second = screen.getByRole('button', {
      name: 'Untitled Deck Resource ID: deck-identical-prefix-second',
    });
    expect(
      screen.getByText('Resource ID: deck-identical-prefix-second'),
    ).toBeVisible();
    fireEvent.click(second);
    expect(first).toHaveAttribute('aria-pressed', 'false');
    expect(second).toHaveAttribute('aria-pressed', 'true');
    // A later focus change cannot replace the captured Add destination.
    if (conversationId)
      mock.controller.getSnapshot.mockReturnValue({
        selectedConversationId: 'conversation-b',
      });
    await act(async () => {
      fireEvent.click(
        screen.getByRole('button', {
          name: conversationId ? 'Add to this conversation' : 'Open resource',
        }),
      );
    });
    expect(mock.controller.intent).toHaveBeenCalledExactlyOnceWith(
      conversationId,
      'resource.setup',
      {
        kind: 'artifact',
        intent: conversationId ? 'add' : 'open',
        resource_id: 'deck-identical-prefix-second',
        expected_resource_revision: 'revision-second',
      },
      conversationId ? '4' : '0',
      expect.any(String),
    );
    if (conversationId) {
      expect(mock.navigate).not.toHaveBeenCalled();
      expect(mock.controller.selectConversation).not.toHaveBeenCalled();
    } else {
      expect(
        mock.controller.selectConversation,
      ).toHaveBeenCalledExactlyOnceWith('origin-second');
      expect(mock.navigate).toHaveBeenCalledExactlyOnceWith(
        '/conversations/origin-second',
      );
    }
  },
);

it.each(['global completion', 'explicit open'])(
  'selects the draft owner before navigation while %s selection is still loading',
  async (entry) => {
    let selected = 'conversation-a';
    const drafts = new Map([['conversation-a', 'Keep draft A']]);
    const order: string[] = [];
    let finishSelection!: () => void;
    const pending = new Promise<void>((resolve) => {
      finishSelection = resolve;
    });
    mock.controller.getSnapshot.mockImplementation(() => ({
      selectedConversationId: selected,
    }));
    mock.controller.selectConversation.mockImplementation((target: string) => {
      order.push(`select:${target}`);
      selected = target;
      return pending;
    });
    mock.navigate.mockImplementation((path: string) => {
      order.push(`navigate:${path}`);
      // Model an immediate composer edit at route change, before /open resolves.
      drafts.set(
        mock.controller.getSnapshot().selectedConversationId,
        'Draft B while loading',
      );
    });
    if (entry === 'global completion') {
      mock.controller.intent.mockImplementation(
        async (_target, _kind, _payload, _revision, id) => ({
          ...result(id),
          conversation_id: 'conversation-b',
        }),
      );
      await act(async () => {
        view(null);
      });
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Create Deck' }));
      });
    } else {
      const key = setupSessions.scope(
        mock.handshake.instance_id,
        'conversation-a',
      );
      setupSessions.reserve(key, 'saved-command');
      mock.controller.receipt.mockResolvedValue({
        ...result('saved-command'),
        conversation_id: 'conversation-b',
      });
      await act(async () => {
        view();
      });
      fireEvent.click(
        screen.getByRole('button', { name: 'Open conversation' }),
      );
    }
    expect(order).toEqual([
      'select:conversation-b',
      'navigate:/conversations/conversation-b',
    ]);
    expect(drafts.get('conversation-a')).toBe('Keep draft A');
    expect(drafts.get('conversation-b')).toBe('Draft B while loading');
    await act(async () => {
      finishSelection();
      await pending;
    });
    expect(mock.controller.selectConversation).toHaveBeenCalledTimes(1);
    expect(mock.navigate).toHaveBeenCalledTimes(1);
  },
);

it('opens an already selected outcome without selecting it again, and closes (U22)', async () => {
  await act(async () => {
    view(null);
  });
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Create Deck' }));
  });
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/conversation-a');
  expect(mock.controller.selectConversation).not.toHaveBeenCalled();
  expect(mock.overlay.close).toHaveBeenCalledOnce();
});

it('does not navigate or select when a late global completion belongs to an earlier focus', async () => {
  let finish!: (receipt: CommandReceipt) => void;
  mock.controller.intent.mockImplementation(
    () =>
      new Promise<CommandReceipt>((resolve) => {
        finish = resolve;
      }),
  );
  await act(async () => {
    view(null);
  });
  fireEvent.click(screen.getByRole('button', { name: 'Create Deck' }));
  const commandId = mock.controller.intent.mock.calls[0][4];
  mock.controller.getSnapshot.mockReturnValue({
    selectedConversationId: 'conversation-c',
  });
  await act(async () => {
    finish({ ...result(commandId), conversation_id: 'conversation-b' });
  });
  expect(mock.controller.selectConversation).not.toHaveBeenCalled();
  expect(mock.navigate).not.toHaveBeenCalled();
  expect(mock.overlay.notify).toHaveBeenCalledWith(
    'Resource setup completed. Open its conversation when ready.',
  );
});

const savedWorkspace: ResourceChoice = {
  kind: 'workspace',
  resource_id: 'workspace-saved',
  name: 'Saved workspace',
  revision: 'workspace-revision',
  available: true,
  origin_status: 'available',
  origin_conversation_id: 'original-history',
};
const newWorkspaceConversation = (id: string): CommandReceipt => ({
  ...result(id),
  conversation_id: 'separate-history',
  resource_id: savedWorkspace.resource_id,
  resource_kind: 'workspace',
  resource_revision: savedWorkspace.revision,
  setup_intent: 'new_conversation',
  confirmed_stages: ['conversation', 'bound'],
});
async function savedWorkspaceView(conversationId: string | null = null) {
  setupSessions.update(
    setupSessions.scope(mock.handshake.instance_id, conversationId),
    { kind: 'workspace', mode: 'existing', selected: savedWorkspace },
  );
  mock.controller.library.mockResolvedValue({ items: [savedWorkspace] });
  let rendered!: ReturnType<typeof view>;
  await act(async () => {
    rendered = view(conversationId);
  });
  return rendered;
}
const newWorkspaceButton = () =>
  screen.getByRole('button', {
    name: 'New conversation with this workspace',
  });

it('explicitly starts separate workspace history with the saved identity and selects before navigating', async () => {
  const order: string[] = [];
  mock.controller.selectConversation.mockImplementation(async (id) => {
    order.push(`select:${id}`);
  });
  mock.navigate.mockImplementation((path) => {
    order.push(`navigate:${path}`);
  });
  mock.controller.intent.mockImplementation(
    async (_target, _type, _payload, _revision, id) => {
      expect(
        setupSessions.read(
          setupSessions.scope(mock.handshake.instance_id, null),
        ).commandId,
      ).toBe(id);
      return newWorkspaceConversation(id);
    },
  );
  await savedWorkspaceView();
  expect(
    screen.getByText(/original conversation stays unchanged/),
  ).toBeVisible();
  expect(screen.getByRole('button', { name: 'Open resource' })).toBeEnabled();
  await act(async () => {
    fireEvent.click(newWorkspaceButton());
  });
  expect(mock.controller.intent).toHaveBeenCalledExactlyOnceWith(
    null,
    'resource.setup',
    {
      kind: 'workspace',
      intent: 'new_conversation',
      resource_id: 'workspace-saved',
      expected_resource_revision: 'workspace-revision',
    },
    '0',
    expect.any(String),
  );
  expect(mock.controller.workspaceFor).not.toHaveBeenCalled();
  expect(order).toEqual([
    'select:separate-history',
    'navigate:/conversations/separate-history',
  ]);
});

it.each(['add', 'deck', 'register'] as const)(
  'does not offer separate workspace history for %s',
  async (entry) => {
    if (entry === 'add') await savedWorkspaceView('conversation-a');
    else {
      if (entry === 'register')
        setupSessions.update(
          setupSessions.scope(mock.handshake.instance_id, null),
          { kind: 'workspace' },
        );
      await act(async () => {
        view(null);
      });
    }
    expect(
      screen.queryByRole('button', {
        name: 'New conversation with this workspace',
      }),
    ).not.toBeInTheDocument();
    expect(mock.controller.intent).not.toHaveBeenCalled();
  },
);

it('recovers a lost separate-history response on remount without creating another conversation', async () => {
  mock.controller.intent.mockRejectedValueOnce(new TypeError('Lost response'));
  const rendered = await savedWorkspaceView();
  await act(async () => {
    fireEvent.click(newWorkspaceButton());
  });
  const id = mock.controller.intent.mock.calls[0][4];
  expect(screen.getByRole('button', { name: 'Check setup' })).toBeVisible();
  rendered.unmount();
  mock.controller.receipt.mockResolvedValue(newWorkspaceConversation(id));
  await act(async () => {
    view(null);
  });
  expect(mock.controller.receipt).toHaveBeenCalledWith(
    id,
    expect.any(AbortSignal),
  );
  expect(
    screen.getByText(/^(Design ready|Code folder ready|Ready)$/),
  ).toBeVisible();
  expect(mock.controller.intent).toHaveBeenCalledTimes(1);
  expect(mock.navigate).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Open conversation' }));
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/separate-history');
});

it('continues a partial separate-history binding using its confirmed conversation and setup receipt', async () => {
  let partial!: CommandReceipt;
  mock.controller.intent.mockImplementation(
    async (_target, type, _payload, _revision, id) => {
      if (type === 'resource.setup') {
        partial = {
          ...newWorkspaceConversation(id),
          status: 'partial',
          binding_id: undefined,
          confirmed_stages: ['conversation'],
        };
        return partial;
      }
      return {
        ...newWorkspaceConversation(id),
        setup_command_id: partial.setup_command_id,
      };
    },
  );
  mock.controller.receipt.mockImplementation(async () => partial);
  mock.controller.workspaceFor.mockResolvedValue({
    conversation_id: 'separate-history',
    revision: 'separate-revision',
  });
  await savedWorkspaceView();
  await act(async () => {
    fireEvent.click(newWorkspaceButton());
  });
  expect(mock.navigate).not.toHaveBeenCalled();
  expect(screen.getByText('Setup partially completed')).toBeVisible();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Continue setup' }));
  });
  expect(mock.controller.intent.mock.calls[1]).toEqual([
    'separate-history',
    'resource.continue',
    {
      setup_command_id: partial.setup_command_id,
      expected_resource_revision: 'workspace-revision',
    },
    'separate-revision',
    expect.any(String),
  ]);
  expect(mock.controller.intent).toHaveBeenCalledTimes(2);
  expect(mock.navigate).toHaveBeenCalledWith('/conversations/separate-history');
});

it('keeps a late separate-history completion attributed to its receipt after A to B to C navigation', async () => {
  let finish!: (receipt: CommandReceipt) => void;
  mock.controller.intent.mockImplementation(
    () =>
      new Promise<CommandReceipt>((resolve) => {
        finish = resolve;
      }),
  );
  await savedWorkspaceView();
  fireEvent.click(newWorkspaceButton());
  const id = mock.controller.intent.mock.calls[0][4];
  mock.controller.getSnapshot.mockReturnValue({
    selectedConversationId: 'conversation-b',
  });
  mock.controller.getSnapshot.mockReturnValue({
    selectedConversationId: 'conversation-c',
  });
  await act(async () => {
    finish(newWorkspaceConversation(id));
  });
  expect(mock.navigate).not.toHaveBeenCalled();
  expect(mock.controller.selectConversation).not.toHaveBeenCalled();
  expect(
    setupSessions.read(setupSessions.scope(mock.handshake.instance_id, null))
      .receipt?.conversation_id,
  ).toBe('separate-history');
  expect(mock.overlay.notify).toHaveBeenCalledWith(
    'Resource setup completed. Open its conversation when ready.',
  );
});

it('fails closed when separate-history recovery identity cannot be persisted', async () => {
  await savedWorkspaceView();
  vi.spyOn(Storage.prototype, 'setItem').mockImplementationOnce(() => {
    throw new Error('Storage unavailable');
  });
  await act(async () => {
    fireEvent.click(newWorkspaceButton());
  });
  expect(mock.controller.intent).not.toHaveBeenCalled();
  expect(mock.navigate).not.toHaveBeenCalled();
  expect(screen.getByRole('alert')).toBeVisible();
});

async function pagedWorkspacePicker() {
  setupSessions.update(setupSessions.scope(mock.handshake.instance_id, null), {
    kind: 'workspace',
    mode: 'existing',
    selected: null,
  });
  mock.controller.library.mockResolvedValue({
    items: [savedWorkspace],
    next_cursor: 'page-two',
  });
  let rendered!: ReturnType<typeof view>;
  await act(async () => {
    rendered = view(null);
  });
  return rendered;
}
function holdResourcePage() {
  let resolve!: (page: ResourceChoicePage) => void;
  let reject!: (error: unknown) => void;
  let signal!: AbortSignal;
  mock.controller.library.mockImplementationOnce(
    (_kind, _cursor, currentSignal) => {
      signal = currentSignal;
      return new Promise<ResourceChoicePage>((done, fail) => {
        resolve = done;
        reject = fail;
      });
    },
  );
  fireEvent.click(screen.getByRole('button', { name: 'More saved resources' }));
  return { resolve, reject, signal };
}
const freshChoice: ResourceChoice = {
  ...savedWorkspace,
  name: 'Fresh query choice',
  resource_id: 'workspace-fresh',
};
const obsoletePage: ResourceChoicePage = {
  items: [
    {
      ...savedWorkspace,
      name: 'Obsolete page choice',
      resource_id: 'workspace-obsolete',
    },
  ],
  next_cursor: null,
};

it.each(['success', 'failure'] as const)(
  'ignores an old continuation %s after returning to the same picker query',
  async (outcome) => {
    await pagedWorkspacePicker();
    const held = holdResourcePage();
    expect(held.signal.aborted).toBe(false);
    await act(async () => {
      fireEvent.click(screen.getByRole('radio', { name: 'Create new' }));
    });
    expect(held.signal.aborted).toBe(true);
    mock.controller.library.mockResolvedValue({
      items: [freshChoice],
      next_cursor: null,
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('radio', { name: 'Open saved' }));
    });
    fireEvent.click(
      screen.getByRole('button', {
        name: 'Fresh query choice Resource ID: workspace-fresh',
      }),
    );
    await act(async () => {
      if (outcome === 'success') held.resolve(obsoletePage);
      else held.reject({ status: 503 });
    });
    expect(
      screen.getByRole('button', {
        name: 'Fresh query choice Resource ID: workspace-fresh',
      }),
    ).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByText('Obsolete page choice')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(mock.controller.intent).not.toHaveBeenCalled();
  },
);

it.each(['success', 'failure'] as const)(
  'aborts an unmounted picker continuation and contains its ignored-abort %s',
  async (outcome) => {
    const rendered = await pagedWorkspacePicker();
    const held = holdResourcePage();
    rendered.unmount();
    expect(held.signal.aborted).toBe(true);
    mock.controller.library.mockResolvedValue({
      items: [freshChoice],
      next_cursor: null,
    });
    await act(async () => {
      view(null);
    });
    await act(async () => {
      if (outcome === 'success') held.resolve(obsoletePage);
      else held.reject({ status: 503 });
    });
    expect(
      screen.getByRole('button', {
        name: 'Fresh query choice Resource ID: workspace-fresh',
      }),
    ).toBeVisible();
    expect(screen.queryByText('Obsolete page choice')).not.toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  },
);

it('keeps the latest continuation when an earlier request completes out of order', async () => {
  await pagedWorkspacePicker();
  const earlier = holdResourcePage();
  const latest = holdResourcePage();
  expect(earlier.signal.aborted).toBe(true);
  expect(latest.signal.aborted).toBe(false);
  await act(async () => {
    latest.resolve({ items: [freshChoice], next_cursor: null });
  });
  await act(async () => {
    earlier.resolve(obsoletePage);
  });
  expect(
    screen.getByRole('button', {
      name: 'Fresh query choice Resource ID: workspace-fresh',
    }),
  ).toBeVisible();
  expect(screen.queryByText('Obsolete page choice')).not.toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: 'More saved resources' }),
  ).not.toBeInTheDocument();
});

const removeSaved = () =>
  screen.getByRole('button', {
    name: 'Remove Saved workspace from this list',
  });

it('removes a saved code folder from the list and puts it back with Undo', async () => {
  await savedWorkspaceView();
  expect(screen.getByRole('button', { name: 'Open resource' })).toBeEnabled();
  mock.controller.intent.mockImplementation(
    async (_target, _kind, _payload, _revision, id) => ({
      command_id: id,
      status: 'completed',
      resource_id: savedWorkspace.resource_id,
      resource_kind: 'workspace',
      resource_revision: 'revision-after-remove',
    }),
  );
  mock.controller.library.mockResolvedValue({ items: [], next_cursor: null });
  await act(async () => fireEvent.click(removeSaved()));
  expect(mock.controller.intent).toHaveBeenCalledWith(
    null,
    'resource.forget',
    {
      kind: 'workspace',
      resource_id: 'workspace-saved',
      expected_resource_revision: 'workspace-revision',
    },
    '0',
    expect.any(String),
  );
  expect(screen.getByRole('status')).toHaveTextContent(
    'Removed Saved workspace from the list',
  );
  expect(
    screen.queryByRole('button', {
      name: 'Saved workspace Resource ID: workspace-saved',
    }),
  ).not.toBeInTheDocument();
  // The removed choice is no longer selected.
  expect(screen.getByRole('button', { name: 'Open resource' })).toBeDisabled();

  mock.controller.library.mockResolvedValue({
    items: [savedWorkspace],
    next_cursor: null,
  });
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'Undo' })),
  );
  expect(mock.controller.intent).toHaveBeenLastCalledWith(
    null,
    'resource.forget',
    {
      kind: 'workspace',
      resource_id: 'workspace-saved',
      expected_resource_revision: 'revision-after-remove',
      restore: true,
    },
    '0',
    expect.any(String),
  );
  expect(
    screen.queryByText('Removed Saved workspace from the list'),
  ).not.toBeInTheDocument();
  expect(
    screen.getByRole('button', {
      name: 'Saved workspace Resource ID: workspace-saved',
    }),
  ).toBeVisible();
});

it('says why a saved code folder could not be removed', async () => {
  await savedWorkspaceView();
  mock.controller.intent.mockRejectedValue({
    code: 'resource_revision_conflict',
  });
  await act(async () => fireEvent.click(removeSaved()));
  expect(screen.getByRole('alert')).toBeVisible();
  expect(screen.queryByText(/from the list/)).not.toBeInTheDocument();
  expect(
    screen.getByRole('button', {
      name: 'Saved workspace Resource ID: workspace-saved',
    }),
  ).toBeVisible();
});

it('offers removal only for saved code folders', async () => {
  setupSessions.update(setupSessions.scope(mock.handshake.instance_id, null), {
    kind: 'artifact',
    mode: 'existing',
  });
  mock.controller.library.mockResolvedValue({
    items: [
      {
        resource_id: 'saved-deck',
        kind: 'artifact',
        name: 'Saved Deck',
        revision: 'deck-revision',
        origin_status: 'available',
        available: true,
      },
    ],
    next_cursor: null,
  });
  await act(async () => view(null));
  expect(
    screen.getByRole('button', { name: 'Saved Deck Resource ID: saved-deck' }),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: /^Remove / }),
  ).not.toBeInTheDocument();
});

it('offers a document beside designs and code folders, in a chat only (H3)', async () => {
  await act(async () => {
    view();
  });
  fireEvent.click(screen.getByRole('radio', { name: 'Document' }));
  expect(await screen.findByLabelText('Find a document')).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Create Deck' }),
  ).not.toBeInTheDocument();
  // Back to a design: its own setup, as it was.
  fireEvent.click(screen.getByRole('radio', { name: 'Design' }));
  expect(screen.getByRole('button', { name: 'Create Deck' })).toBeVisible();
  expect(mock.controller.intent).not.toHaveBeenCalled();
  cleanup();
  await act(async () => {
    view(null);
  });
  expect(
    screen.queryByRole('radio', { name: 'Document' }),
  ).not.toBeInTheDocument();
});

it('puts its action in the dialog’s footer, off the fields, for every kind (U123)', async () => {
  const host = document.body.appendChild(document.createElement('footer'));
  onTestFinished(() => host.remove());
  let claims = 0;
  const slot = {
    host,
    claim: () => {
      claims += 1;
      return () => {
        claims -= 1;
      };
    },
  };
  const { container } = render(
    <MemoryRouter>
      <DialogFooterContext.Provider value={slot}>
        <ResourceSetup conversationId="conversation-a" onPanel={vi.fn()} />
      </DialogFooterContext.Provider>
    </MemoryRouter>,
  );
  await act(async () => {});
  const footerButtons = () =>
    [...host.querySelectorAll('button')].map((button) => button.textContent);
  expect(footerButtons()).toEqual(['Create Deck']);
  expect(container).not.toHaveTextContent('Create Deck');
  expect(claims).toBe(1);

  fireEvent.click(screen.getByRole('radio', { name: 'Code folder' }));
  expect(footerButtons()).toEqual(['Create draft code folder']);
  expect(claims).toBe(1);

  // A document's picker brings its own two.
  await act(async () =>
    fireEvent.click(screen.getByRole('radio', { name: 'Document' })),
  );
  expect(footerButtons()).toEqual(['Cancel', 'Add']);
  expect(claims).toBe(1);
});
