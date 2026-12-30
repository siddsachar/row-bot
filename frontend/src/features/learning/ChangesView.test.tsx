import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { OverlayProvider } from '../../ui/overlays';
import LearningHome from './LearningHome';
import type { LearningView } from './learning-views';
import type { LearningIO } from './learning-state';
import {
  draftedChange,
  fakeIO,
  learningSnapshot,
  overnight,
  testedChange,
} from './test-data';

function show(io: LearningIO, view: LearningView = 'overview') {
  return render(
    <MemoryRouter>
      <OverlayProvider>
        <LearningHome
          io={io}
          view={view}
          onViewChange={vi.fn()}
          onOpenSettings={vi.fn()}
        />
      </OverlayProvider>
    </MemoryRouter>,
  );
}

const on = (overrides = {}) => learningSnapshot({ state: 'on', ...overrides });

it('a tested change waits in Needs you, and its review shows the test with and without it', () => {
  const io = fakeIO(on({ changes: [testedChange()] }));
  show(io);

  const needs = screen.getByRole('list', { name: 'Changes ready to review' });
  expect(
    within(needs).getByText('Pick documents by ID, not title'),
  ).toBeVisible();
  expect(within(needs).getByText('Lesson for document lookups')).toBeVisible();
  fireEvent.click(
    within(needs).getByRole('button', {
      name: 'Review Pick documents by ID, not title',
    }),
  );

  const sheet = screen.getByRole('dialog', {
    name: 'Pick documents by ID, not title',
  });
  const table = within(sheet).getByRole('table', {
    name: 'Tasks passed without and with this change',
  });
  expect(
    within(table).getByRole('rowheader', {
      name: 'Document lookups it hadn’t seen (12)',
    }),
  ).toBeVisible();
  expect(within(table).getAllByText('10 passed')).toHaveLength(2);
  expect(
    within(sheet).getByText(/Small test, so expect some variation\./),
  ).toBeVisible();
  expect(
    within(sheet).getByRole('button', { name: 'Use this change' }),
  ).toBeVisible();
  expect(within(sheet).getByRole('button', { name: 'Not now' })).toBeVisible();
});

it('Use this change says Now in use with Undo, and Undo takes it back out', async () => {
  const io = fakeIO(on({ changes: [testedChange()] }), {
    after: (action) =>
      action === 'use_change'
        ? { changes: [testedChange({ state: 'in_use', used_by: 'person' })] }
        : {},
  });
  io.run = vi.fn(async (action, fields = {}) => {
    const snapshot = learningSnapshot({
      ...io.snapshot,
      ...(action === 'use_change'
        ? { changes: [testedChange({ state: 'in_use', used_by: 'person' })] }
        : {}),
    });
    io.snapshot = snapshot;
    return {
      command_id: '00000000-0000-4000-8000-000000000000',
      status: 'completed' as const,
      summary: action === 'use_change' ? 'Now in use.' : 'Undone.',
      snapshot,
      signal_id: null,
      ...fields,
    };
  });
  show(io, 'changes');

  fireEvent.click(
    screen.getByRole('button', {
      name: 'Review Pick documents by ID, not title',
    }),
  );
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Use this change' }));
  });
  expect(io.run).toHaveBeenCalledWith('use_change', {
    change_id: 'proposal_ready',
  });
  expect(await screen.findByText('Now in use.')).toBeVisible();
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
  });
  expect(io.run).toHaveBeenCalledWith('undo_change', {
    change_id: 'proposal_ready',
  });
});

