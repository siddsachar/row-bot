import { mkdirSync } from 'node:fs';
import { test, expect } from './evidence';
import { composer, dismissNotices, newConversation } from './unified-helpers';
// eslint-disable-next-line
test.use({ consoleJudged: false });
const SIZES = { pc: { width: 1280, height: 900 }, phone: { width: 390, height: 844 }, narrow: { width: 320, height: 640 } };
const SHAPES = { wide: [1920, 1080], tall: [1080, 1920], square: [1080, 1080] } as const;
for (const [state, [width, height]] of Object.entries(SHAPES))
  test(`shots ${state}`, async ({ page, browserName }) => {
    test.setTimeout(120_000);
    const out = `${process.cwd()}/../zzout`;
    mkdirSync(out, { recursive: true });
    await page.route(/\/api\/v1\/video-projects\/vid-[^/?]+(\?.*)?$/, async (route) => {
      if (route.request().method() !== 'GET') return route.fallback();
      const response = await route.fetch();
      const view = await response.json();
      await route.fulfill({ response, json: { ...view, edit: { ...view.edit, width, height } } });
    });
    await page.route(/attachment-frames/, (route) =>
      route.fulfill({ path: `${process.cwd()}/tests/browser/zz-wide.webm`, contentType: 'video/webm' }),
    );
    await page.setViewportSize(SIZES.pc);
    await newConversation(page);
    await composer(page).fill('b3 video fixture');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await page.getByRole('log', { name: 'Conversation' }).getByRole('group', { name: 'Launch demo · video' }).getByRole('button', { name: 'Open' }).click();
    const panel = page.getByRole('region', { name: 'Launch demo video' });
    await expect(panel.locator('.video-player')).toBeVisible();
    await dismissNotices(page);
    const where = () => panel.locator('.video-player').evaluate((it) => {
      const r = (e: Element | null) => { if (!e) return null; const b = e.getBoundingClientRect(); return [b.left, b.top, b.width, b.height].map((n) => Math.round(n * 10) / 10); };
      const q = (s: string) => r(it.querySelector(s));
      const cards = it.parentElement!.querySelector('.video-scenes-head')!.getBoundingClientRect().top;
      const text = (s: string) => { const e = it.querySelector(s); return e && getComputedStyle(e).fontSize; };
      return { below: Math.round((cards - it.getBoundingClientRect().top) * 10) / 10, player: r(it), place: q('.video-player-stage'), frame: q('.video-preview-stage'), video: q('video'), card: q('.video-preview-card'), cardText: text('.video-preview-card'), caption: q('.video-preview-caption'), capText: text('.video-preview-caption'), bar: q('.video-preview-bar'), tools: q('.video-player-tools'), wide: document.documentElement.scrollWidth - document.documentElement.clientWidth };
    });
    for (const how of ['made', 'typed']) {
      if (how === 'typed') {
        await page.setViewportSize(SIZES.pc);
        await panel.getByLabel('Captions', { exact: true }).check();
        await panel.getByLabel('Scene 1 line').click();
        await page.keyboard.press('End');
        await page.keyboard.insertText('x');
        await expect(panel.locator('.video-preview')).toBeAttached();
      }
      for (const [name, size] of Object.entries(SIZES)) {
        await page.setViewportSize(size);
        await page.waitForTimeout(1200);
        await panel.locator('.video-player').evaluate((it) => {
          let box: Element | null = it;
          while (box) { box.scrollTop = 0; box = box.parentElement; }
        });
        await page.waitForTimeout(300);
        console.log(`ZZ SHOT ${browserName} ${state} ${how} ${name} ${JSON.stringify(await where())}`);
        await page.screenshot({ path: `${out}/${browserName}-${state}-${how}-${name}.png` });
      }
    }
  });
