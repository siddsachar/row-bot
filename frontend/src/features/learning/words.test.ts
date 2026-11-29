import { expect, it } from 'vitest';
import { nextLookWords, verdictWords } from './words';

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
