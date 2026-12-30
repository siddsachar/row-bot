import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import userEvent from '@testing-library/user-event';
import type { OutputView, ResourceView } from '../../api/types';
import { OverlayProvider } from '../../ui/overlays';
import ConversationContextRail from './ConversationContextRail';

const runtime = vi.hoisted(() => ({
  inspector: vi.fn(),
  artifactEditing: vi.fn(),
  download: vi.fn(),
  intent: vi.fn(),
  workspaceFor: vi.fn(async () => ({ writer_status: '' })),
  designSession: { upload: vi.fn() },
  goals: vi.fn(async (conversation: string) => ({
    schema_version: 1,
    scope: 'conversation',
    conversation_id: conversation,
    revision: 'goals-1',
    current_goal_id: null,
    current_revision: 'none',
    items: [],
    total: 0,
    next_cursor: null,
  })),
  reviewGoal: vi.fn(),
  executeGoal: vi.fn(),
  attachmentThumbnail: vi.fn(async () => null),
  outputs: vi.fn(async () => ({
    items: [] as OutputView[],
    counts: { made: 0, uploads: 0, working: 0 },
  })),
}));
vi.mock('../../shell-settled', () => ({ useShellSettled: () => true }));

vi.mock('../../runtime', () => ({
  useRuntime: () => ({
    controller: runtime,
    artifactDesignSessions: { get: () => runtime.designSession },
  }),
}));
// Waiting, Running, Workflow and Chats have their own tests (ContextLive.test.tsx).
vi.mock('./ContextLive', () => ({ ContextLive: () => null }));
vi.mock('./MediaPreview', () => ({
  MediaPreview: () => <span>Media preview</span>,
}));

function resource(kind: 'workspace' | 'artifact', id: string): ResourceView {
  return {
    resource_ref: `conversation-a:${id}`,
    conversation_revision: '1',
    resource_revision: 'resource-revision',
    title: kind === 'workspace' ? 'Synthetic workspace' : 'Synthetic design',
    available: true,
    binding: {
      binding_id: id,
      resource_id: `resource-${id}`,
      kind,
      role: 'primary',
      revision: '1',
    },
  };
}

it('projects bounded Developer and Designer summaries from canonical owners', async () => {
  runtime.inspector.mockResolvedValue({
    status: 'ready',
    is_git: true,
    branch: 'synthetic-branch',
    changed_total: 3,
    processes: [{ pid: 1, status: 'running' }],
    todos: [{ id: 'todo', label: 'Review', status: 'open' }],
  });
  runtime.artifactEditing.mockResolvedValue({
    mode: 'app_mockup',
    page_count: 4,
    page_title: 'Dashboard',
    history_count: 2,
  });
  const onOpenResource = vi.fn();
  render(
    <ConversationContextRail
      conversationId="conversation-a"
      conversationRevision="1"
      resources={[
        resource('workspace', 'workspace-a'),
        resource('artifact', 'artifact-a'),
      ]}
      suggestions={[]}
      ready
      connectionStatus="ready"
      agents={<p>No delegated agents in this conversation.</p>}
      onAddResource={vi.fn()}
      onOpenResource={onOpenResource}
      onUnbindResource={vi.fn()}
      onManageConversation={vi.fn()}
      onManageBrowser={vi.fn()}
      onDeleteConversation={vi.fn()}
      onOpenSuggestion={vi.fn()}
      onDismissSuggestion={vi.fn()}
    />,
  );

  expect(await screen.findByText('synthetic-branch · 3 changed')).toBeVisible();
  expect(screen.getByText('1 running · 1 todo')).toBeVisible();
  expect(screen.getByText('app mockup · 4 pages')).toBeVisible();
  expect(screen.getByText('Dashboard · 2 history entries')).toBeVisible();
  expect(runtime.inspector).toHaveBeenCalledWith(
    'conversation-a',
    'workspace-a',
    false,
    expect.any(AbortSignal),
  );
  expect(runtime.artifactEditing).toHaveBeenCalledWith(
    'conversation-a',
    'artifact-a',
    undefined,
    undefined,
    undefined,
    undefined,
    undefined,
    10,
    expect.any(AbortSignal),
  );
  const rail = screen.getByRole('complementary', {
    name: 'Conversation details',
  });
  expect(rail.querySelector('.context-rail-body')).toContainElement(
    screen.getByRole('heading', { name: 'Working on' }),
  );
  expect(rail.querySelector('.context-rail-heading')).not.toBe(
    rail.querySelector('.context-rail-body'),
  );
  await userEvent
    .setup()
    .click(within(rail).getByRole('button', { name: 'Conversation actions' }));
  expect(
    await screen.findByRole('menuitem', { name: 'Open browser' }),
  ).toBeVisible();
});

