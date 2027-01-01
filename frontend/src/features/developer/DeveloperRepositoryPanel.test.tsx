import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import DeveloperRepositoryPanel, {
  createDeveloperRepositorySession,
  type DeveloperRepositoryReceipt,
  type DeveloperRepositorySnapshot,
} from './DeveloperRepositoryPanel';

// Container mode's readiness card has its own tests; here it only marks where it goes.
vi.mock('../shell/SandboxPrepare', () => ({
  SandboxReadiness: () => <p>Container readiness</p>,
}));

const scope = 'conversation-1:workspace-1:binding-1:1';
const availability = Object.fromEntries(
  [
    'developer.repository.branch.create',
    'developer.repository.branch.switch',
    'developer.repository.commit',
    'developer.repository.push',
    'developer.repository.pull_request',
    'developer.repository.worktree.create',
    'developer.repository.worktree.preserve',
    'developer.repository.sandbox.configure',
    'developer.repository.sandbox.rebuild',
    'developer.repository.sandbox.cleanup',
  ].map((action) => [action, { available: true, code: null }]),
);
const page: DeveloperRepositorySnapshot = {
  schema_version: 1,
  resource_id: 'workspace-1',
  conversation_id: 'conversation-1',
  binding_id: 'binding-1',
  binding_revision: '1',
  resource_revision: 'resource-1',
  revision: 'a'.repeat(64),
  workspace_name: 'Disposable repository',
  trusted: true,
  repository: {
    state: 'ready',
    is_git: true,
    is_root: true,
    branch: 'main',
    detached: false,
    dirty: true,
    remote_configured: true,
    tracking_summary: '## main',
    branches: ['main', 'feature/x'],
  },
  worktrees: [],
  sandbox: {
    execution_mode: 'local',
    network: 'off',
    image: 'row-bot-sandbox:latest',
    pending_imports: 0,
    owned_processes: 0,
    runtime_status: 'not_probed',
  },
  availability: {
    ...availability,
    'developer.repository.clone': {
      available: false,
      code: 'use_workspace_setup',
    },
    'developer.repository.install': {
      available: false,
      code: 'use_workspace_process_review',
    },
    'developer.repository.network': {
      available: false,
      code: 'use_workspace_process_review',
    },
    'developer.repository.delete': {
      available: false,
      code: 'no_recoverable_repository_delete_owner',
    },
  },
};

function options() {
  const session = createDeveloperRepositorySession(scope);
  const load = vi.fn().mockResolvedValue(page);
  const review = vi.fn().mockImplementation(async (action, payload) => ({
    schema_version: 1,
    action,
    resource_id: page.resource_id,
    conversation_id: page.conversation_id,
    binding_id: page.binding_id,
    binding_revision: page.binding_revision,
    resource_revision: page.resource_revision,
    revision: payload.revision,
    policy_action: 'git_commit',
    policy_decision: 'ask',
    approval_required: true,
    disclosures: ['Synthetic reviewed repository effect.'],
    action_digest: 'b'.repeat(64),
    review_id: 'review-1',
  }));
  const execute = vi.fn().mockImplementation(async (command) => ({
    schema_version: 1,
    command_id: command.command_id,
    action: command.type,
    resource_id: page.resource_id,
    conversation_id: page.conversation_id,
    status: 'completed',
    code: null,
    revision: 'c'.repeat(64),
    worktree_id: null,
    external_url: null,
  }));
  return {
    scope,
    visible: true,
    session,
    load,
    review,
    execute,
    onChanged: vi.fn(),
  };
}
const ready = () => screen.findByRole('button', { name: 'Push branch' });