it('Edit marks a change edited, and its review asks to test again before use', async () => {
  const io = fakeIO(
    on({
      changes: [
        testedChange({
          state: 'edited',
          text: 'Choose by document ID and say which one you picked.',
        }),
      ],
    }),
  );
  show(io, 'changes');

  const list = screen.getByRole('list', { name: 'Changes being tested' });
  expect(within(list).getByText('Edited: test again')).toBeVisible();
  fireEvent.click(
    within(list).getByRole('button', {
      name: 'Review Pick documents by ID, not title',
    }),
  );
  const sheet = screen.getByRole('dialog', {
    name: 'Pick documents by ID, not title',
  });
  expect(
    within(sheet).getByText('Edited: test again before using.'),
  ).toBeVisible();
  expect(
    within(sheet).queryByRole('button', { name: 'Use this change' }),
  ).toBeNull();
  await act(async () => {
    fireEvent.click(within(sheet).getByRole('button', { name: 'Test again' }));
  });
  expect(io.run).toHaveBeenCalledWith('test_change', {
    change_id: 'proposal_ready',
  });
});

const skillEdit = (overrides = {}) =>
  testedChange({
    id: 'proposal_skill',
    change: 'skill',
    title: 'Read the newest rota',
    skill: 'Rota lookup',
    diff: '-1. Open the rota file.\n+1. Open the newest approved rota file.',
    ...overrides,
  });

it('Use of a skill edit whose skill changed since its test is refused with why', async () => {
  const io = fakeIO(on({ changes: [skillEdit()] }));
  io.run = vi.fn(async () => {
    throw { code: 'learning_skill_changed' };
  });
  show(io, 'changes');
  fireEvent.click(
    screen.getByRole('button', { name: 'Review Read the newest rota' }),
  );
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name: 'Use this change' }));
  });
  expect(
    await screen.findByText(
      'The skill changed after this was tested. Test again to try the change on what it says now.',
    ),
  ).toBeVisible();
});

it('a skill edit whose skill changed since its test waits to be tested again on what the skill says now', async () => {
  const io = fakeIO(
    on({ changes: [skillEdit({ state: 'edited', skill_changed: true })] }),
  );
  show(io, 'changes');

  const list = screen.getByRole('list', { name: 'Changes being tested' });
  expect(within(list).getByText('Skill changed: test again')).toBeVisible();
  fireEvent.click(
    within(list).getByRole('button', { name: 'Review Read the newest rota' }),
  );
  const sheet = screen.getByRole('dialog', { name: 'Read the newest rota' });
  expect(
    within(sheet).getByText(
      'The skill “Rota lookup” changed after this was tested. Test again to try the change on what it says now.',
    ),
  ).toBeVisible();
  expect(
    within(sheet).queryByRole('button', { name: 'Use this change' }),
  ).toBeNull();
  await act(async () => {
    fireEvent.click(within(sheet).getByRole('button', { name: 'Test again' }));
  });
  expect(io.run).toHaveBeenCalledWith('test_change', {
    change_id: 'proposal_skill',
  });
});

it('a skill edit in use whose skill changed after it went in offers no Undo, and its review says why', () => {
  const used = skillEdit({
    state: 'in_use',
    used_by: 'automatic',
    used_at: new Date(Date.now() - 3_600_000).toISOString(),
    skill_changed: true,
  });
  const io = fakeIO(
    on({
      changes: [used],
      overnight: overnight({ tested: 1, ready: 1, used: 1 }),
    }),
  );
  const view = show(io);
  expect(
    screen.getByText(/^Put “Read the newest rota” into use by itself/),
  ).toBeVisible();
  expect(
    screen.queryByRole('button', { name: 'Undo Read the newest rota' }),
  ).toBeNull();
  view.unmount();

  show(io, 'changes');
  const list = screen.getByRole('list', { name: 'Changes in use' });
  expect(
    within(list).queryByRole('button', { name: 'Undo Read the newest rota' }),
  ).toBeNull();
  fireEvent.click(
    within(list).getByRole('button', { name: 'Review Read the newest rota' }),
  );
  const sheet = screen.getByRole('dialog', { name: 'Read the newest rota' });
  expect(
    within(sheet).getByText(
      'The skill “Rota lookup” changed after this change went in, so Undo would remove those later changes too. Change the skill in Skills instead.',
    ),
  ).toBeVisible();
  expect(within(sheet).queryByRole('button', { name: 'Undo' })).toBeNull();
});