it('offers Learning’s switch for the chat in its own menu too (FL11)', async () => {
  const select = vi.fn();
  render(
    <ConversationContextRail
      conversationId="conversation-a"
      conversationRevision="1"
      resources={[]}
      suggestions={[]}
      ready
      connectionStatus="ready"
      agents={<p>No delegated agents in this conversation.</p>}
      onAddResource={vi.fn()}
      onOpenResource={vi.fn()}
      onUnbindResource={vi.fn()}
      onManageConversation={vi.fn()}
      onManageBrowser={vi.fn()}
      onDeleteConversation={vi.fn()}
      onOpenSuggestion={vi.fn()}
      onDismissSuggestion={vi.fn()}
      learningMenu={{
        label: 'Don’t learn from this chat',
        checked: false,
        onSelect: select,
      }}
    />,
  );
  const rail = screen.getByRole('complementary', {
    name: 'Conversation details',
  });
  await userEvent
    .setup()
    .click(within(rail).getByRole('button', { name: 'Conversation actions' }));
  await userEvent.setup().click(
    await screen.findByRole('menuitemcheckbox', {
      name: 'Don’t learn from this chat',
    }),
  );
  expect(select).toHaveBeenCalled();
});

it('keeps unavailable resources visible without querying their owners', async () => {
  runtime.inspector.mockClear();
  runtime.artifactEditing.mockClear();
  render(
    <ConversationContextRail
      conversationId="conversation-a"
      conversationRevision="1"
      resources={[{ ...resource('workspace', 'missing'), available: false }]}
      suggestions={[]}
      ready
      connectionStatus="ready"
      agents={<p>No delegated agents in this conversation.</p>}
      onAddResource={vi.fn()}
      onOpenResource={vi.fn()}
      onUnbindResource={vi.fn()}
      onManageConversation={vi.fn()}
      onManageBrowser={vi.fn()}
      onDeleteConversation={vi.fn()}
      onOpenSuggestion={vi.fn()}
      onDismissSuggestion={vi.fn()}
    />,
  );

  expect(await screen.findByText('Resource unavailable')).toBeVisible();
  expect(runtime.inspector).not.toHaveBeenCalled();
});

