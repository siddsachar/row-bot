import { expect, it } from 'vitest';
import { nextLookWords, tradeOffWords, verdictWords, whyWords } from './words';

it('says tonight only for a look at night, and today or tomorrow in the day (FL10)', () => {
  const morning = new Date(2026, 10, 27, 9, 0);
  expect(
    nextLookWords(new Date(2026, 10, 28, 1, 0).toISOString(), morning),
  ).toMatch(/^Next look tonight at /);
  expect(
    nextLookWords(new Date(2026, 10, 27, 14, 0).toISOString(), morning),
  ).toMatch(/^Next look today at /);
  expect(
    nextLookWords(new Date(2026, 10, 28, 8, 0).toISOString(), morning),
  ).toMatch(/^Next look tomorrow at /);
  expect(
    nextLookWords(new Date(2026, 10, 29, 14, 0).toISOString(), morning),
  ).not.toMatch(/tonight|today|tomorrow/);
});

it('says tomorrow for tomorrow evening once tonight’s look has run, and tonight for the night ahead', () => {
  const evening = new Date(2026, 10, 28, 21, 39);
  // Tonight's look ran at 9:00 PM: the next one is tomorrow's 9:00 PM, not "tonight".
  expect(
    nextLookWords(new Date(2026, 10, 29, 21, 0).toISOString(), evening),
  ).toMatch(/^Next look tomorrow at /);
  expect(
    nextLookWords(new Date(2026, 10, 29, 1, 0).toISOString(), evening),
  ).toMatch(/^Next look tonight at /);
  const lateNight = new Date(2026, 10, 29, 0, 30);
  expect(
    nextLookWords(new Date(2026, 10, 29, 1, 0).toISOString(), lateNight),
  ).toMatch(/^Next look tonight at /);
  const afterLook = new Date(2026, 10, 29, 3, 0);
  expect(
    nextLookWords(new Date(2026, 10, 30, 1, 0).toISOString(), afterLook),
  ).toMatch(/^Next look tomorrow at /);
});

it('says the difference was in the tries when the table’s task counts tie', () => {
  const rows = [
    { label: 'Other it hadn’t seen', total: 1, without: 0, with_change: 0 },
    { label: 'Other tasks', total: 4, without: 4, with_change: 4 },
  ];
  const test = {
    verdict: 'worse' as const,
    rows,
    note: '',
  } as unknown as Parameters<typeof verdictWords>[0];
  expect(verdictWords(test)).toBe(
    'Worse on its own kind of work: as many tasks passed, but they passed less often over repeated tries. Not used.',
  );
  const counted = {
    ...test,
    rows: [{ ...rows[0], total: 3, without: 2, with_change: 1 }, rows[1]],
  } as unknown as Parameters<typeof verdictWords>[0];
  expect(verdictWords(counted)).toBe(
    'Worse on its own kind of work. Not used.',
  );
});

it('says plainly when a test was too small to tell, not that it found no difference (L-a)', () => {
  const test = {
    verdict: 'no_difference' as const,
    rows: [
      { label: 'Other it hadn’t seen', total: 5, without: 2, with_change: 2 },
      { label: 'Other tasks', total: 6, without: 4, with_change: 5 },
    ],
    note: '',
    small: true,
    too_small: true,
  } as unknown as Parameters<typeof verdictWords>[0];
  expect(verdictWords(test)).toBe(
    'Too small a test to tell: only 5 tasks like it that it hadn’t seen. Not used.',
  );
  expect(verdictWords({ ...test, verdict: 'worse' })).toBe(
    'Too small a test to tell: only 5 tasks like it that it hadn’t seen. Not used.',
  );
  expect(verdictWords({ ...test, too_small: false })).toBe(
    'No clear difference. Not used.',
  );
});

it('counts every correction in Why and says how many were kept back to test the change (L-a)', () => {
  const change = {
    kind: 'other' as const,
    why: {
      chats: 8,
      corrections: 8,
      held_back: 4,
      stops: 0,
      retries: 0,
      denials: 0,
      failures: 0,
      imported: 0,
    },
  } as unknown as Parameters<typeof whyWords>[0];
  expect(whyWords(change)).toBe(
    'In 8 chats, you corrected Row-Bot 8 times (4 kept back to test the change).',
  );
  expect(whyWords({ ...change, why: { ...change.why, held_back: 0 } })).toBe(
    'In 8 chats, you corrected Row-Bot 8 times.',
  );
});

it('says a trade-off with both scores and only the gains the comparison measured (L-10)', () => {
  const trade = {
    kind: 'document_lookups' as const,
    total: 24,
    new_passed: 15,
    new_counted: 24,
    main_passed: 24,
    main_counted: 24,
    new_seconds_per_task: 7.7,
    main_seconds_per_task: 26,
    main_local: true,
    gains: ['faster' as const],
  };
  expect(tradeOffWords(trade, 1)).toBe(
    'Your main model passed 24 of 24 document lookups; v1 passed 15. v1 is about 3× faster.',
  );
  expect(
    tradeOffWords(
      {
        ...trade,
        main_seconds_per_task: 12,
        new_counted: 23,
        main_local: false,
        gains: ['faster', 'on_this_computer'],
      },
      2,
    ),
  ).toBe(
    'Your main model passed 24 of 24 document lookups; v2 passed 15 of 23. v2 is about 1.6× faster and runs on this computer.',
  );
  expect(
    tradeOffWords(
      { ...trade, main_local: false, gains: ['on_this_computer'] },
      1,
    ),
  ).toBe(
    'Your main model passed 24 of 24 document lookups; v1 passed 15. v1 runs on this computer.',
  );
});