it('says why the container settings are greyed out', async () => {
  const props = options();
  const waiting = { available: false, code: 'sandbox_busy_or_pending_import' };
  props.load.mockResolvedValue({
    ...page,
    sandbox: { ...page.sandbox, execution_mode: 'docker', pending_imports: 2 },
    availability: {
      ...page.availability,
      'developer.repository.sandbox.configure': waiting,
      'developer.repository.sandbox.rebuild': waiting,
      'developer.repository.sandbox.cleanup': waiting,
    },
  });
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  fireEvent.click(screen.getByText('Advanced'));
  const place = screen.getByRole('region', { name: 'Where commands run' });
  expect(within(place).getByRole('button', { name: 'Save' })).toBeDisabled();
  expect(place).toHaveTextContent(
    'Finish running commands and container imports first.',
  );
});

it('reads repository state without starting a Git, sandbox, or network action', async () => {
  const props = options();
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  const branch = screen.getByRole('region', { name: 'Branch' });
  expect(
    within(branch).getByRole('button', { name: 'Switch branch' }),
  ).toHaveTextContent('main');
  expect(within(branch).getByText(/Local changes/)).toBeVisible();
  // Clone, install, network and delete stay outside this panel's authority.
  for (const name of [/clone/i, /install/i, /^delete/i, /network/i])
    expect(screen.queryByRole('button', { name })).not.toBeInTheDocument();
  expect(props.load).toHaveBeenCalledOnce();
  expect(props.review).not.toHaveBeenCalled();
  expect(props.execute).not.toHaveBeenCalled();
});

it('commits exactly the checked changed files from one click', async () => {
  const props = options();
  render(
    <DeveloperRepositoryPanel
      {...props}
      changedFiles={[
        { path: 'src/one.py', status: 'modified' },
        { path: 'src/two.py', status: 'added' },
        { path: 'src/three.py', status: 'modified' },
      ]}
    />,
  );
  await ready();
  fireEvent.change(screen.getByLabelText('Commit message'), {
    target: { value: 'Save focused changes' },
  });
  expect(screen.getByRole('button', { name: 'Commit changes' })).toBeEnabled();
  fireEvent.click(screen.getByRole('checkbox', { name: 'src/three.py' }));
  fireEvent.click(screen.getByRole('button', { name: 'Commit 2 files' }));
  expect(props.review).toHaveBeenCalledWith(
    'developer.repository.commit',
    {
      revision: page.revision,
      message: 'Save focused changes',
      paths: ['src/one.py', 'src/two.py'],
    },
    expect.any(AbortSignal),
  );
  await screen.findByText('Committed.');
  expect(props.execute).toHaveBeenCalledOnce();
  expect(props.load).toHaveBeenCalledTimes(2);
  expect(props.onChanged).toHaveBeenCalledOnce();
});

it('fills a suggested commit message that stays editable before committing', async () => {
  const props = options();
  render(
    <DeveloperRepositoryPanel
      {...props}
      changedFiles={[{ path: 'src/one.py', status: 'modified' }]}
      commitSuggestion={{ subject: 'Update one.py', body: '- src/one.py' }}
    />,
  );
  await ready();
  const commit = screen.getByRole('button', { name: 'Commit changes' });
  expect(commit).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Suggest message' }));
  expect(screen.getByLabelText('Commit message')).toHaveValue(
    'Update one.py\n\n- src/one.py',
  );
  expect(props.review).not.toHaveBeenCalled();
  fireEvent.click(commit);
  await screen.findByText('Committed.');
  expect(props.review.mock.calls[0][1]).toEqual({
    revision: page.revision,
    message: 'Update one.py\n\n- src/one.py',
    paths: [],
  });
});

it('switches to a local branch from the branch menu in one reviewed step', async () => {
  const user = userEvent.setup();
  const props = options();
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  await user.click(screen.getByRole('button', { name: 'Switch branch' }));
  expect(screen.getByRole('menuitem', { name: /main/ })).toHaveAttribute(
    'aria-disabled',
    'true',
  );
  await user.click(screen.getByRole('menuitem', { name: 'feature/x' }));
  await screen.findByText('Switched branch.');
  expect(props.review).toHaveBeenCalledWith(
    'developer.repository.branch.switch',
    { revision: page.revision, branch: 'feature/x' },
    expect.any(AbortSignal),
  );
  expect(props.execute).toHaveBeenCalledOnce();
});

