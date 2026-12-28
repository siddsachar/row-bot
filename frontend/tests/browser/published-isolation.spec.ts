import { expect, screenshot, test } from './evidence';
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

/*
 * An exported design with screens works as it does in Designer: a press goes
 * to the linked screen, a part that waits for a press shows, and a screen no
 * link leads to is in the Screens menu. An app mockup does so in its phone.
 */
for (const mode of ['landing', 'app_mockup'] as const) {
  test(`linked screens work in an exported ${mode === 'landing' ? 'page' : 'app mockup'}`, async ({
    page,
  }, testInfo) => {
    const made = await page.request.post(
      `/__published_fixture/screens/${mode}`,
      { headers: fixtureHeaders() },
    );
    expect(made.ok(), await made.text()).toBe(true);
    await page.goto(((await made.json()) as { path: string }).path);

    const screens =
      mode === 'landing'
        ? page.locator('body')
        : page.frameLocator('iframe').locator('body');
    const heading = (name: string) => screens.getByRole('heading', { name });
    await expect(heading('Home')).toBeVisible();
    await expect(heading('Plans')).toBeHidden();

    await expect(screens.getByText('Your cart is empty')).toBeHidden();
    await screens.getByRole('button', { name: 'Cart' }).click();
    await expect(screens.getByText('Your cart is empty')).toBeVisible();

    await screens.getByRole('button', { name: 'See plans' }).click();
    await expect(heading('Plans')).toBeVisible();
    await expect(heading('Home')).toBeHidden();
    await screens.getByRole('button', { name: 'Back' }).click();
    await expect(heading('Home')).toBeVisible();

    await screens.getByText('Screens', { exact: true }).click();
    await screenshot(page, testInfo, `exported-screens-${mode}`);
    await screens.getByRole('button', { name: 'Contact' }).click();
    await expect(screens.getByText('Write to us')).toBeVisible();

    // On a phone the whole width is there: nothing is cut off at the left.
    await page.setViewportSize({ width: 390, height: 844 });
    if (mode === 'app_mockup') {
      const phone = (await page.locator('iframe').boundingBox())!;
      expect(phone.x).toBeGreaterThanOrEqual(0);
      expect(phone.x + phone.width).toBeLessThanOrEqual(390);
    }
    await expect(screens.getByText('Write to us')).toBeInViewport();
    await screenshot(page, testInfo, `exported-screens-${mode}-phone`);
  });
}
