import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import SkillsSettings, {
  createSkillsSettingsSession,
  type SkillAction,
  type SkillDetail,
  type SkillPage,
  type SkillSummary,
  type SkillProposalPage,
  type SkillReceipt,
  type SkillReview,
  type SkillsSettingsIO,
} from './SkillsSettings';

function page(overrides: Partial<SkillPage> = {}): SkillPage {
  return {
    schema_version: 1,
    revision: 'a'.repeat(64),
    availability: 'available',
    total: 1,
    next_cursor: null,
    items: [
      {
        id: 'sample',
        display_name: 'Sample skill',
        icon: '✨',
        description: 'Saved workflow',
        source: 'user',
        version: '1.0',
        tags: ['local'],
        activation: {},
        available: true,
        pinned: false,
        editable: true,
        tool_guide: false,
        revision: 'b'.repeat(64),
        instructions_preview: 'Use approved inputs.',
        truncated: false,
      },
    ],
    ...overrides,
  };
}

const proposals: SkillProposalPage = {
  schema_version: 1,
  revision: 'missing',
  items: [],
  truncated: false,
};

function detail(): SkillDetail {
  return {
    schema_version: 1,
    library_revision: 'a'.repeat(64),
    skill: { ...page().items[0], instructions: 'Use approved inputs.' },
  };
}

function reviewed(
  action: SkillAction,
  payload: Record<string, unknown>,
): SkillReview {
  return {
    schema_version: 1,
    action,
    revision: String(payload.revision),
    target: String(payload.name ?? payload.proposal_id ?? 'imported'),
    before_revision: null,
    after: null,
    action_digest: 'c'.repeat(64),
    review_id: 'review-nonce',
  };
}

function io(changes: Partial<SkillsSettingsIO> = {}): SkillsSettingsIO {
  return {
    list: vi.fn(async () => page()),
    detail: vi.fn(async () => detail()),
    proposals: vi.fn(async () => proposals),
    review: vi.fn(async (action, payload) => reviewed(action, payload)),
    execute: vi.fn(async (command): Promise<SkillReceipt> => ({
      command_id: command.command_id,
      status: 'completed',
      action: command.type,
      skill_id: String(command.payload.name ?? 'sample'),
      revision: 'd'.repeat(64),
      code: null,
    })),
    receipt: vi.fn(async (commandId): Promise<SkillReceipt> => ({
      command_id: commandId,
      status: 'completed',
      action: 'skill.edit',
      skill_id: 'sample',
      revision: 'd'.repeat(64),
      code: null,
    })),
    ...changes,
  };
}

/**
 * A typist that sends every key event but skips user-event's default
 * setTimeout(0) between keys, which Windows rounds up to about 15 ms: the
 * forms below type 30 to 50 characters each.
 */
function typist() {
  return userEvent.setup({ delay: null });
}

