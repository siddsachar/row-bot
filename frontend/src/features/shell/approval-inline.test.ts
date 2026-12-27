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
  // The other ways the server says there is more, also in the middle of the text.
  for (const reason of [
    'Body:\nDear all… (1,234 characters in all)\nCc: ana@example.com',
    'It says: "aaa… (cut here: 9,000 characters in all)". It can\'t be unsent.',
    'Dear all,\nthe plan is…',
    'Dear all, the plan is...',
    'Title: Plan\nAlso sent: Body, Cc',
  ])
    expect(answersInline(view({ reason })), reason).toBe(false);
  expect(answersInline(view({ reason: 'Wait… then send it.' }))).toBe(true);
  // A setting of spaces only has nothing to name, and is not a reason to look for ever.
  expect(
    approvalSays(
      view({
        reason: 'Run it.',
        safe_argument_summary: '{"command":"   "}',
      }),
    ),
  ).toContain('Run it.');
  // Also a question or a setting that the server had to cut.
  const cut = 'aaa… (cut here: 300 characters in all)';
  for (const words of [
    { question: `Edit ${cut}` },
    {
      setting_change: {
        label: 'x',
        where: '',
        href: '',
        before: cut,
        after: 'y',
      },
    },
    {
      setting_change: {
        label: 'x',
        where: '',
        href: '',
        before: '',
        after: cut,
      },
    },
  ])
    expect(answersInline(view(words)), JSON.stringify(words)).toBe(false);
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
        setting_change: { ...change, label: "This chat's approval level" },
      }),
    ),
  ).toBe("Change this chat's approval level?");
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
  // Only as words of their own: a part of another word doesn't name it.
  for (const [reason, name] of [
    ['Confirm the change in the latest draft', 'test'],
    ['Delete notes.txt.bak', 'notes.txt'],
    ['Delete old/notes.txt', 'notes.txt'],
    ['Delete test-results', 'test'],
  ])
    expect(
      approvalSays(
        view({ reason, safe_argument_summary: JSON.stringify({ name }) }),
      ),
    ).toBe(`${reason}\n${name}`);
  for (const reason of [
    'Delete "notes.txt".',
    'Delete notes.txt?',
    'File: notes.txt, for good',
  ])
    expect(
      approvalSays(
        view({ reason, safe_argument_summary: '{"path":"notes.txt"}' }),
      ),
    ).toBe(reason);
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
