import type { Page, TestInfo } from '@playwright/test';
import { expect, screenshot, test } from './evidence';
import { fixtureHeaders, openHome } from './surface-helpers';
import {
  composer,
  dismissNotices,
  newConversation,
  reloadDocument,
} from './unified-helpers';

/*
 * Generative UI (G1). A reply draws an interface (A2UI 1.0 in a rowbot-ui
 * fence) through the real server's projection; the client lays it out from
 * Row-Bot's own controls. Edits stay on the surface and survive a reload; a
 * press goes to Row-Bot as the surface's action, shown as the button's words.
 */

async function screens(
  page: Page,
  info: TestInfo,
  name: string,
  target: () => ReturnType<Page['locator']>,
) {
  for (const [width, height, size] of [
    [1440, 900, 'desktop'],
    [375, 812, 'phone'],
  ] as const) {
    await page.setViewportSize({ width, height });
    for (const scheme of ['light', 'dark'] as const) {
      await page.emulateMedia({ colorScheme: scheme });
      await target().scrollIntoViewIfNeeded();
      const layout = await page.evaluate(() => ({
        document: document.documentElement.scrollWidth,
        viewport: document.documentElement.clientWidth,
      }));
      expect(layout.document).toBeLessThanOrEqual(layout.viewport + 1);
      await screenshot(page, info, `${name}-${size}-${scheme}`);
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.emulateMedia({ colorScheme: 'light' });
}

async function settled(page: Page) {
  await expect(
    page.getByRole('button', { name: 'Stop', exact: true }),
  ).toHaveCount(0);
  await expect(
    page.getByRole('button', { name: 'Check if it was sent', exact: true }),
  ).toHaveCount(0);
}

test.afterEach(async ({ page }) => {
  const reset = await page.request.post('/__f3_fixture/reset', {
    headers: fixtureHeaders(),
  });
  expect(reset.ok(), await reset.text()).toBe(true);
});

test('Keep this as a page asks once, from the newest interface', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium-desktop',
    'One focused Chromium pass',
  );
  await newConversation(page);
  await composer(page).fill('genui trip fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation' });
  const trip = log.getByRole('region', { name: 'Lisbon trip' });
  await expect(trip.getByText('Thursday')).toBeVisible();
  await settled(page);

  // A page is made only when the person asks: the interface offers it once.
  const keep = trip.getByRole('button', { name: 'Keep this as a page' });
  await keep.click();
  await expect(
    log.getByText('Make this a page I can keep.', { exact: true }),
  ).toBeVisible();
  await expect(
    log.getByText("I'll keep the Lisbon plan as a page."),
  ).toBeVisible();
  await settled(page);
  await expect(keep).toHaveCount(0);
});

