import { expect, test } from './evidence';

// What a failed test leaves for CI to keep: its timeline places a page error
// after the request before it, and none of it may carry the run's
// credentials (no Playwright trace is kept for that reason).
test("a page error's evidence names the request before it, and carries no token, cookie or auth header", async ({
  page,
  context,
  evidence,
}) => {
  const token = process.env.ROW_BOT_BROWSER_CONTROL_TOKEN;
  if (!token) throw new Error('Use the isolated browser runner');
  await page.goto('/app-v2/');
  await expect(page.locator('.connection-status.connected')).toHaveText(
    'Connected',
  );
  const cookies = (await context.cookies())
    .map((cookie) => cookie.value)
    .filter((value) => value.length >= 8);
  expect(cookies.length, 'the signed-in session has a cookie').toBeGreaterThan(
    0,
  );
  // A request with the credentials in its address, then a page error that
  // names the token.
  await page.evaluate(
    async ({ token, cookies }) => {
      // The app's manifest needs no sign-in: the request is answered, with the
      // credentials in its address.
      await fetch(
        `/app-v2/app.webmanifest?probe=${token}&also=${cookies.join(',')}`,
      );
      setTimeout(() => {
        throw new Error(`Deliberate page error for ${token}`);
      });
    },
    { token, cookies },
  );
  await expect.poll(() => evidence.pageErrors.length).toBe(1);
  const [detail] = evidence.pageErrorDetails;
  // The app's own requests run alongside: whichever came last before it.
  const before = /^[A-Z]+ (\/\S*) \((\d+) ms\)$/.exec(detail.after ?? '');
  expect(before, 'the request before the error').not.toBeNull();
  expect(Number(before![2])).toBeLessThanOrEqual(detail.at);
  expect(
    evidence.network.some(
      (entry) => entry.path === before![1] && entry.at === Number(before![2]),
    ),
  ).toBe(true);
  expect(
    evidence.network.some(
      (entry) =>
        entry.path === '/app-v2/app.webmanifest' && entry.status === 200,
    ),
  ).toBe(true);
  expect(evidence.pageErrors[0]).toContain(
    'Deliberate page error for <fixture-control>',
  );
  const written = JSON.stringify(evidence);
  for (const secret of [token, ...cookies])
    expect(written.includes(secret), 'a credential in the evidence').toBe(
      false,
    );
  expect(written).not.toMatch(/bearer|authorization|x-fixture-token/i);
  // The error was this test's own: the check for unexplained ones stays.
  evidence.pageErrors.length = 0;
  evidence.pageErrorDetails.length = 0;
});