it('renders path-free skills as text and searches from the inline field', async () => {
  const api = io({
    list: vi.fn(async () =>
      page({
        items: [
          {
            ...page().items[0],
            display_name: '<script>sentinel()</script>',
            description: '<img onerror=sentinel()>',
          },
        ],
      }),
    ),
  });
  const { container } = render(
    <SkillsSettings session={createSkillsSettingsSession()} io={api} />,
  );
  expect(
    await screen.findByText(/<script>sentinel\(\)<\/script>/),
  ).toBeVisible();
  expect(screen.getByText('<img onerror=sentinel()>')).toBeVisible();
  expect(container.querySelector('script,img')).toBeNull();
  await userEvent.type(screen.getByRole('searchbox'), '  saved  ');
  // Typing waits for a pause; Enter searches at once.
  expect(api.list).toHaveBeenCalledTimes(1);
  await userEvent.keyboard('{Enter}');
  expect(api.list).toHaveBeenLastCalledWith(
    'saved',
    undefined,
    undefined,
    'all',
    'name',
    expect.any(AbortSignal),
  );
  expect(container.textContent).not.toMatch(/[A-Z]:\\|\/Users\/|\/home\//);
});

it('presents compact skill rows with saved metrics, filters, and sorting', async () => {
  const original = page().items[0];
  const api = io({
    list: vi.fn(async (_query, _source, _cursor, filter, sort) => {
      const items: SkillSummary[] = [
        {
          ...original,
          id: 'zulu',
          display_name: 'Zulu bundled',
          source: 'bundled',
          pinned: true,
          editable: false,
        },
        {
          ...original,
          id: 'alpha',
          display_name: 'Alpha custom',
          available: false,
        },
        {
          ...original,
          id: 'beta',
          display_name: 'Beta custom',
        },
      ];
      const filtered =
        filter === 'pinned' ? items.filter((item) => item.pinned) : items;
      if (sort === 'name')
        filtered.sort((a, b) => a.display_name.localeCompare(b.display_name));
      return page({ total: filtered.length, items: filtered });
    }),
  });
  const { container } = render(
    <SkillsSettings session={createSkillsSettingsSession()} io={api} />,
  );
  // The whole library is loaded, so the counts need no "shown" qualifier.
  expect(await screen.findByText('2 available')).toBeVisible();
  expect(screen.getByText('1 pinned')).toBeVisible();
  expect(screen.getByText('2 custom')).toBeVisible();
  const list = container.querySelector('.settings-skill-list')!;
  expect(list.querySelectorAll('.settings-skill-row')).toHaveLength(3);
  expect(list.querySelector('.surface')).toBeNull();
  expect(
    [...list.querySelectorAll('.settings-skill-summary strong')].map(
      (item) => item.textContent,
    ),
  ).toEqual(['✨ Alpha custom', '✨ Beta custom', '✨ Zulu bundled']);

  await userEvent.selectOptions(screen.getByLabelText('Filter'), 'pinned');
  expect(await screen.findByText(/1 shown of 1 matching skills/)).toBeVisible();
  // A filter narrows the page, so the summary counts the matches only.
  expect(screen.getByText('1 matching')).toBeVisible();
  expect(screen.queryByText('1 pinned')).not.toBeInTheDocument();
  expect(screen.queryByText('✨ Alpha custom')).not.toBeInTheDocument();
  expect(screen.getByText('✨ Zulu bundled')).toBeVisible();

  await userEvent.selectOptions(screen.getByLabelText('Filter'), 'all');
  expect(await screen.findByText(/3 shown of 3 matching skills/)).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('Sort'), 'tokens');
  expect(await screen.findByText(/3 shown of 3 matching skills/)).toBeVisible();
  expect(api.list).toHaveBeenLastCalledWith(
    '',
    undefined,
    undefined,
    'all',
    'tokens',
    expect.any(AbortSignal),
  );
  expect(
    [...list.querySelectorAll('.settings-skill-summary strong')].map(
      (item) => item.textContent,
    ),
  ).toEqual(['✨ Zulu bundled', '✨ Alpha custom', '✨ Beta custom']);
});

it('updates availability through an accessible switch in one click', async () => {
  const api = io();
  render(<SkillsSettings session={createSkillsSettingsSession()} io={api} />);
  const row = within(
    (await screen.findByText('✨ Sample skill')).closest('li')!,
  );
  fireEvent.click(row.getByRole('switch', { name: 'Sample skill available' }));
  expect(await screen.findByText('Skill change saved.')).toBeVisible();
  expect(row.getByText('Available')).toBeVisible();
  expect(row.getByRole('button', { name: 'Pin for new work' })).toHaveAttribute(
    'aria-pressed',
    'false',
  );
  expect(api.review).toHaveBeenCalledWith(
    'skill.preference',
    {
      revision: 'a'.repeat(64),
      name: 'sample',
      preference: 'availability',
      value: false,
    },
    expect.any(AbortSignal),
  );
  expect(api.execute).toHaveBeenCalledWith(
    expect.objectContaining({
      type: 'skill.preference',
      payload: expect.objectContaining({ review_id: 'review-nonce' }),
    }),
    expect.objectContaining({ action: 'skill.preference' }),
  );
});

