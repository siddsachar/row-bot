import { expect, it } from 'vitest';
import type { ApprovalView } from '../../api/types';
import {
  actionWords,
  answeredWords,
  answersInline,
  approvalSays,
  answerWords,
} from './approval-inline';

const view = (parts: Partial<ApprovalView>) =>
  ({
    id: 'a',
    reason: 'Run shell command: npm test',
    ...parts,
  }) as ApprovalView;

it('answers a yes or no outside the card, never what only the card shows', () => {
  expect(answersInline(view({}))).toBe(true);
  // How long it is isn't what counts: whether it shows whole is (approvalSays, useWholeText).
  expect(answersInline(view({ reason: 'echo ' + 'a'.repeat(900) }))).toBe(true);
  expect(
    answersInline(
      view({ reason: 'echo aaa… (cut here: 20,000 characters in all)' }),
    ),
  ).toBe(false);
  for (const more of [
    { memory_text: 'Ana likes trams' },
    { changed: true },
    { app_only: true },
    { sandbox_keep: {} },
    { x_post: {} },
    { price: {} },
    { payment: {} },
    { questions: [{}] },
    { setup: { kind: 'folder' } },
  ] as unknown as Partial<ApprovalView>[])
    expect(answersInline(view(more)), JSON.stringify(more)).toBe(false);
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

it('says everything the card says, so nothing is approved unseen', () => {
  expect(approvalSays(view({}))).toBe('Run shell command: npm test');
  // What the reason already names isn't said twice; what it leaves out is.
  expect(
    approvalSays(view({ safe_argument_summary: '{"command":"npm test"}' })),
  ).toBe('Run shell command: npm test');
  const path = `/srv/${'reports/'.repeat(40)}q3.txt`;
  expect(
    approvalSays(
      view({
        reason: 'Delete a file',
        safe_argument_summary: JSON.stringify({ path }),
      }),
    ),
  ).toBe(`Delete a file\n${path}`);
  expect(
    approvalSays(
      view({ folder: 'garden-site', reviewer_reason: 'It deletes files.' }),
    ),
  ).toBe(
    'Run shell command: npm test\nRuns in garden-site\nThe reviewer asked you: It deletes files.',
  );
  expect(
    approvalSays(
      view({
        question: 'Send this message?',
        reason: 'To: ana@example.com\nSubject: Saturday',
        app: { id: 'mail', name: 'Demo Mail', tool: 'Send message' } as never,
      }),
    ),
  ).toBe('To: ana@example.com\nSubject: Saturday\nDemo Mail');
  expect(
    approvalSays(
      view({
        reason: 'Change a setting',
        setting_change: {
          label: 'Live voice',
          where: '',
          href: '',
          before: 'Marin',
          after: 'Cedar',
        },
      }),
    ),
  ).toBe('Marin → Cedar');
  expect(approvalSays(view({ risk_class: 'high' }))).toBe(
    'Run shell command: npm test\nHigh risk',
  );
  // The question alone, when that is all there is.
  expect(approvalSays(view({ question: 'Go on?', reason: 'Go on?' }))).toBe('');
});
