import { expect, it } from 'vitest';
import type { ApprovalView } from '../../api/types';
import { answersInline } from './approval-inline';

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