it('Edit opens the words to change and saves them as an edit', async () => {
  const io = fakeIO(on({ changes: [testedChange()] }));
  show(io, 'changes');
  fireEvent.click(
    screen.getByRole('button', {
      name: 'Review Pick documents by ID, not title',
    }),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
  const editor = screen.getByRole('dialog', { name: 'Edit lesson' });
  fireEvent.change(
    within(editor).getByRole('textbox', { name: 'The lesson' }),
    {
      target: { value: 'Choose by ID.' },
    },
  );
  await act(async () => {
    fireEvent.click(within(editor).getByRole('button', { name: 'Save' }));
  });
  expect(io.run).toHaveBeenCalledWith('edit_change', {
    change_id: 'proposal_ready',
    text: 'Choose by ID.',
  });
});

it('Don’t suggest this again is in the … menu, beside Experiment details', async () => {
  const user = userEvent.setup();
  const io = fakeIO(on({ changes: [testedChange()] }));
  show(io, 'changes');
  await user.click(
    screen.getByRole('button', {
      name: 'Review Pick documents by ID, not title',
    }),
  );
  const sheet = screen.getByRole('dialog', {
    name: 'Pick documents by ID, not title',
  });
  await user.click(
    within(sheet).getByRole('button', { name: 'More for this change' }),
  );
  await user.click(
    await screen.findByRole('menuitem', { name: 'Experiment details' }),
  );
  expect(
    within(sheet).getByText(/\+25 points \(95% interval 8\.3 to 41\.7\)/),
  ).toBeVisible();
  await user.click(
    within(sheet).getByRole('button', { name: 'More for this change' }),
  );
  await user.click(
    await screen.findByRole('menuitem', { name: 'Don’t suggest this again' }),
  );
  expect(io.run).toHaveBeenCalledWith('dont_suggest_change', {
    change_id: 'proposal_ready',
  });
});

it('In use rows have Undo; one used by itself says so, and Overnight lists it with Undo', async () => {
  const used = testedChange({
    state: 'in_use',
    used_by: 'automatic',
    used_at: new Date(Date.now() - 3_600_000).toISOString(),
  });
  const io = fakeIO(
    on({
      changes: [used],
      overnight: overnight({ tested: 3, ready: 1, not_better: 2, used: 1 }),
    }),
  );
  const view = show(io);

  expect(
    screen.getByText('Tested 3 ideas: 1 ready, 2 not better'),
  ).toBeVisible();
  expect(
    screen.getByText(
      /^Put “Pick documents by ID, not title” into use by itself/,
    ),
  ).toBeVisible();
  view.unmount();

  show(io, 'changes');
  const list = screen.getByRole('list', { name: 'Changes in use' });
  expect(within(list).getByText('In use · by itself')).toBeVisible();
  await act(async () => {
    fireEvent.click(
      within(list).getByRole('button', {
        name: 'Undo Pick documents by ID, not title',
      }),
    );
  });
  expect(io.run).toHaveBeenCalledWith('undo_change', {
    change_id: 'proposal_ready',
  });
});

it('a change that wasn’t better is listed under Not used with why', () => {
  show(
    fakeIO(
      on({
        changes: [
          testedChange({
            state: 'not_used',
            not_used: 'not_better',
            test: {
              ...testedChange().test!,
              verdict: 'no_difference',
            },
          }),
          draftedChange({
            id: 'p_down',
            state: 'not_used',
            not_used: 'turned_down',
          }),
        ],
      }),
    ),
    'changes',
  );
  fireEvent.click(screen.getByRole('radio', { name: 'Not used' }));
  const list = screen.getByRole('list', { name: 'Changes not used' });
  expect(within(list).getByText('Not better')).toBeVisible();
  expect(within(list).getByText('Turned down')).toBeVisible();
});

it('a gain on a test too small to tell waits under Testing with its table, never Ready, and offers Test now', () => {
  const io = fakeIO(
    on({
      changes: [
        testedChange({
          id: 'p_gain',
          title: 'Use the status card format',
          state: 'waiting_to_test',
          test: {
            verdict: 'too_few',
            rows: [
              {
                label: 'Other it hadn’t seen',
                total: 3,
                without: 0,
                with_change: 3,
              },
            ],
            note: 'Testing used 90K tokens · Small test, so expect some variation.',
            small: true,
            too_small: true,
          },
        }),
      ],
    }),
  );
  show(io, 'changes');

  expect(screen.getByRole('radio', { name: 'Testing' })).toBeChecked();
  expect(
    within(
      screen.getByRole('list', { name: 'Changes being tested' }),
    ).getByText('Too small a test to tell'),
  ).toBeVisible();
  fireEvent.click(
    screen.getByRole('button', { name: 'Review Use the status card format' }),
  );
  const sheet = screen.getByRole('dialog', {
    name: 'Use the status card format',
  });
  expect(
    within(sheet).getByText(
      'Too small a test to tell: only 3 tasks like it that it hadn’t seen. Not used yet: it’s tested again as you do more work like it. Testing used 90K tokens.',
    ),
  ).toBeVisible();
  expect(
    within(sheet).queryByRole('button', { name: 'Use this change' }),
  ).toBeNull();
  fireEvent.click(within(sheet).getByRole('button', { name: 'Test now' }));
  expect(io.run).toHaveBeenCalledWith('test_change', { change_id: 'p_gain' });
});

it.each([
  [
    0,
    'Needs more chats like this to test again. New ones count after the next quiet hours.',
    true,
  ],
  [1, 'Tests again with 1 new chat like it.', false],
  [2, 'Tests again with 2 new chats like it.', false],
])(
  'with %i new chats like it since a test too small to tell, Test now says so',
  (fresh, reason, disabled) => {
    const io = fakeIO(
      on({
        changes: [
          testedChange({
            id: 'p_gain',
            title: 'Use the status card format',
            state: 'waiting_to_test',
            new_chats: fresh,
            test: {
              verdict: 'too_few',
              rows: [
                {
                  label: 'Other it hadn’t seen',
                  total: 3,
                  without: 0,
                  with_change: 3,
                },
              ],
              note: '',
              small: true,
              too_small: true,
            },
          }),
        ],
      }),
    );
    show(io, 'changes');
    fireEvent.click(
      screen.getByRole('button', { name: 'Review Use the status card format' }),
    );
    const sheet = screen.getByRole('dialog', {
      name: 'Use the status card format',
    });

    const test = within(sheet).getByRole('button', { name: 'Test now' });
    expect(within(sheet).getByText(reason)).toBeVisible();
    expect(test).toHaveAccessibleDescription(reason);
    fireEvent.click(test);
    if (disabled) {
      expect(test).toBeDisabled();
      expect(io.run).not.toHaveBeenCalled();
    } else {
      expect(io.run).toHaveBeenCalledWith('test_change', {
        change_id: 'p_gain',
      });
    }
  },
);

it('a lesson Row-Bot saved for itself says it waits for you, not that it drew on a tool or web page', () => {
  show(
    fakeIO(
      on({
        changes: [
          draftedChange({
            id: 'p_saved',
            title: 'Wait for the login form',
            agent_saved: true,
            never_automatic: true,
          }),
        ],
      }),
    ),
    'changes',
  );
  fireEvent.click(
    screen.getByRole('button', { name: 'Review Wait for the login form' }),
  );
  const sheet = screen.getByRole('dialog', { name: 'Wait for the login form' });
  expect(
    within(sheet).getByText(
      'Row-Bot saved this lesson for itself during a chat. Nothing had tested it. It’s never used by itself: you decide.',
    ),
  ).toBeVisible();
  expect(within(sheet).queryByText(/tool or web page/)).toBeNull();
});

it('a test too small to tell doesn’t also say it was a small test; one that could tell still does', () => {
  const test = {
    verdict: 'no_difference' as const,
    rows: [
      { label: 'Other it hadn’t seen', total: 5, without: 2, with_change: 2 },
      { label: 'Other tasks', total: 6, without: 4, with_change: 5 },
    ],
    note: 'Testing used 1.6M tokens · Small test, so expect some variation. 2 tasks from the same chats weren’t run: Learning can’t check long written answers yet.',
    small: true,
    too_small: true,
  };
  const notUsed = (id: string, title: string, too_small: boolean) =>
    testedChange({
      id,
      title,
      state: 'not_used',
      not_used: 'not_better',
      test: { ...test, too_small },
    });
  show(
    fakeIO(
      on({
        changes: [
          notUsed('p_small', 'Use the status card format', true),
          notUsed('p_same', 'Name the file first', false),
        ],
      }),
    ),
    'changes',
  );
  fireEvent.click(screen.getByRole('radio', { name: 'Not used' }));

  fireEvent.click(
    screen.getByRole('button', { name: 'Review Use the status card format' }),
  );
  let sheet = screen.getByRole('dialog', {
    name: 'Use the status card format',
  });
  expect(
    within(sheet).getByText(
      'Too small a test to tell: only 5 tasks like it that it hadn’t seen. Not used. Testing used 1.6M tokens. 2 tasks from the same chats weren’t run: Learning can’t check long written answers yet.',
    ),
  ).toBeVisible();
  expect(within(sheet).queryByText(/expect some variation/)).toBeNull();
  fireEvent.click(within(sheet).getByRole('button', { name: 'Close review' }));

  fireEvent.click(
    screen.getByRole('button', { name: 'Review Name the file first' }),
  );
  sheet = screen.getByRole('dialog', { name: 'Name the file first' });
  expect(
    within(sheet).getByText(
      /^No clear difference\. Not used\. Testing used 1\.6M tokens · Small test, so expect some variation\./,
    ),
  ).toBeVisible();
});

it('Overview shows the test running now, in tasks done', () => {
  show(
    fakeIO(
      on({
        changes: [draftedChange({ state: 'testing' })],
        testing_now: {
          change_id: 'proposal_1',
          title: 'Use the current policy',
          done: 9,
          total: 24,
        },
      }),
    ),
  );
  expect(
    screen.getByText('Testing “Use the current policy” on 24 tasks · 9 done'),
  ).toBeVisible();
  expect(
    screen.getByRole('progressbar', {
      name: 'Testing “Use the current policy”',
    }),
  ).toBeVisible();
});

it('Lessons: one in use says how often it was used and can be turned off; a saved one can be tested', async () => {
  const io = fakeIO(on());
  io.lessons = vi.fn(async () => ({
    total: 2,
    items: [
      {
        id: 'proposal_9',
        title: 'Pick documents by ID',
        text: 'When two documents share a title, choose by ID.',
        origin: 'learning' as const,
        status: 'in_use' as const,
        kind: 'document_lookups' as const,
        used: 3,
        change_id: 'proposal_9',
        updated_at: '',
      },
      {
        id: 'mem_2',
        title: 'Shell: pip needs --user on macOS',
        text: '',
        origin: 'agent_saved' as const,
        status: 'not_tested' as const,
        kind: null,
        used: 0,
        change_id: '',
        updated_at: '',
      },
    ],
  }));
  show(io, 'lessons');
  const list = await screen.findByRole('list', { name: 'Lessons' });
  expect(within(list).getByText('In use')).toBeVisible();
  expect(
    within(list).getByText('Document lookups · used 3 times this month'),
  ).toBeVisible();
  expect(within(list).getByText('Not tested')).toBeVisible();
  await act(async () => {
    fireEvent.click(
      within(list).getByRole('button', {
        name: 'Test Shell: pip needs --user on macOS',
      }),
    );
  });
  expect(io.run).toHaveBeenCalledWith('test_lesson', { change_id: 'mem_2' });
  const user = userEvent.setup();
  await user.click(
    within(list).getByRole('button', { name: 'More for Pick documents by ID' }),
  );
  await user.click(await screen.findByRole('menuitem', { name: 'Turn off' }));
  expect(io.run).toHaveBeenCalledWith('undo_change', {
    change_id: 'proposal_9',
  });
});

const offLesson = (turn_on: 'yes' | 'source_gone') => ({
  id: 'proposal_9',
  title: 'Pick documents by ID',
  text: 'When two documents share a title, choose by ID.',
  origin: 'learning' as const,
  status: 'off' as const,
  kind: 'document_lookups' as const,
  used: 0,
  change_id: 'proposal_9',
  turn_on,
  updated_at: '',
});

it('Lessons: one turned off can be turned on again', async () => {
  const io = fakeIO(on());
  io.lessons = vi.fn(async () => ({ total: 1, items: [offLesson('yes')] }));
  show(io, 'lessons');
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole('button', {
      name: 'More for Pick documents by ID',
    }),
  );
  await user.click(
    await screen.findByRole('menuitem', { name: 'Turn on again' }),
  );
  expect(io.run).toHaveBeenCalledWith('turn_on_change', {
    change_id: 'proposal_9',
  });
});