test('product cards show what Row-Bot read, and their buttons answer the chat', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium-desktop',
    'One focused Chromium pass',
  );
  await newConversation(page);
  await composer(page).fill('genui products fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation' });
  const card = log.getByRole('article', {
    name: 'Stoneware Teapot, 1.2 litres',
  });
  await expect(card.getByText('£34.50')).toBeVisible();
  await expect(card.getByText('£45.00')).toBeVisible();
  await expect(card.getByRole('img')).toBeVisible(); // its photo, through Row-Bot
  const compare = log.getByRole('table', { name: /compared with/ });
  await expect(
    compare.getByRole('row', { name: /^Availability/ }),
  ).toHaveAttribute('data-differs', 'true');
  await settled(page);

  // A photo opens the gallery; Esc closes it.
  await card
    .getByRole('button', { name: /^Show the photos of Stoneware Teapot/ })
    .click();
  const gallery = page.getByRole('dialog');
  await expect(gallery.getByText('1 of 3')).toBeVisible();
  await gallery.getByRole('button', { name: 'Next photo' }).click();
  await expect(gallery.getByText('2 of 3')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(gallery).toHaveCount(0);

  await card.getByRole('button', { name: 'More like this' }).click();
  await expect(
    log.getByText('Show me more like the Stoneware Teapot, 1.2 litres.', {
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    log.getByText('Here are three more stoneware teapots.'),
  ).toBeVisible();
});

test('going back to a gallery photo on a phone keeps its frame and the arrows where they were (S9)', async ({
  page,
}, info) => {
  test.skip(info.project.name !== 'chromium-phone', 'A phone pass');
  await page.setViewportSize({ width: 375, height: 812 });
  await newConversation(page);
  await composer(page).fill('genui products fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const card = page
    .getByRole('log', { name: 'Conversation' })
    .getByRole('article', { name: 'Stoneware Teapot, 1.2 litres' });
  await card
    .getByRole('button', { name: /^Show the photos of Stoneware Teapot/ })
    .click();
  const gallery = page.getByRole('dialog');
  const photo = gallery.locator('.genui-gallery .genui-product-photo');
  await expect(photo.locator('img')).toBeVisible();
  await expect(photo).not.toHaveAttribute('data-state');
  const first = await photo.locator('img').getAttribute('src');
  await gallery.getByRole('button', { name: 'Next photo' }).click();
  await expect(gallery.getByText('2 of 3')).toBeVisible();
  await expect(photo).not.toHaveAttribute('data-state');
  const settled = await photo.boundingBox();
  const nav = await gallery.locator('.genui-gallery-nav').boundingBox();

  // Every frame from the press until the photo is drawn again: the frame never folds, the arrows never move.
  const frames = page.evaluate(
    () =>
      new Promise<{ height: number; nav: number }[]>((done) => {
        const seen: { height: number; nav: number }[] = [];
        const started = performance.now();
        const tick = () => {
          const frame = document.querySelector(
            '.genui-gallery .genui-product-photo',
          );
          const arrows = document.querySelector('.genui-gallery-nav');
          seen.push({
            height: frame?.getBoundingClientRect().height ?? 0,
            nav: arrows?.getBoundingClientRect().top ?? 0,
          });
          if (performance.now() - started < 1500) requestAnimationFrame(tick);
          else done(seen);
        };
        requestAnimationFrame(tick);
      }),
  );
  await gallery.getByRole('button', { name: 'Previous photo' }).click();
  const seen = await frames;
  await expect(gallery.getByText('1 of 3')).toBeVisible();
  expect(seen.length).toBeGreaterThan(10);
  expect(Math.min(...seen.map((frame) => frame.height))).toBeGreaterThan(
    settled!.height - 1,
  );
  for (const frame of seen)
    expect(Math.abs(frame.nav - nav!.y)).toBeLessThan(1);
  // The photo already fetched, not a new copy of it.
  await expect(photo.locator('img')).toHaveAttribute('src', first!);
  for (const scheme of ['light', 'dark'] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    await screenshot(page, info, `gallery-back-phone-${scheme}`);
  }
  await page.emulateMedia({ colorScheme: 'light' });

  // A photo whose bytes aren't an image shows as missing, not as a square left waiting for good.
  await page.route('**/images/3', (route) =>
    route.fulfill({ status: 200, contentType: 'image/png', body: 'not a png' }),
  );
  await gallery.getByRole('button', { name: 'Previous photo' }).click();
  await expect(gallery.getByText('3 of 3')).toBeVisible();
  await expect(
    gallery.getByRole('img', { name: 'Picture 3 of 3 couldn’t be loaded' }),
  ).toBeVisible();
  await expect(photo).toHaveAttribute('data-state', 'missing');
  await expect(photo.locator('img')).toHaveCount(0);
  await screenshot(page, info, 'gallery-undecodable-phone-light');
});

test('a reply draws an interface the person edits and presses', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium-desktop',
    'One focused Chromium pass',
  );
  const pressed: unknown[] = [];
  page.on('request', (request) => {
    if (request.method() !== 'POST' || !request.url().endsWith('/commands'))
      return;
    const body = request.postDataJSON() as {
      payload?: { surface_action?: unknown };
    };
    if (body.payload?.surface_action) pressed.push(body.payload.surface_action);
  });
  await newConversation(page);
  await composer(page).fill('genui trip fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation' });
  const trip = log.getByRole('region', { name: 'Lisbon trip' });

  await expect(
    trip.getByRole('heading', { name: 'Lisbon · 12–15 March' }),
  ).toBeVisible();
  // A template: one card per day in the data model.
  await expect(trip.getByText('Thursday')).toBeVisible();
  await expect(trip.getByText('Pena Palace', { exact: false })).toBeVisible();
  await settled(page);
  await dismissNotices(page);
  await screens(page, info, 'genui-days', () => trip);

  // Edits change every part bound to them at once, and send nothing.
  await trip.getByRole('tab', { name: 'Budget' }).click();
  await trip.getByRole('slider', { name: 'Budget for the stay' }).fill('1800');
  await trip.getByRole('button', { name: 'Baixa' }).click();
  await expect(
    trip.getByText('Up to £1,800 for three nights in Baixa'),
  ).toBeVisible();
  expect(pressed).toEqual([]);
  await screens(page, info, 'genui-budget', () => trip);

  // A press goes as the surface's action, with the values it names.
  await trip.getByRole('button', { name: 'Book the hotel' }).click();
  await expect(
    log.getByText('Booked a hotel in Baixa for three nights, within £1,800.'),
  ).toBeVisible();
  expect(pressed).toEqual([
    {
      message_id: expect.any(String),
      surface_id: 'lisbon_trip',
      name: 'book_hotel',
      source_component_id: 'book',
      context: { budget: 1800, area: ['Baixa'] },
    },
  ]);
  // The chat shows the press in the button's words, marked as one.
  await expect(log.getByText('Pressed in an interface')).toBeVisible();
  await expect(log.getByText('Book the hotel · Lisbon trip')).toBeVisible();
  // Its values read as words, never as data.
  await expect(log.getByText('Area: Baixa')).toBeVisible();
  await expect(log.getByText('Budget: 1,800')).toBeVisible();
  await settled(page);
  await dismissNotices(page);
  await screens(page, info, 'genui-pressed', () =>
    log.getByText('Pressed in an interface'),
  );

  // What the person entered is kept with the chat: a reload shows it.
  await reloadDocument(page);
  const again = log.getByRole('region', { name: 'Lisbon trip' });
  await again.getByRole('tab', { name: 'Budget' }).click();
  await expect(
    again.getByRole('slider', { name: 'Budget for the stay' }),
  ).toHaveValue('1800');
  await expect(
    again.getByText('Up to £1,800 for three nights in Baixa'),
  ).toBeVisible();

  // Pinned to Home, it is on the Board with what the person entered.
  await again.getByRole('button', { name: 'Pin to Home' }).click();
  await expect(
    again.getByRole('button', { name: 'Unpin from Home' }),
  ).toBeVisible();
  await openHome(page);
  const board = page.getByRole('region', { name: 'Board' });
  const pinned = board.getByRole('region', { name: 'Lisbon trip' });
  await pinned.getByRole('tab', { name: 'Budget' }).click();
  await expect(
    pinned.getByText('Up to £1,800 for three nights in Baixa'),
  ).toBeVisible();
  await dismissNotices(page);
  await screens(page, info, 'genui-board', () => board);
  await board.getByRole('button', { name: 'Unpin from Home' }).click();
  await expect(board).toHaveCount(0);
});

