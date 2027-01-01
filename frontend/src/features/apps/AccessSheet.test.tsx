import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import type { PlanAccess } from '../../api/types';
import AccessSheet from './AccessSheet';

const access: PlanAccess = {
  preset: 'read_only',
  tools_digest: 'd'.repeat(64),
  limited: true,
  note: 'Atlassian was asked for read access only.',
  tools: [
    {
      name: 'createJiraIssue',
      title: 'Create Jira issue',
      description: '',
      effect: 'mutation',
      state: 'off',
      beyond_sign_in: true,
      always_asks: false,
      view: false,
      view_only: false,
    },
  ],
};

function sheet(change: boolean) {
  const onAllow = vi.fn();
  render(
    <AccessSheet
      open
      name="Atlassian"
      access={access}
      change={change}
      busy={false}
      onAllow={onAllow}
      onCancel={vi.fn()}
    />,
  );
  return onAllow;
}

it('keeps a sign-in made to look things up reading while connecting, without asking again', () => {
  const onAllow = sheet(false);
  // Chosen when connecting: no second question, and nothing that makes changes can be picked.
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.getByText(/looks things up only, as you chose/)).toBeVisible();
  expect(screen.getByText(/asked for read access only/)).toBeVisible();
  expect(screen.getByRole('option', { name: 'Needs approval' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Allow' }));
  expect(onAllow).toHaveBeenCalledWith(
    expect.objectContaining({ preset: 'read_only' }),
  );
});

it('asks nothing of an app that only looks things up', () => {
  render(
    <AccessSheet
      open
      name="Context7"
      access={{
        ...access,
        preset: 'ask',
        limited: false,
        note: '',
        tools: [
          {
            ...access.tools[0],
            name: 'resolve',
            title: 'Resolve library',
            effect: 'read_only',
            state: 'use',
          },
        ],
      }}
      change={false}
      busy={false}
      onAllow={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.getByText(/only looks things up/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Allow' })).toBeEnabled();
});

it('lets its Access allow changes later, which signs in once more', () => {
  sheet(true);
  expect(
    screen.getByRole('radio', { name: /^Ask before changes/ }),
  ).toBeEnabled();
});

it('says a custom choice is custom, so picking Ask before changes allows changes', () => {
  const speech = {
    ...access.tools[0],
    name: 'text_to_speech',
    title: 'Text to speech',
    state: 'ask' as const,
    beyond_sign_in: false,
  };
  const agent = {
    ...access.tools[0],
    name: 'create_agent',
    title: 'Create agent',
    state: 'off' as const,
  };
  const onAllow = vi.fn();
  render(
    <AccessSheet
      open
      name="Voice Lab"
      access={{ ...access, preset: 'custom', tools: [speech, agent] }}
      change
      busy={false}
      onAllow={onAllow}
      onCancel={vi.fn()}
    />,
  );
  const save = () => {
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    return onAllow.mock.lastCall![0];
  };
  const custom = { text_to_speech: 'ask', create_agent: 'off' };
  expect(screen.getByRole('radio', { name: /^Custom/ })).toBeChecked();
  // Nothing changed, nothing more to sign in for.
  expect(save()).toMatchObject({ preset: 'read_only', overrides: custom });
  fireEvent.click(screen.getByRole('radio', { name: /^Ask before changes/ }));
  expect(save()).toMatchObject({ preset: 'ask', overrides: {} });
  fireEvent.click(screen.getByRole('radio', { name: /^Custom/ }));
  expect(save()).toMatchObject({ overrides: custom });
});

it('shows a change that uses credits as one that asks the first time in each chat in Full access', () => {
  const paid = {
    ...access.tools[0],
    name: 'create_voice',
    title: 'Create voice',
    effect: 'mutation' as const,
    state: 'first' as const,
    always_asks: false,
    uses_credits: true,
  };
  render(
    <AccessSheet
      open
      name="Voice Lab"
      access={{ ...access, preset: 'custom', limited: false, tools: [paid] }}
      change
      busy={false}
      onAllow={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  const choice = screen.getByRole('combobox', {
    name: 'What Create voice may do',
    hidden: true,
  });
  expect(choice).toHaveDisplayValue('Ask the first time in each chat');
  expect(screen.getByText('Makes changes, uses credits')).toBeInTheDocument();
});

it('groups tools that use credits, and lets one the sign-in allowed ask the first time in each chat', () => {
  const speech = {
    ...access.tools[0],
    name: 'text_to_speech',
    title: 'Text to speech',
    effect: 'spends' as const,
    state: 'ask' as const,
    beyond_sign_in: false,
  };
  render(
    <AccessSheet
      open
      name="Voice Lab"
      access={{ ...access, tools: [...access.tools, speech] }}
      change={false}
      busy={false}
      onAllow={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  expect(screen.getAllByText('Uses credits')[0]).toBeVisible();
  expect(screen.getByText(/You allowed it to use your credits/)).toBeVisible();
  // So it never says that looking things up is all it does.
  expect(screen.getByText(/^It looks things up, as you chose/)).toBeVisible();
  const choice = screen.getByRole('combobox', {
    name: 'What Text to speech may do',
    hidden: true,
  });
  // What the sign-in covers can be picked; a change it doesn't cover still can't.
  expect(
    within(choice).getByRole('option', {
      name: 'Ask the first time in each chat',
      hidden: true,
    }),
  ).toBeEnabled();
  expect(
    screen.getByRole('option', { name: 'Needs approval', hidden: true }),
  ).toBeDisabled();
});

const kept: PlanAccess = {
  ...access,
  limited: false,
  note: '',
  keeps:
    'Keeps the access you gave it: Full access. New or changed: Archive page. Changes need approval.',
  tools: [
    {
      ...access.tools[0]!,
      name: 'archive',
      title: 'Archive page',
      state: 'ask',
      beyond_sign_in: false,
    },
    {
      ...access.tools[0]!,
      name: 'comment',
      title: 'Add comment',
      state: 'use',
      beyond_sign_in: false,
    },
  ],
};

it('says what an app keeps, shows what each action does now, and sends only what was changed', () => {
  const onAllow = vi.fn();
  render(
    <AccessSheet
      open
      name="Notion"
      access={kept}
      change={false}
      chosen
      busy={false}
      onAllow={onAllow}
      onCancel={vi.fn()}
    />,
  );
  expect(screen.getByText(kept.keeps!)).toBeVisible();
  expect(screen.queryByRole('radio')).toBeNull();
  expect(screen.queryByText(/as you chose/)).toBeNull();
  const [archive, comment] = screen.getAllByRole('combobox', { hidden: true });
  expect(archive).toHaveDisplayValue('Needs approval');
  expect(comment).toHaveDisplayValue('Use without asking');
  fireEvent.change(comment!, { target: { value: 'off' } });
  fireEvent.click(screen.getByRole('button', { name: 'Allow' }));
  expect(onAllow).toHaveBeenCalledWith({
    overrides: { comment: 'off' },
    tools_digest: kept.tools_digest,
  });
});

it('never says less than the actions may do', () => {
  render(
    <AccessSheet
      open
      name="Notion"
      access={{ ...kept, keeps: undefined, preset: 'read_only' }}
      change={false}
      chosen
      busy={false}
      onAllow={vi.fn()}
      onCancel={vi.fn()}
    />,
  );
  expect(screen.queryByText(/looks things up/)).toBeNull();
  expect(screen.getByText(/make changes without asking/)).toBeVisible();
});