it('asks before pushing and keeps the current state when cancelled', async () => {
  const props = options();
  render(<DeveloperRepositoryPanel {...props} />);
  fireEvent.click(await ready());
  const confirm = await screen.findByRole('group', {
    name: 'Confirm repository change',
  });
  expect(
    within(confirm).getByText('Synthetic reviewed repository effect.'),
  ).toBeVisible();
  expect(props.execute).not.toHaveBeenCalled();
  fireEvent.click(
    within(confirm).getByRole('button', { name: 'Keep current state' }),
  );
  await screen.findByText('Cancelled. No repository change was made.');
  expect(props.execute).not.toHaveBeenCalled();
});

it('saves exact sandbox policy fields in one click without rebuilding', async () => {
  const props = options();
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  fireEvent.change(screen.getByLabelText('Execution mode'), {
    target: { value: 'docker' },
  });
  fireEvent.change(screen.getByLabelText('Container network'), {
    target: { value: 'ask' },
  });
  fireEvent.change(screen.getByLabelText('Container image'), {
    target: { value: 'local/synthetic:1' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await screen.findByText('Saved.');
  expect(props.review).toHaveBeenCalledWith(
    'developer.repository.sandbox.configure',
    {
      revision: page.revision,
      execution_mode: 'docker',
      sandbox_network: 'ask',
      sandbox_image: 'local/synthetic:1',
    },
    expect.any(AbortSignal),
  );
  expect(props.execute).toHaveBeenCalledOnce();
});

it('keeps the container settings behind the choice while commands run on this computer (X9)', async () => {
  const props = options();
  const unavailable = { available: false, code: 'docker_sandbox_required' };
  props.load.mockResolvedValue({
    ...page,
    availability: {
      ...page.availability,
      'developer.repository.sandbox.rebuild': unavailable,
      'developer.repository.sandbox.cleanup': unavailable,
    },
  });
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  const where = screen.getByRole('region', { name: 'Where commands run' });
  expect(within(where).queryByLabelText('Container network')).toBeNull();
  expect(within(where).queryByLabelText('Container image')).toBeNull();
  expect(
    within(where).queryByRole('group', { name: 'Container danger zone' }),
  ).toBeNull();
  expect(where).not.toHaveTextContent('pending import');
  expect(where).toHaveTextContent('0 running processes');
  expect(where).toHaveTextContent('write straight to the folder');
  // Choosing a container brings its settings, before anything is saved.
  fireEvent.change(within(where).getByLabelText('Execution mode'), {
    target: { value: 'docker' },
  });
  expect(within(where).getByLabelText('Container network')).toBeInTheDocument();
  expect(within(where).getByLabelText('Container image')).toBeInTheDocument();
});

it('shows the container settings in container mode, and the clean-up an old container needs (X9)', async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    sandbox: { ...page.sandbox, execution_mode: 'docker' },
  });
  const { unmount } = render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  let where = screen.getByRole('region', { name: 'Where commands run' });
  expect(within(where).getByLabelText('Container network')).toBeInTheDocument();
  expect(within(where).getByLabelText('Container image')).toBeInTheDocument();
  expect(
    within(where).getByRole('group', { name: 'Container danger zone' }),
  ).toBeInTheDocument();
  expect(where).toHaveTextContent('0 pending imports');
  unmount();

  // Back on this computer with a container left to clean up: it stays in reach.
  const local = options();
  render(<DeveloperRepositoryPanel {...local} />);
  await ready();
  where = screen.getByRole('region', { name: 'Where commands run' });
  expect(
    within(where).getByRole('button', { name: 'Clean up container' }),
  ).toBeEnabled();
});