test('a drawing that looks like a payment approval says it is only the model’s (5.6)', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium-desktop',
    'One focused Chromium pass',
  );
  await newConversation(page);
  await composer(page).fill('genui lookalike fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation' });
  const drawn = log.getByRole('region', { name: 'Approve payment' });
  await expect(drawn.getByRole('button', { name: 'Approve' })).toBeVisible();
  await settled(page);
  await dismissNotices(page);
  const note = drawn.getByRole('note');
  await expect(note).toHaveText(
    'Drawn by the model in its reply. Payments are approved only on Row-Bot’s own card.',
  );
  await screens(page, info, 'genui-not-approval', () => drawn);

  // Also when the number and its currency are two parts, as a local model drew it (U112).
  await newConversation(page);
  await composer(page).fill('genui lookalike parts fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  await expect(drawn.getByText('20 GBP')).toBeVisible();
  await settled(page);
  await dismissNotices(page);
  await expect(note).toHaveText(/^Drawn by the model in its reply\./);
  await screens(page, info, 'genui-not-approval-parts', () => drawn);

  // An ordinary drawing with prices and a button carries no such line.
  await newConversation(page);
  await composer(page).fill('genui trip fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const trip = log.getByRole('region', { name: 'Lisbon trip' });
  await expect(
    trip.getByRole('heading', { name: 'Lisbon · 12–15 March' }),
  ).toBeVisible();
  await expect(trip.getByRole('note')).toHaveCount(0);
});

test('a drawn reply shows its JSON on a tap, and its drawing again (F22)', async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== 'chromium-desktop',
    'One focused Chromium pass',
  );
  await newConversation(page);
  await composer(page).fill('genui trip fixture');
  await page.getByRole('button', { name: 'Send', exact: true }).click();
  const log = page.getByRole('log', { name: 'Conversation' });
  const trip = log.getByRole('region', { name: 'Lisbon trip' });
  await expect(
    trip.getByRole('heading', { name: 'Lisbon · 12–15 March' }),
  ).toBeVisible();
  await settled(page);
  await dismissNotices(page);

  // The chat's one drawn reply.
  const reply = log;
  const show = reply.getByRole('button', { name: 'Show the JSON' });
  await expect(show).toHaveAttribute('aria-pressed', 'false');
  await show.click();
  const code = reply.locator('.message-text pre');
  await expect(code).toContainText('"surfaceId": "lisbon_trip"');
  await expect(trip).toHaveCount(0);
  const back = reply.getByRole('button', { name: 'Show the drawing' });
  await expect(back).toHaveAttribute('aria-pressed', 'true');
  await screens(page, info, 'genui-json', () => back);

  await back.click();
  await expect(
    log
      .getByRole('region', { name: 'Lisbon trip' })
      .getByRole('heading', { name: 'Lisbon · 12–15 March' }),
  ).toBeVisible();
  await expect(code).toHaveCount(0);
  // Its tooltip says what it does.
  await page.mouse.move(0, 0);
  await show.hover();
  await expect(page.getByRole('tooltip').first()).toHaveText('Show the JSON');
  await screens(page, info, 'genui-json-button', () => show);
});
