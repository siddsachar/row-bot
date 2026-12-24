import { expect, it } from 'vitest';
import type { ApprovalView } from '../../api/types';
import { actionWords, answersInline } from './approval-inline';

const view = (parts: Partial<ApprovalView>) =>
  ({
    id: 'a',
    reason: 'Run shell command: npm test',
    ...parts,
  }) as ApprovalView;

it('answers a short yes or no outside the card, never what only the card shows', () => {
  expect(answersInline(view({}))).toBe(true);
  expect(answersInline(view({ reason: 'echo ' + 'a'.repeat(900) }))).toBe(
    false,
  );
  expect(answersInline(view({ actions: ['one', 'two'] }))).toBe(false);
  expect(
    answersInline(view({ sandbox: { name: 'Demo', hint: '', action: '' } })),
  ).toBe(false);
});

it('words a setting change as a change, and an action as the action', () => {
  const change = {
    label: 'Live voice',
    where: '',
    href: '',
    before: 'Marin',
    after: 'Cedar',
  };
  expect(actionWords(view({ setting_change: change }))).toBe(
    'Change Live voice?',
  );
  expect(
    actionWords(
      view({
        setting_change: {
          ...change,
          label: 'Dream Cycle',
          before: '',
          after: 'Run the Dream Cycle now',
          action: {
            verb: 'Run',
            doing: 'Running the Dream Cycle…',
            declined: "The Dream Cycle didn't run.",
          },
        },
      }),
    ),
  ).toBe('Run the Dream Cycle now?');
});
