import { expect, test } from './evidence';
import { asPairedPhone, onPhone, PHONES } from './phone-helpers';
import { fixtureHeaders } from './surface-helpers';

// The phone's memory graph (5.6 E2), a performance budget: a quiet local
// machine only (run_test_matrix.py browser-budgets). 300 saved memories, of
// which the graph draws its first 150, on a processor slowed four times to
// stand in for a mid-range phone.

test.beforeEach(({ browserName }) => {
  test.skip(browserName !== 'chromium', "Chromium's own processor throttling");
  test.skip(
    !test.info().project.name.endsWith('-desktop'),
    'It sets its own phone size',
  );
});

test.describe('phone 390', () => {
  onPhone(PHONES[1]);

  test('the phone’s graph stays smooth while it is dragged', async ({
    page,
  }) => {
    const seed = (state: 'seeded' | 'removed') =>
      page.request.post(`/__phone_e2_fixture/graph/${state}`, {
        headers: fixtureHeaders(),
      });
    expect((await seed('seeded')).ok()).toBe(true);
    try {
      await asPairedPhone(page);
      await page.goto('/app-v2/?tab=knowledge');
      await page.getByRole('button', { name: 'Show as a graph' }).click();
      const graph = page.locator('.knowledge-network-shell');
      const noWebgl = page.getByText('This phone can’t draw the graph');
      await expect(
        graph.and(page.locator('[data-layout="settled"]')).or(noWebgl),
      ).toBeVisible({ timeout: 20_000 });
      test.skip(await noWebgl.isVisible(), 'No WebGL in this browser');
      const cdp = await page.context().newCDPSession(page);
      await cdp.send('Emulation.setCPUThrottlingRate', { rate: 4 });
      const box = (await graph.boundingBox())!;
      const middle = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
      const frames = page.evaluate(
        () =>
          new Promise<number[]>((resolve) => {
            const gaps: number[] = [];
            let last = performance.now();
            const began = last;
            const tick = (now: number) => {
              gaps.push(now - last);
              last = now;
              if (now - began < 3000) requestAnimationFrame(tick);
              else resolve(gaps);
            };
            requestAnimationFrame(tick);
          }),
      );
      await page.mouse.move(middle.x, middle.y);
      await page.mouse.down();
      for (let step = 0; step < 90; step += 1) {
        await page.mouse.move(
          middle.x + Math.sin(step / 8) * 90,
          middle.y + Math.cos(step / 8) * 90,
        );
        await page.waitForTimeout(16);
      }
      await page.mouse.up();
      const gaps = (await frames).sort((left, right) => left - right);
      const slow = gaps[Math.floor(gaps.length * 0.95)];
      console.log(
        `phone graph dragged: ${gaps.length} frames in 3 s, 95% within ${slow.toFixed(1)} ms`,
      );
      // 30 frames a second or better for 19 frames of 20.
      expect(slow).toBeLessThan(34);
    } finally {
      await seed('removed');
    }
  });
});