it('keeps setup quiet, and says it waits for the code folder, with Stop', () => {
  const onAddResource = vi.fn();
  const onCancelWait = vi.fn();
  render(
    <ConversationContextRail
      conversationId="conversation-a"
      conversationRevision="1"
      resources={[]}
      suggestions={[]}
      ready
      connectionStatus="ready"
      agents={<p>No agents</p>}
      writerQueued
      onCancelWait={onCancelWait}
      onAddResource={onAddResource}
      onOpenResource={vi.fn()}
      onUnbindResource={vi.fn()}
      onManageConversation={vi.fn()}
      onManageBrowser={vi.fn()}
      onDeleteConversation={vi.fn()}
      onOpenSuggestion={vi.fn()}
      onDismissSuggestion={vi.fn()}
    />,
  );
  // Nothing is bound yet: the section stays out of the way entirely (B7).
  expect(
    screen.queryByRole('heading', { name: 'Working on' }),
  ).not.toBeInTheDocument();
  expect(
    screen.queryByText('No coding workspace or design is bound yet.'),
  ).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Add resource' }));
  expect(screen.getByText(/^Waiting for the code folder/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  expect(onAddResource).toHaveBeenCalledOnce();
  expect(onCancelWait).toHaveBeenCalledOnce();
});

it('names itself Conversation details and keeps no utilities the header already has (B221, B223)', async () => {
  render(
    <ConversationContextRail
      conversationId="conversation-a"
      conversationRevision="1"
      resources={[]}
      suggestions={[]}
      ready
      connectionStatus="ready"
      agents={null}
      onAddResource={vi.fn()}
      onOpenResource={vi.fn()}
      onUnbindResource={vi.fn()}
      onManageConversation={vi.fn()}
      onManageBrowser={vi.fn()}
      onDeleteConversation={vi.fn()}
      onOpenSuggestion={vi.fn()}
      onDismissSuggestion={vi.fn()}
    />,
  );
  const rail = screen.getByRole('complementary', {
    name: 'Conversation details',
  });
  // No visible title: the name is for assistive tech only.
  expect(
    within(rail).getByRole('heading', { name: 'Conversation details' }),
  ).toHaveClass('visually-hidden');
  expect(within(rail).queryByText('Utilities')).toBeNull();
  expect(
    within(rail).queryByRole('button', { name: /find in conversation/i }),
  ).toBeNull();
  expect(within(rail).queryByRole('button', { name: /terminal/i })).toBeNull();
});

it('hides the Agents section while delegated work is empty and draws disclosure affordances', () => {
  const props = {
    conversationId: 'conversation-a',
    conversationRevision: '1',
    resources: [],
    suggestions: [],
    ready: true,
    connectionStatus: 'ready' as const,
    agents: <p>Delegated run list</p>,
    onAddResource: vi.fn(),
    onOpenResource: vi.fn(),
    onUnbindResource: vi.fn(),
    onManageConversation: vi.fn(),
    onManageBrowser: vi.fn(),
    onDeleteConversation: vi.fn(),
    onOpenSuggestion: vi.fn(),
    onDismissSuggestion: vi.fn(),
  };
  const view = render(<ConversationContextRail {...props} agentsEmpty />);
  const agents = screen.getByText('Agents', { selector: 'summary' });
  expect(agents).not.toBeVisible();
  view.rerender(<ConversationContextRail {...props} agentsEmpty={false} />);
  expect(screen.getByText('Agents', { selector: 'summary' })).toBeVisible();
  expect(agents.querySelector('.disclosure-chevron')).not.toBeNull();
});

it('opens and promotes the Agents section while delegated agents are live (B30)', () => {
  const props = {
    conversationId: 'conversation-a',
    conversationRevision: '1',
    resources: [],
    suggestions: [],
    ready: true,
    connectionStatus: 'ready' as const,
    agents: <p>Delegated run list</p>,
    agentsEmpty: false,
    onAddResource: vi.fn(),
    onOpenResource: vi.fn(),
    onUnbindResource: vi.fn(),
    onManageConversation: vi.fn(),
    onManageBrowser: vi.fn(),
    onDeleteConversation: vi.fn(),
    onOpenSuggestion: vi.fn(),
    onDismissSuggestion: vi.fn(),
  };
  const view = render(<ConversationContextRail {...props} agentsLive={0} />);
  const details = () =>
    screen.getByText('Delegated run list').closest('details')!;
  const slot = () => details().closest('.context-agents-slot')!;
  expect(details().open).toBe(false);
  expect(slot()).not.toHaveAttribute('data-first');

  // Child agents start: the section opens, shows who works and moves up.
  view.rerender(
    <ConversationContextRail {...props} agentsLive={2} agentsWorking={2} />,
  );
  expect(details().open).toBe(true);
  expect(slot()).toHaveAttribute('data-first', 'true');
  expect(within(details()).getByText('2 working')).toBeVisible();

  // The reader may collapse it; a count change while live does not reopen.
  fireEvent.click(details().querySelector('summary')!);
  // jsdom queues the toggle event; deliver it before the next update.
  fireEvent(details(), new Event('toggle'));
  expect(details().open).toBe(false);
  view.rerender(
    <ConversationContextRail {...props} agentsLive={1} agentsWorking={0} />,
  );
  expect(details().open).toBe(false);
  // Nobody works: the one left waits for the person.
  expect(within(details()).getByText('1 waiting')).toBeInTheDocument();

  // Work settles, then new work starts: it opens again.
  view.rerender(<ConversationContextRail {...props} agentsLive={0} />);
  expect(slot()).not.toHaveAttribute('data-first');
  view.rerender(<ConversationContextRail {...props} agentsLive={1} />);
  expect(details().open).toBe(true);

  // Another conversation with live work starts open as well.
  view.rerender(
    <ConversationContextRail
      {...props}
      conversationId="conversation-b"
      agentsLive={1}
    />,
  );
  expect(details().open).toBe(true);

  // The reader's choice carries across conversations, but a child
  // conversation opens it on its own agent, first, as "This agent" (B242).
  fireEvent.click(details().querySelector('summary')!);
  fireEvent(details(), new Event('toggle'));
  view.rerender(
    <ConversationContextRail
      {...props}
      conversationId="conversation-c"
      agentsLive={0}
    />,
  );
  expect(details().open).toBe(false);
  view.rerender(
    <ConversationContextRail
      {...props}
      conversationId="child-d"
      agentsLive={0}
      childConversation
    />,
  );
  expect(details().open).toBe(true);
  expect(slot()).toHaveAttribute('data-first', 'true');
  expect(within(details()).getByText('This agent')).toBeVisible();
});

it('names each suggested panel action after its panel', () => {
  const suggestion = {
    type: 'panel.suggested' as const,
    conversation_id: 'conversation-a',
    conversation_revision: '1',
    descriptor: { panel_kind: 'fake.info', title: 'Synthetic notes' },
  };
  const onOpenSuggestion = vi.fn();
  const onDismissSuggestion = vi.fn();
  render(
    <ConversationContextRail
      conversationId="conversation-a"
      conversationRevision="1"
      resources={[]}
      suggestions={[suggestion]}
      ready
      connectionStatus="ready"
      agents={null}
      onAddResource={vi.fn()}
      onOpenResource={vi.fn()}
      onUnbindResource={vi.fn()}
      onManageConversation={vi.fn()}
      onManageBrowser={vi.fn()}
      onDeleteConversation={vi.fn()}
      onOpenSuggestion={onOpenSuggestion}
      onDismissSuggestion={onDismissSuggestion}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Open Synthetic notes' }));
  expect(onOpenSuggestion).toHaveBeenCalledWith(suggestion);
  fireEvent.click(
    screen.getByRole('button', { name: 'Dismiss Synthetic notes' }),
  );
  expect(onDismissSuggestion).toHaveBeenCalledWith(suggestion);
});

it('shows the chat’s outputs as its Outputs section, with working files behind a toggle (W3)', async () => {
  const film = {
    ref: 'conversation-a:film-1',
    version: 1,
    role: 'final' as const,
    file_name: 'Birthday montage.mp4',
    mime_type: 'video/mp4',
    size: 4096,
    created_at: '2026-11-22T10:00:00Z',
  };
  const output: OutputView = {
    ...film,
    id: '0'.repeat(24),
    conversation_id: 'conversation-a',
    name: 'Birthday montage',
    kind: 'video',
    versions: [film],
    version_count: 1,
    working_count: 2,
    updated_at: '2026-11-22T10:00:00Z',
  };
  render(
    <ConversationContextRail
      conversationId="conversation-a"
      conversationRevision="1"
      resources={[]}
      suggestions={[]}
      ready
      connectionStatus="ready"
      agents={null}
      outputs={[output]}
      workingCount={2}
      onAddResource={vi.fn()}
      onOpenResource={vi.fn()}
      onUnbindResource={vi.fn()}
      onManageConversation={vi.fn()}
      onManageBrowser={vi.fn()}
      onDeleteConversation={vi.fn()}
      onOpenSuggestion={vi.fn()}
      onDismissSuggestion={vi.fn()}
    />,
    { wrapper: OverlayProvider },
  );
  const outputs = screen.getByRole('region', { name: 'Outputs' });
  expect(
    within(outputs).getByRole('button', { name: 'Open Birthday montage' }),
  ).toBeVisible();
  expect(
    within(outputs).getByRole('switch', { name: 'Show working files' }),
  ).not.toBeChecked();
  // The list itself is read by the conversation: the rail reads none.
  expect(runtime.outputs).not.toHaveBeenCalled();
});

it('lists the files the person added, each with its menu, and says when there is nothing (U20)', async () => {
  const onEmptyChange = vi.fn();
  const props = {
    conversationId: 'conversation-a',
    conversationRevision: '1',
    resources: [],
    suggestions: [],
    ready: true,
    connectionStatus: 'ready' as const,
    agents: <p>Delegated run list</p>,
    agentsEmpty: true,
    onAddResource: vi.fn(),
    onOpenResource: vi.fn(),
    onUnbindResource: vi.fn(),
    onManageConversation: vi.fn(),
    onManageBrowser: vi.fn(),
    onDeleteConversation: vi.fn(),
    onOpenSuggestion: vi.fn(),
    onDismissSuggestion: vi.fn(),
    onEmptyChange,
  };
  const file = {
    id: 'a'.repeat(24),
    ref: 'conversation-a:0b0e7d5e-0000-4000-8000-000000000001',
    conversation_id: 'conversation-a',
    conversation_title: 'Notes',
    name: 'notes',
    file_name: 'notes.txt',
    kind: 'document' as const,
    role: 'upload' as const,
    mime_type: 'text/plain',
    size: 12,
    version: 1,
    version_count: 1,
    versions: [],
    working_count: 0,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
  };
  const view = render(<ConversationContextRail {...props} />, {
    wrapper: OverlayProvider,
  });
  expect(screen.getByText(/^Nothing here yet\./)).toBeVisible();

  view.rerender(<ConversationContextRail {...props} attachedFiles={[file]} />);
  expect(screen.queryByText(/^Nothing here yet\./)).toBeNull();
  const files = screen.getByRole('list', { name: 'Files you added' });
  await userEvent.click(
    within(files).getByRole('button', { name: 'Actions for notes.txt' }),
  );
  expect(
    await screen.findByRole('menuitem', { name: 'Delete…' }),
  ).toBeVisible();
  // They are in the messages already: they don't open the details by themselves.
  expect(onEmptyChange).toHaveBeenLastCalledWith(true);
});