it('shows a blocked policy review without making it executable', async () => {
  const props = options();
  props.review.mockImplementationOnce(async (action, payload) => ({
    schema_version: 1,
    action,
    resource_id: page.resource_id,
    conversation_id: page.conversation_id,
    binding_id: page.binding_id,
    binding_revision: page.binding_revision,
    resource_revision: page.resource_revision,
    revision: payload.revision,
    policy_action: 'git_push',
    policy_decision: 'block',
    approval_required: true,
    disclosures: ['Remote changes are blocked.'],
    action_digest: 'b'.repeat(64),
  }));
  render(<DeveloperRepositoryPanel {...props} />);
  fireEvent.click(await ready());
  await screen.findByText(/policy blocks this action/);
  expect(props.execute).not.toHaveBeenCalled();
});

it('retains one unconfirmed command across remount and checks only that command', async () => {
  const props = options();
  props.execute.mockRejectedValueOnce(Error('response lost'));
  const rendered = render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  fireEvent.click(screen.getByRole('button', { name: 'Push branch' }));
  await screen.findByText('Synthetic reviewed repository effect.');
  fireEvent.click(
    screen.getByRole('button', { name: 'Confirm repository action' }),
  );
  await screen.findByText(/original change is unconfirmed/i);
  const original = props.execute.mock.calls[0];
  rendered.unmount();
  render(<DeveloperRepositoryPanel {...props} />);
  const recovery = screen.getByRole('button', {
    name: 'Check original repository change',
  });
  await waitFor(() => expect(recovery).toBeEnabled());
  fireEvent.click(recovery);
  await screen.findByText('Pushed.');
  expect(props.execute.mock.calls[1]).toEqual(original);
  expect(props.review).toHaveBeenCalledOnce();
});

it('stops waiting for a push that was cut short, and says where to look', async () => {
  const props = options();
  props.execute
    .mockRejectedValueOnce(Error('response lost'))
    .mockRejectedValueOnce({ code: 'push_cut_short' });
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  fireEvent.click(screen.getByRole('button', { name: 'Push branch' }));
  await screen.findByText('Synthetic reviewed repository effect.');
  fireEvent.click(
    screen.getByRole('button', { name: 'Confirm repository action' }),
  );
  fireEvent.click(
    await screen.findByRole('button', {
      name: 'Check original repository change',
    }),
  );
  await screen.findByText(/This may have been pushed\. Check the branch/);
  expect(
    screen.queryByRole('button', { name: 'Check original repository change' }),
  ).toBeNull();
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Push branch' })).toBeEnabled(),
  );
});