it('creates and imports from one explicit click per action', async () => {
  const user = typist();
  const api = io();
  render(<SkillsSettings session={createSkillsSettingsSession()} io={api} />);
  await screen.findByText('✨ Sample skill');
  fireEvent.click(screen.getByRole('button', { name: 'Create skill' }));
  // Its name is made from the display name.
  await user.type(screen.getByLabelText('Display name'), 'New skill');
  expect(screen.getByText('new_skill')).toBeVisible();
  expect(screen.queryByLabelText('Skill name')).toBeNull();
  await user.type(
    screen.getByLabelText('Instructions'),
    'Review this workflow.',
  );
  fireEvent.click(screen.getByRole('button', { name: 'Save new skill' }));
  await screen.findByText('Skill change saved.');
  expect(api.execute).toHaveBeenCalledTimes(1);

  const text = '---\nname: imported\n---\nImported workflow.';
  expect(screen.getByLabelText('Import SKILL.md text')).not.toBeVisible();
  fireEvent.click(screen.getByText('Import a skill'));
  fireEvent.change(screen.getByLabelText('Import SKILL.md text'), {
    target: { value: text },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Import skill' }));
  await screen.findByText('Skill change saved.');
  expect(api.review).toHaveBeenLastCalledWith(
    'skill.import',
    {
      revision: 'a'.repeat(64),
      content: text,
    },
    expect.any(AbortSignal),
  );
});

it('explains the skill name rule before review instead of failing it', async () => {
  const user = typist();
  const api = io();
  render(<SkillsSettings session={createSkillsSettingsSession()} io={api} />);
  await screen.findByText('✨ Sample skill');
  fireEvent.click(screen.getByRole('button', { name: 'Create skill' }));
  await user.type(screen.getByLabelText('Display name'), 'Weekly review');
  fireEvent.click(screen.getByRole('button', { name: 'Change skill name' }));
  const name = screen.getByLabelText('Skill name');
  expect(name).toHaveValue('weekly_review');
  await user.clear(name);
  await user.type(name, 'weekly-review');
  await user.type(screen.getByLabelText('Instructions'), 'Review.');
  expect(name).toHaveAttribute('aria-invalid', 'true');
  expect(name).toHaveAccessibleDescription(/^Not a valid name\. Lowercase/);
  expect(screen.getByRole('button', { name: 'Save new skill' })).toBeDisabled();
  await user.clear(name);
  await user.type(name, 'weekly_review');
  expect(name).not.toHaveAttribute('aria-invalid');
  expect(screen.getByRole('button', { name: 'Save new skill' })).toBeEnabled();
  expect(api.review).not.toHaveBeenCalledWith(
    'skill.create',
    expect.anything(),
    expect.anything(),
  );
});

it('asks for a skill name when none comes from the display name', async () => {
  const user = typist();
  render(<SkillsSettings session={createSkillsSettingsSession()} io={io()} />);
  await screen.findByText('✨ Sample skill');
  fireEvent.click(screen.getByRole('button', { name: 'Create skill' }));
  await user.type(screen.getByLabelText('Display name'), '日本');
  const name = screen.getByLabelText('Skill name');
  expect(name).toHaveValue('');
  await user.type(name, 'japan_notes');
  // A name typed by hand stays when the display name changes.
  await user.type(screen.getByLabelText('Display name'), ' notes');
  expect(screen.getByLabelText('Skill name')).toHaveValue('japan_notes');
});

it('says which field to fix when the server refuses a new skill', async () => {
  const user = typist();
  const api = io({
    review: vi.fn(async () => {
      throw { status: 422, code: 'invalid_skill_fields' };
    }),
  });
  render(<SkillsSettings session={createSkillsSettingsSession()} io={api} />);
  await screen.findByText('✨ Sample skill');
  fireEvent.click(screen.getByRole('button', { name: 'Create skill' }));
  await user.type(screen.getByLabelText('Display name'), 'Weekly review');
  await user.type(screen.getByLabelText('Instructions'), 'Review.');
  fireEvent.click(screen.getByRole('button', { name: 'Save new skill' }));
  expect(
    await screen.findByText(/^Check the fields: a display name, icon/),
  ).toBeVisible();
  expect(screen.queryByText(/Reload and try again/)).not.toBeInTheDocument();
});

it('keeps supplemental imports and proposals closed in the resting view', async () => {
  const api = io({
    proposals: vi.fn(async () => ({
      ...proposals,
      items: [
        {
          id: 'proposal',
          type: 'create_skill' as const,
          title: 'Create a synthetic skill',
          rationale: 'Saved suggestion details',
          risk: 'low' as const,
          status: 'ready',
          preview: {},
        },
      ],
    })),
  });
  render(<SkillsSettings session={createSkillsSettingsSession()} io={api} />);
  await screen.findByText('✨ Sample skill');
  expect(screen.getByRole('button', { name: 'Create skill' })).toBeVisible();
  expect(screen.getByLabelText('Import SKILL.md text')).not.toBeVisible();
  expect(
    screen.getByText('Create a synthetic skill · ready'),
  ).not.toBeVisible();
  fireEvent.click(screen.getByText('Skill proposals'));
  expect(screen.getByText('Create a synthetic skill · ready')).toBeVisible();
});

it('keeps advanced editing local, with no public-skill Discover tab', async () => {
  render(<SkillsSettings session={createSkillsSettingsSession()} io={io()} />);
  await screen.findByText('✨ Sample skill');
  expect(
    screen.queryByRole('tab', { name: 'Discover' }),
  ).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Create skill' })).toBeVisible();
});

it('opens, edits, duplicates, and confirms destructive deletion', async () => {
  const api = io();
  render(<SkillsSettings session={createSkillsSettingsSession()} io={api} />);
  const row = within(
    (await screen.findByText('✨ Sample skill')).closest('li')!,
  );
  fireEvent.click(row.getByRole('button', { name: 'Open' }));
  expect(await screen.findByText('Use approved inputs.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Edit skill' }));
  fireEvent.change(screen.getByLabelText('Instructions'), {
    target: { value: 'Edited workflow.' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Save skill' }));
  await screen.findByText('Skill change saved.');
  expect(api.review).toHaveBeenLastCalledWith(
    'skill.edit',
    expect.objectContaining({
      name: 'sample',
      skill_revision: 'b'.repeat(64),
      fields: expect.objectContaining({ instructions: 'Edited workflow.' }),
    }),
    expect.any(AbortSignal),
  );
  fireEvent.click(row.getByRole('button', { name: 'Open' }));
  await screen.findByText('Use approved inputs.');
  fireEvent.click(screen.getByRole('button', { name: 'Duplicate skill' }));
  await screen.findByText('Skill change saved.');
  expect(api.review).toHaveBeenLastCalledWith(
    'skill.duplicate',
    expect.objectContaining({ new_name: 'sample_custom' }),
    expect.any(AbortSignal),
  );
  fireEvent.click(row.getByRole('button', { name: 'Open' }));
  await screen.findByText('Use approved inputs.');
  fireEvent.click(screen.getByRole('button', { name: 'Delete skill' }));
  expect(
    await screen.findByRole('button', { name: 'Confirm removal' }),
  ).toHaveClass('danger');
  // The confirmation names the skill as people see it and offers to keep it.
  expect(screen.getByText('Delete skill “Sample skill”.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Keep skill' })).toBeVisible();
});

it('keeps the exact unconfirmed command and performs receipt-only recovery', async () => {
  const original = createSkillsSettingsSession();
  const api = io({
    execute: vi.fn(async (command): Promise<SkillReceipt> => ({
      command_id: command.command_id,
      status: 'partial',
      action: command.type,
      skill_id: 'sample',
      revision: null,
      code: 'skill_outcome_uncertain',
    })),
  });
  const first = render(<SkillsSettings session={original} io={api} />);
  const row = within(
    (await screen.findByText('✨ Sample skill')).closest('li')!,
  );
  fireEvent.click(row.getByRole('button', { name: 'Pin for new work' }));
  expect(await screen.findByText(/couldn't confirm that change/)).toBeVisible();
  const command = original.getSnapshot().pending?.command;
  first.unmount();
  render(<SkillsSettings session={original} io={api} />);
  fireEvent.click(screen.getByRole('button', { name: 'Check again' }));
  await screen.findByText('The original skill change is confirmed.');
  expect(api.receipt).toHaveBeenCalledWith(
    command?.command_id,
    expect.any(AbortSignal),
  );
  expect(api.execute).toHaveBeenCalledTimes(1);
});

it('after a new sign-in keeps a new skill as typed, and never saves it again by itself', async () => {
  const session = createSkillsSettingsSession();
  const api = io({ execute: vi.fn(() => Promise.reject(Error('lost'))) });
  render(<SkillsSettings session={session} io={api} />);
  const row = within(
    (await screen.findByText('✨ Sample skill')).closest('li')!,
  );
  fireEvent.click(row.getByRole('button', { name: 'Pin for new work' }));
  await screen.findByText(/couldn't confirm that change/);
  act(() => session.update({ importText: 'Typed skill' }));
  act(() => session.signedOut());
  expect(await screen.findByText(/This may already be saved/)).toBeVisible();
  expect(session.getSnapshot()).toMatchObject({
    importText: 'Typed skill',
    pending: null,
  });
  expect(api.list).toHaveBeenCalledTimes(2);
  expect(api.execute).toHaveBeenCalledOnce();
});

it('redacts failures, rejects mismatched receipts, and aborts reads on disposal', async () => {
  let reject!: (reason: unknown) => void;
  const pending = new Promise<SkillPage>((_resolve, no) => {
    reject = no;
  });
  const api = io({
    list: vi.fn((_query, _source, _cursor, _filter, _sort, signal) => {
      signal.addEventListener('abort', () =>
        reject(new Error('private C:\\Users\\secret')),
      );
      return pending;
    }),
  });
  const session = createSkillsSettingsSession();
  render(<SkillsSettings session={session} io={api} />);
  expect(await screen.findByText('Loading saved skills')).toBeInTheDocument();
  act(() => session.dispose());
  expect((api.list as ReturnType<typeof vi.fn>).mock.calls[0][5].aborted).toBe(
    true,
  );
  expect(screen.queryByText(/private|Users\\secret/)).toBeNull();
  expect(screen.getByText('Sign in again to manage skills.')).toBeVisible();
});

it('gives a skill a Say to run phrase on its page, saved through the same review', async () => {
  const api = io({
    review: vi.fn(async (action, payload) => {
      if ((payload.value as string[])?.[0] === 'end voice')
        throw { code: 'say_to_run_end_voice' };
      return reviewed(action, payload);
    }),
  });
  render(
    <SkillsSettings
      integrationId="sample"
      session={createSkillsSettingsSession()}
      io={api}
    />,
  );
  const field = await screen.findByLabelText('Say to run');
  expect(
    screen.queryByRole('button', { name: 'Save Say to run' }),
  ).not.toBeInTheDocument();
  fireEvent.change(field, { target: { value: 'end voice' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Say to run' }));
  expect(
    await screen.findByText(
      'Talk keeps that phrase for End voice. Choose other words.',
    ),
  ).toBeVisible();
  fireEvent.change(field, { target: { value: 'plan my trip' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save Say to run' }));
  expect(await screen.findByText('Skill change saved.')).toBeVisible();
  expect(api.review).toHaveBeenLastCalledWith(
    'skill.preference',
    {
      revision: 'a'.repeat(64),
      name: 'sample',
      preference: 'say_to_run',
      value: ['plan my trip'],
    },
    expect.any(AbortSignal),
  );
});
