import { expect, test } from './evidence';

// Buddy's stage at rest (WP12), a performance budget: a quiet local machine
// only (run_test_matrix.py browser-budgets). The stage sits over the whole
// desktop for the length of a run, so at rest it must not keep drawing much.

test.beforeEach(() => {
  test.skip(
    !test.info().project.name.endsWith('-desktop'),
    'The stage is a desktop window',
  );
});

test("Buddy's stage costs little once its spark has landed", async ({
  page,
  browserName,
}) => {
  test.skip(browserName !== 'chromium', "Chromium's own task timings");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(
    '/app-v2/buddy-overlay?surface=stage&display=0,0,1440,900&storyboard=sheet&upTo=3',
  );
  await expect(page.locator('.stage-target')).toBeVisible();
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Performance.enable');
  const busy = async () => {
    const { metrics } = await cdp.send('Performance.getMetrics');
    return metrics.find((metric) => metric.name === 'TaskDuration')!.value;
  };
  await page.waitForTimeout(1500); // the glide, the ring's entrance and Buddy's reach end
  const before = await busy();
  await page.waitForTimeout(2000);
  const spent = (await busy()) - before;
  console.log(`stage at rest: ${((spent / 2) * 100).toFixed(1)}% of a core`);
  // Buddy breathes and blinks at rest: under 8% of one core over two seconds.
  expect(spent).toBeLessThan(0.16);
});