it('tombstones drafts and an in-flight command when authentication ends', async () => {
  const props = options();
  let resolve!: (receipt: DeveloperRepositoryReceipt) => void;
  props.execute.mockReturnValue(
    new Promise((done) => {
      resolve = done;
    }),
  );
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  fireEvent.change(screen.getByLabelText('Pull request body'), {
    target: { value: 'private draft' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Push branch' }));
  await screen.findByText('Synthetic reviewed repository effect.');
  fireEvent.click(
    screen.getByRole('button', { name: 'Confirm repository action' }),
  );
  const command = props.execute.mock.calls[0][0];
  act(() => props.session.dispose());
  await act(async () =>
    resolve({
      schema_version: 1,
      command_id: command.command_id,
      action: command.type,
      resource_id: page.resource_id,
      conversation_id: page.conversation_id,
      status: 'completed',
      code: null,
      revision: 'c'.repeat(64),
      worktree_id: null,
      external_url: null,
    }),
  );
  expect(props.session.hasRetained()).toBe(false);
  expect(props.session.getSnapshot().drafts.pullBody).toBe('');
  expect(screen.queryByText('private draft')).not.toBeInTheDocument();
  expect(
    screen.getByText('Sign in again to manage the repository.'),
  ).toBeVisible();
});

it('rejects a response for another resource and retains the original recovery identity', async () => {
  const props = options();
  props.execute.mockImplementationOnce(async (command) => ({
    schema_version: 1,
    command_id: command.command_id,
    action: command.type,
    resource_id: 'other-workspace',
    conversation_id: page.conversation_id,
    status: 'completed',
    code: null,
    revision: 'c'.repeat(64),
    worktree_id: null,
    external_url: null,
  }));
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  fireEvent.click(screen.getByRole('button', { name: 'Push branch' }));
  await screen.findByText('Synthetic reviewed repository effect.');
  fireEvent.click(
    screen.getByRole('button', { name: 'Confirm repository action' }),
  );
  await screen.findByText(/receipt target did not match/i);
  expect(
    screen.getByRole('button', { name: 'Check original repository change' }),
  ).toBeVisible();
});

it('re-reads the repository when the inspector reads the folder again', async () => {
  const props = options();
  const view = render(
    <DeveloperRepositoryPanel {...props} revisionKey="0:a" />,
  );
  await ready();
  expect(props.load).toHaveBeenCalledOnce();
  view.rerender(<DeveloperRepositoryPanel {...props} revisionKey="0:b" />);
  await waitFor(() => expect(props.load).toHaveBeenCalledTimes(2));
  expect(props.review).not.toHaveBeenCalled();
});

it('lets a review finish before re-reading for a new inspector revision', async () => {
  const user = userEvent.setup();
  const props = options();
  const answer = props.review.getMockImplementation()!;
  let finish = () => undefined as unknown;
  let signal: AbortSignal | undefined;
  props.review.mockImplementationOnce(
    (action, payload, reviewSignal: AbortSignal) =>
      new Promise((resolve) => {
        signal = reviewSignal;
        finish = () => resolve(answer(action, payload, reviewSignal));
      }),
  );
  const view = render(
    <DeveloperRepositoryPanel {...props} revisionKey="0:a" />,
  );
  await ready();
  await user.click(screen.getByRole('button', { name: 'Push branch' }));
  await waitFor(() => expect(props.review).toHaveBeenCalledOnce());
  view.rerender(<DeveloperRepositoryPanel {...props} revisionKey="0:b" />);
  expect(signal?.aborted).toBe(false);
  expect(props.load).toHaveBeenCalledOnce();
  await act(async () => {
    finish();
  });
  // The review stands, and the skipped read runs afterwards.
  await screen.findByRole('group', { name: 'Confirm repository change' });
  await waitFor(() => expect(props.load).toHaveBeenCalledTimes(2));
  expect(signal?.aborted).toBe(false);
  expect(props.execute).not.toHaveBeenCalled();
});

it('lets a click during a background re-read supersede it and re-read afterwards', async () => {
  const user = userEvent.setup();
  const props = options();
  let backgroundSignal: AbortSignal | undefined;
  const view = render(
    <DeveloperRepositoryPanel {...props} revisionKey="0:a" />,
  );
  await ready();
  // The inspector's next revision starts a re-read that is still in flight.
  props.load.mockImplementationOnce(
    (signal: AbortSignal) =>
      new Promise(() => {
        backgroundSignal = signal;
      }),
  );
  view.rerender(<DeveloperRepositoryPanel {...props} revisionKey="0:b" />);
  await waitFor(() => expect(props.load).toHaveBeenCalledTimes(2));
  const push = screen.getByRole('button', { name: 'Push branch' });
  expect(push).toBeEnabled();
  await user.click(push);
  await screen.findByRole('group', { name: 'Confirm repository change' });
  expect(props.review).toHaveBeenCalledOnce();
  expect(backgroundSignal?.aborted).toBe(true);
  // The superseded read runs again once the review is in.
  await waitFor(() => expect(props.load).toHaveBeenCalledTimes(3));
});

it('does not read or reuse a session outside its exact binding scope', async () => {
  const props = options();
  render(<DeveloperRepositoryPanel {...props} scope="another-scope" />);
  expect(await screen.findByText('Developer workspace changed')).toBeVisible();
  await waitFor(() => expect(props.load).not.toHaveBeenCalled());
});

it('shows the Connect GitHub card when a pull request needs the GitHub tool', async () => {
  const props = options();
  props.review.mockRejectedValueOnce({ code: 'github_cli_missing' });
  render(
    <MemoryRouter>
      <DeveloperRepositoryPanel {...props} />
    </MemoryRouter>,
  );
  await ready();
  fireEvent.change(screen.getByLabelText('Pull request title'), {
    target: { value: 'Add dates' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Open pull request' }));
  const card = await screen.findByRole('group', { name: 'Connect GitHub' });
  expect(card).toHaveTextContent('GitHub command-line tool (gh)');
  expect(
    within(card).getByRole('link', { name: 'Connect GitHub' }),
  ).toHaveAttribute('href', '/settings/apps/github');
  expect(screen.queryByRole('alert')).toBeNull();
  expect(props.execute).not.toHaveBeenCalled();
});

it('keeps sandbox choices made while a re-read was on its way (B176)', async () => {
  const props = options();
  let finish = () => undefined as unknown;
  const view = render(
    <DeveloperRepositoryPanel {...props} revisionKey="0:a" />,
  );
  await ready();
  props.load.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = () => resolve(page);
      }),
  );
  view.rerender(<DeveloperRepositoryPanel {...props} revisionKey="0:b" />);
  await waitFor(() => expect(props.load).toHaveBeenCalledTimes(2));
  fireEvent.change(screen.getByLabelText('Execution mode'), {
    target: { value: 'docker' },
  });
  await act(async () => {
    finish();
  });
  expect(screen.getByLabelText('Execution mode')).toHaveValue('docker');
  // Fields the person left alone still follow the repository.
  expect(screen.getByLabelText('Container image')).toHaveValue(
    page.sandbox.image,
  );
});

it('confirms a pull request beside its button and links the result (B300)', async () => {
  const props = options();
  props.execute.mockImplementationOnce(async (command) => ({
    schema_version: 1,
    command_id: command.command_id,
    action: command.type,
    resource_id: page.resource_id,
    conversation_id: page.conversation_id,
    status: 'completed',
    code: null,
    revision: 'c'.repeat(64),
    worktree_id: null,
    external_url: 'https://github.com/example/csv-kit/pull/12',
  }));
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  fireEvent.click(screen.getByText('Pull request', { selector: 'summary' }));
  fireEvent.change(screen.getByLabelText('Pull request title'), {
    target: { value: 'Quote CSV fields that contain commas' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Open pull request' }));
  const remote = screen.getByRole('region', { name: 'Remote' });
  const confirm = await within(remote).findByRole('group', {
    name: 'Confirm repository change',
  });
  await waitFor(() => expect(confirm).toHaveFocus());
  fireEvent.click(
    within(confirm).getByRole('button', { name: 'Confirm repository action' }),
  );
  expect(
    await within(remote).findByText(/Pull request #12 opened\./),
  ).toBeVisible();
  expect(
    within(remote).getByRole('link', { name: 'Open it on GitHub' }),
  ).toHaveAttribute('href', 'https://github.com/example/csv-kit/pull/12');
});

it("shows the branch's pull request instead of an empty new-PR form (B336)", async () => {
  const props = options();
  props.load.mockResolvedValue({
    ...page,
    repository: {
      ...page.repository,
      branch: 'fix/rbt-9-dates',
      open_pull_request: {
        number: 11,
        title: 'Fix the date contract',
        url: 'https://github.com/example/shop/pull/11',
        draft: true,
        opened_at: new Date(Date.now() - 60_000).toISOString(),
      },
    },
  });
  render(<DeveloperRepositoryPanel {...props} />);
  await ready();
  const remote = screen.getByRole('region', { name: 'Remote' });
  const card = within(remote).getByRole('group', { name: 'Pull request' });
  expect(card).toHaveTextContent('Fix the date contract');
  expect(card).toHaveTextContent('#11 · Draft');
  expect(
    within(card).getByRole('link', { name: 'Open on GitHub' }),
  ).toHaveAttribute('href', 'https://github.com/example/shop/pull/11');
  expect(screen.queryByLabelText('Pull request title')).toBeNull();
  expect(
    screen.queryByText('Pull request', { selector: 'summary' }),
  ).toBeNull();
  expect(props.review).not.toHaveBeenCalled();
});
