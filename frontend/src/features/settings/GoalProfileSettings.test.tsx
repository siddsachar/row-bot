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
import GoalProfileSettings, {
  createGoalProfileSettingsSession,
  type GoalPage,
  type GoalReceipt,
  type ProfilePage,
  type ProfileReceipt,
  type ProfileSummary,
} from './GoalProfileSettings';

const currentGoal = {
  id: 'goal-1',
  scope: 'conversation' as const,
  conversation_id: 'conversation-1',
  objective: 'Complete the migration',
  status: 'active' as const,
  revision: '3',
  turns_used: 4,
  max_turns: 24,
  token_budget: 0,
  tokens_used: 0,
  last_progress: 'Settings owner implemented.',
  last_reason: 'Continuing.',
  evidence: [],
  blockers: [],
  active_profile_id: 'profile-1',
};
const goalPage: GoalPage = {
  schema_version: 1,
  scope: 'conversation',
  conversation_id: 'conversation-1',
  revision: 'a'.repeat(64),
  current_goal_id: currentGoal.id,
  current_revision: currentGoal.revision,
  items: [currentGoal],
  total: 1,
  next_cursor: null,
  default_max_turns: 0,
};
const builtinProfile: ProfileSummary = {
  id: 'builtin:general',
  slug: 'general',
  display_name: 'General Assistant',
  description: 'A safe default.',
  when_to_use: 'General work.',
  scope: 'system',
  surface_scope: 'global',
  source: 'builtin',
  enabled: true,
  editable: false,
  revision: '1',
  capability: 'read_only',
  skills: [],
  context_mode: 'auto',
  workspace_mode: 'read_only',
  approval_mode: 'inherit',
  instructions_preview: 'A bounded public preview.',
  instructions_truncated: true,
  instruction_edit: { mode: 'replace_only', stored: true },
};
const userProfile: ProfileSummary = {
  ...builtinProfile,
  id: 'profile-1',
  slug: 'focused_writer',
  display_name: 'Focused Writer',
  description: 'Focused workspace edits.',
  scope: 'user',
  source: 'user_created',
  editable: true,
  revision: '4',
  capability: 'write_capable',
  workspace_mode: 'single_writer',
  skills: ['local-style'],
  instructions_preview: '[private preview]',
};
const profilePage: ProfilePage = {
  schema_version: 1,
  scope: 'global',
  revision: 'b'.repeat(64),
  items: [builtinProfile, userProfile],
  total: 2,
  next_cursor: null,
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

function options() {
  return {
    conversationId: 'conversation-1',
    session: createGoalProfileSettingsSession(),
    loadGoals: vi.fn().mockResolvedValue(goalPage),
    loadProfiles: vi.fn().mockResolvedValue(profilePage),
    loadProfile: vi.fn().mockImplementation(async (profileId: string) => ({
      schema_version: 1 as const,
      profile: profileId === userProfile.id ? userProfile : builtinProfile,
    })),
    loadProfileInstructions: vi
      .fn()
      .mockImplementation(async (profileId: string) => ({
        schema_version: 1 as const,
        profile_id: profileId,
        revision: '4',
        instructions: `Saved body of ${profileId}`,
        truncated: false,
      })),
    reviewGoal: vi.fn().mockImplementation(async (payload) => ({
      schema_version: 1 as const,
      ...payload,
      action_digest: 'c'.repeat(64),
      disclosures:
        payload.operation === 'start' ? ['Replaces current goal.'] : [],
      review_id: 'goal-review',
    })),
    executeGoal: vi.fn().mockImplementation(async (command) => ({
      command_id: command.command_id,
      status: 'completed',
      operation: command.payload.operation,
      goal: currentGoal,
    })),
    reviewProfile: vi.fn().mockImplementation(async (payload) => ({
      schema_version: 1 as const,
      ...payload,
      changes: {},
      action_digest: 'd'.repeat(64),
      disclosures: payload.operation === 'delete' ? ['Cannot be undone.'] : [],
      review_id: 'profile-review',
    })),
    executeProfile: vi.fn().mockImplementation(async (command) => ({
      command_id: command.command_id,
      status: 'completed',
      operation: command.payload.operation,
      profile: userProfile,
      profile_id: userProfile.id,
    })),
  };
}

async function openProfiles() {
  fireEvent.mouseDown(screen.getByRole('tab', { name: 'Agents' }), {
    button: 0,
  });
  await screen.findByText('General Assistant');
}

it('loads only this conversation and performs no mutation during passive reads', async () => {
  const props = options();
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  expect(props.loadGoals).toHaveBeenCalledWith(
    { conversation_id: 'conversation-1', query: '' },
    expect.any(AbortSignal),
  );
  expect(props.loadProfiles).not.toHaveBeenCalled();
  expect(props.reviewGoal).not.toHaveBeenCalled();
  expect(props.executeGoal).not.toHaveBeenCalled();
});

it('does not restart a settled read when parent callback identities change', async () => {
  const props = options();
  const view = render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');

  view.rerender(
    <GoalProfileSettings
      {...props}
      loadGoals={(query, signal) => props.loadGoals(query, signal)}
      loadProfiles={(query, signal) => props.loadProfiles(query, signal)}
    />,
  );
  fireEvent.mouseDown(screen.getByRole('tab', { name: 'Agents' }), {
    button: 0,
  });

  await screen.findByText('General Assistant');
  expect(props.loadGoals).toHaveBeenCalledTimes(1);
  expect(props.loadProfiles).toHaveBeenCalledTimes(1);
});

it('validates and applies the exact goal draft once', async () => {
  const props = options();
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  fireEvent.change(screen.getByLabelText('Goal objective'), {
    target: { value: 'Ship the reviewed migration' },
  });
  fireEvent.change(screen.getByLabelText('Maximum turns'), {
    target: { value: '40' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Start goal' }));
  await screen.findByText('Goal change completed.');
  expect(props.reviewGoal.mock.calls[0][0]).toEqual({
    conversation_id: 'conversation-1',
    goal_id: 'goal-1',
    revision: '3',
    operation: 'start',
    objective: 'Ship the reviewed migration',
    max_turns: 40,
    reason: null,
  });
  expect(props.executeGoal).toHaveBeenCalledTimes(1);
  expect(props.executeGoal.mock.calls[0][0].payload.operation).toBe('start');
  expect(props.session.hasRetained()).toBe(false);
});

it('starts a goal with no turn limit unless one is typed (B243)', async () => {
  const props = options();
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  expect(screen.getByLabelText('Maximum turns')).toHaveValue(null);
  expect(screen.getByText('Active · 4 of 24 turns')).toBeVisible();
  fireEvent.change(screen.getByLabelText('Goal objective'), {
    target: { value: 'Keep going overnight' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Start goal' }));
  await screen.findByText('Goal change completed.');
  expect(props.reviewGoal.mock.calls[0][0]).toMatchObject({
    operation: 'start',
    objective: 'Keep going overnight',
    max_turns: null,
  });
});

it('retains an uncertain goal attempt across remount for explicit recovery', async () => {
  const props = options();
  props.executeGoal.mockRejectedValueOnce(Error('transport lost'));
  const first = render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
  await screen.findByRole('button', { name: 'Check original change' });
  const original = props.executeGoal.mock.calls[0];
  first.unmount();
  render(<GoalProfileSettings {...props} />);
  const recover = screen.getByRole('button', { name: 'Check original change' });
  await waitFor(() => expect(recover).toBeEnabled());
  fireEvent.click(recover);
  await screen.findByText('Goal change completed.');
  expect(props.executeGoal.mock.calls[1]).toEqual(original);
  expect(props.reviewGoal).toHaveBeenCalledTimes(1);
});

it('stops waiting for a goal change that was cut short and reads the goals again', async () => {
  const props = options();
  props.executeGoal
    .mockRejectedValueOnce(Error('transport lost'))
    .mockRejectedValueOnce({ code: 'operation_cut_short' });
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  fireEvent.click(screen.getByRole('button', { name: 'Pause' }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Check original change' }),
  );
  await screen.findByText(/This was cut short/);
  expect(
    screen.queryByRole('button', { name: 'Check original change' }),
  ).toBeNull();
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Pause' })).toBeEnabled(),
  );
});

it('preserves stored profile instructions unless replacement is explicit', async () => {
  const props = options();
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  await openProfiles();
  fireEvent.click(screen.getByRole('button', { name: 'Edit Focused Writer' }));
  await screen.findByRole('group', { name: 'Edit profile' });
  expect(
    screen.queryByDisplayValue('[private preview]'),
  ).not.toBeInTheDocument();
  expect(screen.queryByLabelText('New instructions')).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Profile display name'), {
    target: { value: 'Focused Editor' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));
  await waitFor(() => expect(props.reviewProfile).toHaveBeenCalledTimes(1));
  expect(props.reviewProfile.mock.calls[0][0].fields.instructions).toBeNull();
  await screen.findByText('Profile change completed.');
  fireEvent.click(screen.getByRole('button', { name: 'Search profiles' }));
  await screen.findByRole('button', { name: 'Edit Focused Writer' });
  fireEvent.click(screen.getByRole('button', { name: 'Edit Focused Writer' }));
  await screen.findByRole('group', { name: 'Edit profile' });
  fireEvent.click(screen.getByRole('switch', { name: 'Replace instructions' }));
  fireEvent.change(screen.getByLabelText(/^New instructions/), {
    target: { value: 'Replacement body' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));
  await waitFor(() => expect(props.reviewProfile).toHaveBeenCalledTimes(2));
  expect(props.reviewProfile.mock.calls[1][0].fields.instructions).toBe(
    'Replacement body',
  );
});

it('picks profile skills by name and saves their IDs, with no tool list (F14, F31)', async () => {
  const props = options();
  render(
    <GoalProfileSettings
      {...props}
      searchSkills={async () => [
        { id: 'local-style', label: 'Local style', detail: 'Yours' },
      ]}
    />,
  );
  await screen.findByText('Complete the migration');
  await openProfiles();
  fireEvent.click(screen.getByRole('button', { name: 'Edit Focused Writer' }));
  await screen.findByRole('group', { name: 'Edit profile' });
  // An agent has the tools a chat has: there is no list to pick, only what its capability allows.
  expect(screen.queryByRole('group', { name: /Tools/ })).toBeNull();
  expect(
    screen.getByText(
      'Every agent has the tools a chat has. Read only lets it look, never change or send.',
    ),
  ).toBeInTheDocument();
  expect(
    await screen.findByRole('list', { name: 'Chosen skills' }),
  ).toHaveTextContent('Local style');
  fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));
  await waitFor(() => expect(props.reviewProfile).toHaveBeenCalledTimes(1));
  expect(props.reviewProfile.mock.calls[0][0].fields).toMatchObject({
    skills: ['local-style'],
  });
  expect(props.reviewProfile.mock.calls[0][0].fields).not.toHaveProperty(
    'allow_tools',
  );
});

it('edits a copy of the saved instructions only after showing them', async () => {
  const props = options();
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  await openProfiles();
  fireEvent.click(screen.getByRole('button', { name: 'Edit Focused Writer' }));
  await screen.findByRole('group', { name: 'Edit profile' });
  expect(props.loadProfileInstructions).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Show instructions' }));
  fireEvent.click(
    await screen.findByRole('button', { name: 'Edit these instructions' }),
  );
  const field = screen.getByLabelText(/^New instructions/);
  expect(field).toHaveValue('Saved body of profile-1');
  fireEvent.change(field, {
    target: { value: 'Saved body of profile-1, tightened.' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));
  await waitFor(() => expect(props.reviewProfile).toHaveBeenCalledTimes(1));
  expect(props.reviewProfile.mock.calls[0][0].fields.instructions).toBe(
    'Saved body of profile-1, tightened.',
  );
});

it('starts new instructions from a template while the field is empty', async () => {
  const user = userEvent.setup();
  const props = options();
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  await openProfiles();
  fireEvent.click(screen.getByRole('button', { name: 'Create profile' }));
  await user.click(
    screen.getByRole('button', { name: 'Start from a template' }),
  );
  await user.click(await screen.findByRole('menuitem', { name: 'Reviewer' }));
  expect(
    (screen.getByLabelText(/^New instructions/) as HTMLTextAreaElement).value,
  ).toMatch(/^You review work before it ships\./);
  expect(
    screen.queryByRole('button', { name: 'Start from a template' }),
  ).not.toBeInTheDocument();
});

it('keeps built-ins read only while allowing an explicit duplicate', async () => {
  const props = options();
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  await openProfiles();
  expect(
    screen.queryByRole('button', { name: 'Edit General Assistant' }),
  ).not.toBeInTheDocument();
  fireEvent.click(
    screen.getByRole('button', { name: 'Duplicate General Assistant' }),
  );
  await screen.findByRole('group', { name: 'Duplicate profile' });
  fireEvent.change(screen.getByLabelText('Copy slug'), {
    target: { value: 'general_copy' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Duplicate profile' }));
  await waitFor(() => expect(props.reviewProfile).toHaveBeenCalledTimes(1));
  expect(props.reviewProfile.mock.calls[0][0]).toMatchObject({
    profile_id: 'builtin:general',
    revision: '1',
    operation: 'duplicate',
    fields: null,
    target_slug: 'general_copy',
  });
});

it('manages grouped profiles without a conversation and starts a selected profile chat', async () => {
  const props = options();
  const onStartProfileChat = vi.fn();
  render(
    <GoalProfileSettings
      {...props}
      conversationId={undefined}
      profilesOnly
      onStartProfileChat={onStartProfileChat}
    />,
  );
  await screen.findByText('General Assistant');
  expect(props.loadGoals).not.toHaveBeenCalled();
  expect(screen.getByText('Everyday')).toBeInTheDocument();
  expect(screen.getByText('My Profiles')).toBeInTheDocument();
  fireEvent.click(
    screen.getByRole('button', { name: 'View General Assistant' }),
  );
  await screen.findByRole('region', { name: 'Profile details' });
  await waitFor(() =>
    expect(
      screen.getByRole('region', { name: 'Profile details' }),
    ).toHaveFocus(),
  );
  // F15: the saved body loads only when asked for.
  expect(props.loadProfileInstructions).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Show instructions' }));
  expect(
    await screen.findByRole('region', { name: 'Saved instructions' }),
  ).toHaveTextContent('Saved body of builtin:general');
  expect(props.loadProfileInstructions).toHaveBeenCalledTimes(1);
  // A built-in is read only: no edit from the details.
  expect(
    screen.queryByRole('button', { name: 'Edit these instructions' }),
  ).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Hide instructions' }));
  expect(
    screen.queryByRole('region', { name: 'Saved instructions' }),
  ).not.toBeInTheDocument();
  // B296: the policy reads in words, never the stored ids.
  const details = screen.getByRole('region', { name: 'Profile details' });
  expect(details).toHaveTextContent(
    'Workspace: Read only · Approvals: Same as the chat',
  );
  expect(details).toHaveTextContent('Reads only · Automatic context');
  expect(details).not.toHaveTextContent(/read_only|inherit/);
  fireEvent.click(screen.getByRole('button', { name: 'Close details' }));
  await waitFor(() =>
    expect(
      screen.getByRole('button', { name: 'View General Assistant' }),
    ).toHaveFocus(),
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Start chat with General Assistant' }),
  );
  expect(onStartProfileChat).toHaveBeenCalledWith(builtinProfile);
  expect(props.reviewProfile).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Create profile' }));
  expect(
    screen.getByRole('group', { name: 'Create profile' }),
  ).toBeInTheDocument();
});

it('opens a profile’s details under its own row, naming its skills, with Start chat', async () => {
  const props = options();
  const busy = {
    ...builtinProfile,
    skills: Array.from({ length: 25 }, (_, index) => `skill_${index + 1}`),
  };
  props.loadProfiles.mockResolvedValue({
    ...profilePage,
    items: [busy, userProfile],
  });
  props.loadProfile.mockResolvedValue({ schema_version: 1, profile: busy });
  const onStartProfileChat = vi.fn();
  render(
    <GoalProfileSettings
      {...props}
      conversationId={undefined}
      profilesOnly
      onStartProfileChat={onStartProfileChat}
    />,
  );
  const view = await screen.findByRole('button', {
    name: 'View General Assistant',
  });
  // Every row icon names itself in a tooltip.
  act(() => view.focus());
  expect(await screen.findByRole('tooltip')).toHaveTextContent(
    'View General Assistant',
  );
  fireEvent.click(view);
  const details = await screen.findByRole('region', {
    name: 'Profile details',
  });
  // Beside the row it belongs to, not after the whole list.
  expect(view.closest('li')).toContainElement(details);
  expect(details).toHaveTextContent(
    'Skills' +
      Array.from({ length: 20 }, (_, index) => `Skill ${index + 1}`).join(
        ', ',
      ) +
      ' and 5 more',
  );
  fireEvent.click(within(details).getByRole('button', { name: 'Start chat' }));
  expect(onStartProfileChat).toHaveBeenCalledWith(busy);
});

it('lays the profile library directly on its dialog, with an icon Refresh that reloads it', async () => {
  const props = options();
  const { container } = render(
    <GoalProfileSettings {...props} conversationId={undefined} profilesOnly />,
  );
  await screen.findByText('General Assistant');
  // No card inside the dialog: the library is not framed as a settings
  // section, twice over, as it was.
  expect(container.querySelector('.settings-section, .surface')).toBeNull();
  expect(
    screen.getByRole('searchbox', { name: 'Search profiles' }),
  ).toBeVisible();
  const refresh = screen.getByRole('button', { name: 'Refresh profiles' });
  expect(refresh.textContent).toBe('');
  expect(props.loadProfiles).toHaveBeenCalledTimes(1);
  fireEvent.click(refresh);
  await waitFor(() => expect(props.loadProfiles).toHaveBeenCalledTimes(2));
});

it('pins a profile as a sidebar favourite on this device, and only one that can start a chat (B268)', async () => {
  const props = options();
  const disabled = {
    ...userProfile,
    id: 'profile-off',
    display_name: 'Retired Helper',
    enabled: false,
  };
  props.loadProfiles.mockResolvedValue({
    ...profilePage,
    items: [builtinProfile, userProfile, disabled],
    total: 3,
  });
  const library = (
    <GoalProfileSettings
      {...props}
      conversationId={undefined}
      profilesOnly
      onStartProfileChat={vi.fn()}
    />
  );
  const view = render(library);
  const pin = await screen.findByRole('button', {
    name: 'Pin General Assistant to the sidebar',
  });
  expect(pin).toHaveAttribute('aria-pressed', 'false');
  expect(
    screen.queryByRole('button', { name: /Pin Retired Helper/ }),
  ).toBeNull();
  fireEvent.click(pin);
  expect(
    screen.getByRole('button', {
      name: 'Unpin General Assistant from the sidebar',
    }),
  ).toHaveAttribute('aria-pressed', 'true');
  // Remembered: the library opens again with it pinned.
  view.unmount();
  render(library);
  const unpin = await screen.findByRole('button', {
    name: 'Unpin General Assistant from the sidebar',
  });
  fireEvent.click(unpin);
  expect(
    screen.getByRole('button', {
      name: 'Pin General Assistant to the sidebar',
    }),
  ).toHaveAttribute('aria-pressed', 'false');
  expect(props.reviewProfile).not.toHaveBeenCalled();
});

it('loads the profile panel after a retained session finishes another read', async () => {
  const props = options();
  props.session.update({ busy: 'load-goals' });
  render(
    <GoalProfileSettings {...props} conversationId={undefined} profilesOnly />,
  );
  expect(props.loadProfiles).not.toHaveBeenCalled();
  act(() => props.session.update({ busy: '' }));
  await screen.findByText('General Assistant');
  expect(props.loadProfiles).toHaveBeenCalledTimes(1);
});

it('groups built-in and custom profile scopes with independent disclosure state', async () => {
  const props = options();
  const variants = [
    {
      ...builtinProfile,
      id: 'builtin:work',
      display_name: 'Work Helper',
      group: 'Work',
    },
    {
      ...builtinProfile,
      id: 'builtin:creative',
      display_name: 'Creative Helper',
      group: 'Creative',
    },
    {
      ...builtinProfile,
      id: 'builtin:developer',
      display_name: 'Developer Helper',
      group: 'Developer',
    },
    {
      ...builtinProfile,
      id: 'builtin:advanced',
      display_name: 'Advanced Helper',
      group: 'Advanced/Internal',
    },
    { ...userProfile, id: 'workspace:helper', scope: 'workspace' as const },
    { ...userProfile, id: 'plugin:helper', scope: 'plugin' as const },
    { ...userProfile, id: 'imported:helper', scope: 'imported' as const },
  ];
  props.loadProfiles.mockResolvedValue({
    ...profilePage,
    items: [builtinProfile, userProfile, ...variants],
    total: variants.length + 2,
  });
  render(<GoalProfileSettings {...props} profilesOnly />);
  await screen.findByText('Work Helper');
  for (const group of [
    'Everyday',
    'Work',
    'Creative',
    'Developer',
    'Advanced/Internal',
    'My Profiles',
    'Workspace Profiles',
    'Plugin Profiles',
    'Imported Profiles',
  ])
    expect(screen.getByText(group, { exact: true })).toBeInTheDocument();
  const work = screen.getByText('Work', { exact: true }).closest('details')!;
  expect(work.open).toBe(false);
  fireEvent.click(work.querySelector('summary')!);
  expect(work.open).toBe(true);
  expect(screen.getByText('Everyday').closest('details')!.open).toBe(true);
});

it('creates a bounded profile draft from one click', async () => {
  const props = options();
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  await openProfiles();
  const mine = () =>
    screen.getByText('My Profiles', { exact: true }).closest('details')!;
  expect(mine().open).toBe(false);
  fireEvent.click(screen.getByRole('button', { name: 'Create profile' }));
  fireEvent.change(screen.getByLabelText('Profile slug'), {
    target: { value: 'safe_reader' },
  });
  fireEvent.change(screen.getByLabelText('Profile display name'), {
    target: { value: 'Safe Reader' },
  });
  fireEvent.change(screen.getByLabelText(/^New instructions/), {
    target: { value: 'Read local files only.' },
  });
  fireEvent.click(
    screen.getAllByRole('button', { name: 'Create profile' }).at(-1)!,
  );
  await waitFor(() => expect(props.reviewProfile).toHaveBeenCalledTimes(1));
  expect(props.reviewProfile.mock.calls[0][0]).toMatchObject({
    profile_id: null,
    revision: 'none',
    operation: 'create',
    target_slug: null,
    target_name: null,
    fields: {
      slug: 'safe_reader',
      display_name: 'Safe Reader',
      instructions: 'Read local files only.',
      capability: 'read_only',
    },
  });
  await waitFor(() => expect(props.executeProfile).toHaveBeenCalledOnce());
  // The created profile's group opens so the new row is visible.
  await waitFor(() => expect(mine().open).toBe(true));
});

it('tombstones private drafts and late settlements after authentication loss', async () => {
  const props = options();
  const pending = deferred<ProfileReceipt>();
  props.executeProfile.mockReturnValue(pending.promise);
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  await openProfiles();
  fireEvent.click(screen.getByRole('button', { name: 'Create profile' }));
  fireEvent.change(screen.getByLabelText('Profile slug'), {
    target: { value: 'private_profile' },
  });
  fireEvent.change(screen.getByLabelText('Profile display name'), {
    target: { value: 'Private Profile' },
  });
  fireEvent.change(screen.getByLabelText(/^New instructions/), {
    target: { value: 'private-instruction-body' },
  });
  fireEvent.click(
    screen.getAllByRole('button', { name: 'Create profile' }).at(-1)!,
  );
  await waitFor(() => expect(props.executeProfile).toHaveBeenCalledOnce());
  const command = props.executeProfile.mock.calls[0][0];
  act(() => props.session.dispose());
  await act(async () =>
    pending.resolve({
      command_id: command.command_id,
      status: 'completed',
      profile_id: 'private-profile',
    }),
  );
  expect(JSON.stringify(props.session.getSnapshot())).not.toContain(
    'private-instruction-body',
  );
  expect(props.session.getSnapshot().pending).toBeNull();
  expect(props.session.hasRetained()).toBe(false);
  expect(screen.getByText(/Sign in again/)).toBeVisible();
});

it('admits one execution during repeated synchronous clicks', async () => {
  const props = options();
  const pending = deferred<GoalReceipt>();
  props.executeGoal.mockReturnValue(pending.promise);
  render(<GoalProfileSettings {...props} />);
  await screen.findByText('Complete the migration');
  const apply = screen.getByRole('button', { name: 'Pause' });
  act(() => {
    apply.click();
    apply.click();
  });
  await waitFor(() => expect(props.executeGoal).toHaveBeenCalledTimes(1));
  act(() => props.session.dispose());
  await act(async () => pending.reject(Error('synthetic cancellation')));
});

it('names the profile in its delete confirmation and keeps it on Keep profile', async () => {
  const props = options();
  render(
    <GoalProfileSettings {...props} conversationId={undefined} profilesOnly />,
  );
  await screen.findByText('Focused Writer');
  fireEvent.click(
    screen.getByRole('button', { name: 'Delete Focused Writer' }),
  );
  const review = await screen.findByRole('region', {
    name: 'Goal or profile change review',
  });
  expect(
    within(review).getByRole('heading', { name: 'Delete “Focused Writer”?' }),
  ).toBeVisible();
  expect(within(review).getByText('Cannot be undone.')).toBeVisible();
  expect(within(review).queryByText(/Profile action/)).not.toBeInTheDocument();
  expect(
    within(review).getByRole('button', { name: 'Confirm removal' }),
  ).toHaveClass('danger');
  fireEvent.click(within(review).getByRole('button', { name: 'Keep profile' }));
  await waitFor(() =>
    expect(
      screen.queryByRole('region', { name: 'Goal or profile change review' }),
    ).not.toBeInTheDocument(),
  );
  expect(props.executeProfile).not.toHaveBeenCalled();
});

it('opens the group that holds a search match', async () => {
  const props = options();
  props.loadProfiles.mockImplementation(async ({ query }) =>
    query ? { ...profilePage, items: [userProfile], total: 1 } : profilePage,
  );
  const { container } = render(
    <GoalProfileSettings {...props} conversationId={undefined} profilesOnly />,
  );
  await screen.findByText('General Assistant');
  const mine = () =>
    [...container.querySelectorAll('details.profile-library-group')].find(
      (group) =>
        group.querySelector('summary')?.textContent?.includes('My Profiles'),
    ) as HTMLDetailsElement;
  expect(mine().open).toBe(false);
  fireEvent.change(screen.getByLabelText('Search profiles'), {
    target: { value: 'focused' },
  });
  fireEvent.keyDown(screen.getByLabelText('Search profiles'), { key: 'Enter' });
  await waitFor(() => expect(mine().open).toBe(true));
  expect(
    screen.getByRole('button', { name: 'Delete Focused Writer' }),
  ).toBeVisible();
});

it.each([
  ['on Row-Bot’s own computer', true],
  ['over remote access or on a paired phone', false],
] as const)(
  'the person’s own agent offers Try in a sandbox %s, a built-in never (X1)',
  async (_where, sandboxesHere) => {
    render(
      <GoalProfileSettings
        {...options()}
        conversationId={undefined}
        profilesOnly
        sandboxesHere={sandboxesHere}
      />,
    );
    await screen.findByText('Focused Writer');
    expect(
      screen.queryAllByRole('button', {
        name: 'Try Focused Writer in a sandbox',
      }),
    ).toHaveLength(sandboxesHere ? 1 : 0);
    expect(
      screen.queryByRole('button', {
        name: 'Try General Assistant in a sandbox',
      }),
    ).toBeNull();
  },
);
