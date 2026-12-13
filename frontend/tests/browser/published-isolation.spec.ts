import { expect, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';

/*
 * A published Designer deck is generated HTML with script, served from
 * Row-Bot's own origin. It runs sandboxed in an opaque origin: opened from a
 * Row-Bot window, it can't script that window (press Approve there, say) or
 * read the origin's storage. The probe page tries both and says what it reached.
 */
test("a published page can't reach the Row-Bot window that opened it", async ({
  page,
}) => {
  const seeded = await page.request.post('/__published_fixture/probe', {
    headers: fixtureHeaders(),
  });
  expect(seeded.ok(), await seeded.text()).toBe(true);
  const { path } = (await seeded.json()) as { path: string };

  await page.goto('/app-v2/');
  const [probe] = await Promise.all([
    page.waitForEvent('popup'),
    page.evaluate((url) => {
      window.open(url, '_blank');
    }, path),
  ]);
  await expect(probe).toHaveTitle(/^probe:/);
  const reached = JSON.parse((await probe.title()).slice('probe:'.length));
  expect(reached).toEqual({
    origin: 'null',
    opener: 'blocked',
    storage: 'blocked',
  });
  await probe.close();
});
