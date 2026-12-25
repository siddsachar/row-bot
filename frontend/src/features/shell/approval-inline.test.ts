import { expect, it } from 'vitest';
import type { ApprovalView } from '../../api/types';
import {
  actionWords,
  answeredWords,
  answersInline,
  answerWords,
} from './approval-inline';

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

it('names a download card’s buttons by what they do, and every other card’s Approve and Deny', () => {
  expect(answerWords(view({ approve_verb: 'Download' }))).toEqual({
    approve: 'Download',
    reject: 'Not now',
  });
  expect(answerWords(view({}))).toEqual({ approve: 'Approve', reject: 'Deny' });
  expect(answeredWords(view({ approve_verb: 'Download' }), 'approve')).toBe(
    'Downloading…',
  );
  expect(answeredWords(view({ approve_verb: 'Install' }), 'reject')).toBe(
    'Not installed.',
  );
  expect(answeredWords(view({}), 'reject')).toBe('Denied.');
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