it('Lessons: one whose chats are gone says why it stays off, and only offers Delete', async () => {
  const io = fakeIO(on());
  io.lessons = vi.fn(async () => ({
    total: 1,
    items: [offLesson('source_gone')],
  }));
  show(io, 'lessons');
  expect(
    await screen.findByText(
      'Document lookups · what it was learned from is gone, so it stays off',
    ),
  ).toBeVisible();
  const user = userEvent.setup();
  await user.click(
    screen.getByRole('button', { name: 'More for Pick documents by ID' }),
  );
  expect(await screen.findByRole('menuitem', { name: 'Delete' })).toBeVisible();
  expect(screen.queryByRole('menuitem', { name: 'Turn on again' })).toBeNull();
});

it.each([true, false])(
  'the review of a change that was undone offers Turn on again only when it can (%s)',
  async (can_turn_on) => {
    const io = fakeIO(
      on({
        changes: [
          testedChange({ state: 'not_used', not_used: 'undone', can_turn_on }),
        ],
      }),
    );
    show(io, 'changes');
    const user = userEvent.setup();
    await user.click(screen.getByRole('radio', { name: 'Not used' }));
    await user.click(
      screen.getByRole('button', {
        name: 'Review Pick documents by ID, not title',
      }),
    );
    const again = screen.queryByRole('button', { name: 'Turn on again' });
    if (!can_turn_on) {
      expect(again).toBeNull();
      return;
    }
    await user.click(again!);
    expect(io.run).toHaveBeenCalledWith('turn_on_change', {
      change_id: 'proposal_ready',
    });
  },
);

it('Lessons: one whose memory was removed elsewhere says so and offers no Turn off', async () => {
  const io = fakeIO(on());
  io.lessons = vi.fn(async () => ({
    total: 1,
    items: [
      {
        id: 'proposal_9',
        title: 'Pick documents by ID',
        text: 'When two documents share a title, choose by ID.',
        origin: 'learning' as const,
        status: 'removed' as const,
        kind: 'document_lookups' as const,
        used: 0,
        change_id: 'proposal_9',
        updated_at: '',
      },
    ],
  }));
  show(io, 'lessons');
  const list = await screen.findByRole('list', { name: 'Lessons' });
  expect(within(list).getByText('Memory removed')).toBeVisible();
  expect(
    within(list).getByText(
      'Document lookups · its memory was removed, so Row-Bot doesn’t use it',
    ),
  ).toBeVisible();
  const user = userEvent.setup();
  await user.click(
    within(list).getByRole('button', { name: 'More for Pick documents by ID' }),
  );
  expect(await screen.findByRole('menuitem', { name: 'Delete' })).toBeVisible();
  expect(screen.queryByRole('menuitem', { name: 'Turn off' })).toBeNull();
});
