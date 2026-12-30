import {
  accessibility,
  assertNoOverflow,
  expect,
  screenshot,
  test,
  writeEvidence,
} from './evidence';
import {
  blockFixtureServiceWorkers,
  composer,
  fixtureState,
  newConversation,
  releaseProducer,
  type FixtureCall,
} from './unified-helpers';
import { captureBrowserDownload } from './download-helpers';
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';

const FIXTURE_IMAGE = {
  bytes: 538,
  mime: 'image/png',
  sha256: 'e05a5a4722a5f1cdb24969cf4726567c76b8e4d5c775d2f7a77a36a9faf06338',
};
const FIXTURE_VIDEO = {
  bytes: 1_675,
  mime: 'video/mp4',
  sha256: '17d9ca74641c89585177482d84b6e66c12d01f92e6fe0dc7b1e76015746fa7d2',
};

function digest(bytes: Buffer) {
  return createHash('sha256').update(bytes).digest('hex');
}

test.use({ serviceWorkers: 'allow', nativeNetwork: true });
test.beforeEach(async ({ context }) => blockFixtureServiceWorkers(context));

for (const width of [1280, 390])
  test(`a picture and a video take their place in the chat before they arrive (${width} wide)`, async ({
    browserName,
    page,
  }) => {
    test.skip(
      browserName !== 'chromium',
      'Other engines’ test builds may not play this video',
    );
    await page.setViewportSize({ width, height: 900 });
    let arrive = () => {};
    const held = new Promise<void>((resolve) => (arrive = resolve));
    let address = () => {};
    const unsigned = new Promise<void>((resolve) => (address = resolve));
    const hold = (path: string, until: Promise<void>) =>
      page.route(path, async (route) => {
        await until;
        await route.continue();
      });
    await hold('**/api/v1/attachments/*/display', held);
    await hold('**/api/v1/attachments/*/frame', unsigned);
    await hold('**/api/v1/attachment-frames/**', held);
    await newConversation(page);
    await composer(page).fill('rich fixture video');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(
      page.getByText('Synthetic tools and media are ready.', { exact: true }),
    ).toBeVisible();
    const log = page.getByRole('log', { name: 'Conversation', exact: true });
    // The message with the reply's words, marked: its picture and video come
    // into it, and once the turn is saved it must be the same element, or the
    // video in it would start again (Option A, live_row_id).
    const streamed = log
      .locator('article')
      .filter({ hasText: 'Synthetic tools and media are ready.' });
    await expect(streamed).toHaveCount(1);
    await streamed.evaluate((each) => each.setAttribute('data-streamed', ''));
    await releaseProducer(page, (await fixtureState(page)).calls.at(-1)!);
    const grid = log.locator('.message-media-grid');
    await expect(
      grid.getByText('Loading generated result…', { exact: true }),
    ).toHaveCount(2);
    const height = async () => (await grid.boundingBox())!.height;
    const waiting = await height();
    // The player has its address, and nothing of the video yet.
    address();
    const video = grid.getByLabel('Generated video result', { exact: true });
    await expect(video).toBeVisible();
    expect(Math.abs((await height()) - waiting)).toBeLessThan(1);
    arrive();
    await expect
      .poll(() => video.evaluate((each: HTMLVideoElement) => each.videoWidth))
      .toBeGreaterThan(0);
    await expect(
      grid.getByRole('img', { name: 'Generated result', exact: true }),
    ).toBeVisible();
    expect(Math.abs((await height()) - waiting)).toBeLessThan(1);
    if (width === 1280) {
      // The chat's outputs list is read after it painted: its details stay
      // closed, so the column and its media keep their size, and the toggle
      // says something is new (5.6 K1).
      await expect(
        page.getByRole('button', { name: 'Conversation details', exact: true }),
      ).toHaveAccessibleDescription('Something new');
      await expect(
        page.getByRole('complementary', { name: 'Conversation details' }),
      ).toBeHidden();
      expect(Math.abs((await height()) - waiting)).toBeLessThan(1);
    }
    const saved = log.locator('article[data-streamed]');
    await expect(saved).toHaveAttribute(
      'data-row-id',
      /^assistant:checkpoint:/,
    );
    await expect(saved).toContainText('Synthetic tools and media are ready.');
    await expect(
      saved.getByLabel('Generated video result', { exact: true }),
    ).toBeVisible();
  });

for (const width of [1280, 390])
  test(`words said before a tool call stay still while its media arrive and the turn is saved (${width} wide)`, async ({
    page,
  }) => {
    // One model response says a line, then calls a tool that makes a picture
    // and a video: the line is read while they arrive below it, and the
    // saved message that replaces the streamed one keeps it where it was.
    await page.setViewportSize({ width, height: 900 });
    await newConversation(page);
    // The line fades in as it arrives, once: read again before its tool runs,
    // the chat must not draw it anew.
    await page.evaluate(() => {
      const fades: string[] = [];
      Object.assign(window, { __QA_FADES__: fades });
      document.addEventListener('animationstart', (event) => {
        const text = (event.target as Element).textContent;
        if (
          text === 'Synthetic tools and media are ready.' &&
          !event.pseudoElement
        )
          fades.push(event.animationName);
      });
    });
    await composer(page).fill('rich fixture video');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    const log = page.getByRole('log', { name: 'Conversation', exact: true });
    const words = log.getByText('Synthetic tools and media are ready.', {
      exact: true,
    });
    await expect(words).toBeVisible();
    // A new line rises 2px as it fades in: watch it from where it comes to
    // rest. A fade that started again later would still show below.
    await words.evaluate((line) =>
      Promise.all(line.getAnimations().map((each) => each.finished)),
    );
    // Where the line sits in the chat, every frame, and every layout shift
    // that touches its message, until the turn is saved.
    await page.evaluate(() => {
      const record = {
        places: [] as number[],
        shifts: [] as number[],
        done: false,
      };
      Object.assign(window, { __QA_WORDS__: record });
      const line = () =>
        [
          ...document.querySelectorAll('.transcript-content .message-text p'),
        ].find(
          (each) => each.textContent === 'Synthetic tools and media are ready.',
        );
      const sample = () => {
        const element = line();
        const content = element?.closest('.transcript > .transcript-content');
        if (element && content)
          record.places.push(
            element.getBoundingClientRect().top -
              content.getBoundingClientRect().top,
          );
        if (!record.done) requestAnimationFrame(sample);
      };
      requestAnimationFrame(sample);
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries() as unknown as {
          value: number;
          sources: { node?: Node | null }[];
        }[]) {
          const element = line();
          if (
            entry.sources.some(
              (source) =>
                element &&
                source.node &&
                (source.node.contains(element) ||
                  element.contains(source.node)),
            )
          )
            record.shifts.push(entry.value);
        }
      }).observe({ type: 'layout-shift' });
    });
    await releaseProducer(page, (await fixtureState(page)).calls.at(-1)!);
    const grid = log.locator('.message-media-grid');
    await expect(
      grid.getByLabel('Generated video result', { exact: true }),
    ).toBeVisible();
    await expect(
      grid.getByRole('img', { name: 'Generated result', exact: true }),
    ).toBeVisible();
    // The media sit below the line, in its message.
    const article = log
      .locator('article')
      .filter({ hasText: 'Synthetic tools and media are ready.' });
    await expect(article.locator('.message-media-grid')).toHaveCount(1);
    expect((await grid.boundingBox())!.y).toBeGreaterThan(
      (await words.boundingBox())!.y,
    );
    await expect(article).toHaveAttribute(
      'data-row-id',
      /^assistant:checkpoint:/,
    );
    await expect(log.getByText("print('local fixture')")).toBeVisible();
    const record = await page.evaluate(() => {
      const value = (
        window as unknown as {
          __QA_WORDS__: { places: number[]; shifts: number[]; done: boolean };
        }
      ).__QA_WORDS__;
      value.done = true;
      return value;
    });
    expect(record.places.length).toBeGreaterThan(0);
    expect(
      Math.max(...record.places) - Math.min(...record.places),
    ).toBeLessThan(0.5);
    expect(record.shifts).toEqual([]);
    expect(
      await page.evaluate(
        () => (window as unknown as { __QA_FADES__: string[] }).__QA_FADES__,
      ),
    ).toEqual(['chat-fade-in']);
  });

for (const width of [1280, 390])
  test(`a photo you attach keeps its place while its thumbnail shows (${width} wide)`, async ({
    page,
  }) => {
    await page.setViewportSize({ width, height: 900 });
    let arrive = () => {};
    const held = new Promise<void>((resolve) => (arrive = resolve));
    await page.route('**/api/v1/attachments/*/thumbnail', async (route) => {
      await held;
      await route.continue();
    });
    await newConversation(page);
    const photo = await page.evaluate(() => {
      const canvas = document.createElement('canvas');
      canvas.width = 400;
      canvas.height = 300;
      const paint = canvas.getContext('2d')!;
      paint.fillStyle = '#3a6ea5';
      paint.fillRect(0, 0, 400, 300);
      paint.fillStyle = '#f2c14e';
      paint.fillRect(120, 80, 160, 140);
      return canvas.toDataURL('image/png').split(',')[1];
    });
    await composer(page).fill('Here is the photo');
    await page
      .getByRole('button', { name: 'Add files and more', exact: true })
      .click();
    const chooser = page.waitForEvent('filechooser');
    // A narrow window lists it as Files, beside Camera and Photos.
    await page.getByRole('menuitem', { name: /^(Attach file|Files)$/ }).click();
    await (
      await chooser
    ).setFiles({
      name: 'harbour.png',
      mimeType: 'image/png',
      buffer: Buffer.from(photo, 'base64'),
    });
    await expect(
      page.getByRole('button', { name: 'Remove harbour.png', exact: true }),
    ).toBeVisible();
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    const log = page.getByRole('log', { name: 'Conversation', exact: true });
    const attached = log.locator('.rich-attachment');
    await expect(
      attached.getByText('Loading harbour.png…', { exact: true }),
    ).toBeVisible();
    // Every height the message's picture takes from now on: at each layout,
    // and the moment anything in it changes, before the picture has loaded.
    await attached.evaluate((figure) => {
      const seen: number[] = [];
      (window as unknown as { heights: number[] }).heights = seen;
      new ResizeObserver(([entry]) =>
        seen.push(Math.round(entry.borderBoxSize[0].blockSize)),
      ).observe(figure);
      new MutationObserver(() =>
        seen.push(Math.round(figure.getBoundingClientRect().height)),
      ).observe(figure, { childList: true, subtree: true, attributes: true });
    });
    const waiting = Math.round((await attached.boundingBox())!.height);
    arrive();
    await expect(
      attached.getByRole('img', { name: 'harbour.png', exact: true }),
    ).toBeVisible();
    await expect
      .poll(() =>
        attached.evaluate((figure) =>
          Math.round(figure.getBoundingClientRect().height),
        ),
      )
      .toBe(waiting);
    const heights = await page.evaluate(
      () => (window as unknown as { heights: number[] }).heights,
    );
    expect(heights.filter((each) => Math.abs(each - waiting) > 1)).toEqual([]);
    await releaseProducer(page, (await fixtureState(page)).calls.at(-1)!);
  });

test('Phase 4 generated image and video use the shared authenticated preview with playback and download', async ({
  page,
  browserName,
}, info) => {
  await newConversation(page);
  let call: FixtureCall | undefined;
  let primaryFailure: { error: unknown } | undefined;
  // Each generated result renders once, inline with the answer. The picture's
  // screen copy is read once (B22): not again by a folded tool row or Context,
  // whose Outputs grid reads only its small thumbnail. The file itself is read
  // only to save it. The video is never read whole:
  // its player asks for the parts it plays, at the video's own address.
  const mediaReads = new Map<string, number>();
  const players = new Set<string>();
  const parts: (string | undefined)[] = [];
  page.on('request', (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() !== 'GET') return;
    if (path.startsWith('/api/v1/attachment-frames/')) {
      if (request.resourceType() === 'media') {
        players.add(path);
        parts.push(request.headers().range);
      }
    } else if (
      path.startsWith('/api/v1/attachments/') &&
      !path.endsWith('/thumbnail')
    )
      mediaReads.set(path, (mediaReads.get(path) ?? 0) + 1);
  });
  try {
    // Install the Blob observer before the authenticated controller downloads
    // either fixture, then exercise the same anchor click exposed to the user.
    const imageDownload = await captureBrowserDownload(page, async () => {
      await composer(page).fill('rich fixture video');
      await page.getByRole('button', { name: 'Send', exact: true }).click();
      await expect(
        page.getByText('Synthetic tools and media are ready.', { exact: true }),
      ).toBeVisible();
      call = (await fixtureState(page)).calls.at(-1);
      expect(call).toBeDefined();
      // The fixture produces its media only once released; wait for it to
      // settle before opening the activity that lists them.
      await releaseProducer(page, call!);
      await expect
        .poll(
          async () =>
            (await fixtureState(page)).calls.find(
              (item) => item.generation_id === call!.generation_id,
            )?.quiesced,
        )
        .toBe(true);
      const log = page.getByRole('log', { name: 'Conversation', exact: true });
      const image = log.getByRole('img', {
        name: 'Generated result',
        exact: true,
      });
      await expect(image).toHaveCount(1);
      await image.scrollIntoViewIfNeeded({ timeout: 10_000 });
      await expect(image).toBeInViewport({ ratio: 0.99 });
      const downloads = page.getByRole('link', {
        name: 'Download generated result',
        exact: true,
      });
      await expect(downloads).toHaveCount(2);
      await downloads
        .nth(0)
        .evaluate((element: HTMLAnchorElement) => element.click());
    });
    // No prompt in the fixture: named for what it is, with its extension.
    expect(imageDownload.name).toBe('image.png');
    expect(imageDownload.mimeType).toBe(FIXTURE_IMAGE.mime);
    expect(imageDownload.bytes).toHaveLength(FIXTURE_IMAGE.bytes);
    expect(digest(imageDownload.bytes)).toBe(FIXTURE_IMAGE.sha256);
    await screenshot(page, info, 'generated-image-visible');

    const video = page
      .getByRole('log', { name: 'Conversation', exact: true })
      .getByLabel('Generated video result', { exact: true });
    const fallback = page.getByRole('alert').filter({
      hasText: 'This file could not be previewed. Download it or retry.',
    });
    await expect
      .poll(
        async () => {
          if (await fallback.isVisible()) return 'fallback';
          if (
            (await video.count()) === 1 &&
            (await video.evaluate(
              (element: HTMLVideoElement) =>
                element.readyState >= 1 && element.error === null,
            ))
          )
            return 'playback';
          return 'pending';
        },
        { timeout: 10_000 },
      )
      .toMatch(
        // Chromium without H.264 plays the WebM copy (G1); other engines may
        // still offer the download.
        browserName === 'chromium' ? /^playback$/ : /^(fallback|playback)$/,
      );
    // Before any explicit retry: the picture's copy once, to show it, and the
    // picture once, to save it. The video never.
    expect([...mediaReads.values()]).toEqual([1, 1]);
    const [copy, file] = [...mediaReads.keys()];
    expect(copy).toBe(`${file}/display`);
    // One address for the video, and in a browser without H.264 one more for
    // its WebM copy (G1).
    expect(players.size).toBeGreaterThanOrEqual(1);
    expect(players.size).toBeLessThanOrEqual(2);
    if (browserName === 'chromium')
      expect(parts.every((range) => range?.startsWith('bytes='))).toBe(true);

    let playback:
      | {
          mode: 'native-playback';
          width: number;
          height: number;
          duration: number;
          currentTime: number;
          paused: boolean;
          readyState: number;
          sourceIsAddress: boolean;
          errorCode: number | null;
        }
      | { mode: 'download-retry-fallback'; retryStatus: number };
    if (await fallback.isVisible()) {
      await expect(video).toHaveCount(0);
      const retry = fallback.getByRole('button', {
        name: 'Retry generated result',
        exact: true,
      });
      await expect(retry).toBeVisible();
      const videoDownloadLink = page
        .getByRole('link', {
          name: 'Download generated result',
          exact: true,
        })
        .nth(1);
      const priorUrl = await videoDownloadLink.getAttribute('href');
      expect(priorUrl).toMatch(/\/api\/v1\/attachment-frames\//);
      const retried = page.waitForResponse(
        (response) =>
          response.url().includes('/api/v1/attachments/') &&
          response.url().endsWith('/frame') &&
          response.request().method() === 'POST',
      );
      await retry.click();
      const retryResponse = await retried;
      expect(retryResponse.status()).toBe(200);
      await expect(videoDownloadLink).not.toHaveAttribute('href', priorUrl!);
      await expect(fallback).toBeVisible();
      await expect(video).toHaveCount(0);
      playback = {
        mode: 'download-retry-fallback',
        retryStatus: retryResponse.status(),
      };
      await screenshot(page, info, 'generated-video-download-fallback');
    } else {
      await video.scrollIntoViewIfNeeded({ timeout: 10_000 });
      await expect(video).toBeInViewport({ ratio: 0.99 });
      await expect(video).toBeVisible();
      await expect(video).toHaveAttribute('controls', '');
      await expect(video).not.toHaveAttribute('autoplay');
      expect(
        await video.evaluate((element: HTMLVideoElement) => element.paused),
      ).toBe(true);
      await video.focus();
      await expect(video).toBeFocused();
      await page.keyboard.press('Space');
      await expect
        .poll(() =>
          video.evaluate((element: HTMLVideoElement) => element.paused),
        )
        .toBe(false);
      await expect
        .poll(() =>
          video.evaluate((element: HTMLVideoElement) => element.currentTime),
        )
        .toBeGreaterThan(0);
      await page.keyboard.press('Space');
      await expect
        .poll(() =>
          video.evaluate((element: HTMLVideoElement) => element.paused),
        )
        .toBe(true);
      const metadata = await video.evaluate((element: HTMLVideoElement) => ({
        width: element.videoWidth,
        height: element.videoHeight,
        duration: element.duration,
        currentTime: element.currentTime,
        paused: element.paused,
        readyState: element.readyState,
        sourceIsAddress: element.currentSrc.includes(
          '/api/v1/attachment-frames/',
        ),
        errorCode: element.error?.code ?? null,
      }));
      expect(metadata).toMatchObject({
        width: 160,
        height: 90,
        paused: true,
        sourceIsAddress: true,
        errorCode: null,
      });
      playback = { mode: 'native-playback', ...metadata };
      await expect(video).toBeInViewport({ ratio: 0.99 });
      await screenshot(page, info, 'generated-video-controls');
    }

    // The browser saves it itself, straight from Row-Bot.
    const saving = page.waitForEvent('download');
    await page
      .getByRole('link', { name: 'Download generated result', exact: true })
      .nth(1)
      .evaluate((element: HTMLAnchorElement) => element.click());
    const saved = await saving;
    const videoDownload = {
      name: saved.suggestedFilename(),
      bytes: await readFile(await saved.path()),
    };
    expect(videoDownload.name).toBe('video.mp4');
    expect(videoDownload.bytes).toHaveLength(FIXTURE_VIDEO.bytes);
    expect(digest(videoDownload.bytes)).toBe(FIXTURE_VIDEO.sha256);
    const containerText = videoDownload.bytes.toString('latin1');
    const fixtureTracks = {
      trackAtoms: containerText.match(/trak/g)?.length ?? 0,
      videoHandlers: containerText.match(/vide/g)?.length ?? 0,
      audioHandlers: containerText.match(/soun/g)?.length ?? 0,
    };
    expect(fixtureTracks).toEqual({
      trackAtoms: 1,
      videoHandlers: 1,
      audioHandlers: 0,
    });

    await expect(composer(page)).toHaveCount(1);
    await writeEvidence(info, 'synthetic-media', {
      image: {
        bytes: imageDownload.bytes.length,
        mime: imageDownload.mimeType,
        name: imageDownload.name,
        sha256: digest(imageDownload.bytes),
      },
      video: {
        bytes: videoDownload.bytes.length,
        mime: FIXTURE_VIDEO.mime,
        name: videoDownload.name,
        sha256: digest(videoDownload.bytes),
        fixtureTracks,
        playback,
      },
    });
    await assertNoOverflow(page);
    await accessibility(page, info, 'generated-image-video');
  } catch (error) {
    primaryFailure = { error };
  }
  try {
    if (call) await releaseProducer(page, call);
  } catch (error) {
    if (!primaryFailure) throw error;
    await writeEvidence(info, 'producer-cleanup-failure', {
      failed: true,
      primaryFailurePreserved: true,
    }).catch(() => undefined);
  }
  if (primaryFailure) throw primaryFailure.error;
});

for (const width of [1280, 390])
  test(`a picture in the viewer zooms where it is pressed, scrolls, and goes back (${width} wide)`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height: 844 });
    await newConversation(page);
    await composer(page).fill('rich fixture video');
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    await expect(
      page.getByText('Synthetic tools and media are ready.', { exact: true }),
    ).toBeVisible();
    // The fixture makes its picture only once released.
    await releaseProducer(page, (await fixtureState(page)).calls.at(-1)!);
    const open = page.getByRole('button', { name: /^View .* full size$/ });
    await open.first().click();
    const viewer = page.getByRole('dialog');
    const picture = viewer.locator('.picture-zoom img:not([hidden])');
    await expect(picture).toBeVisible();
    const fits = (await picture.boundingBox())!;
    const room = (await viewer.locator('.picture-zoom').boundingBox())!;
    expect(fits.width).toBeLessThanOrEqual(room.width + 1);
    expect(fits.height).toBeLessThanOrEqual(room.height + 1);
    await screenshot(page, info, `picture-fits-${width}`);

    await viewer.getByRole('button', { name: 'Zoom in' }).click();
    await expect
      .poll(async () => (await picture.boundingBox())!.width)
      .toBeGreaterThan(fits.width * 1.2);
    await assertNoOverflow(page);
    await screenshot(page, info, `picture-zoomed-${width}`);
    // The picture itself, pressed, does the same.
    await picture.click({ position: { x: 5, y: 5 } });
    await expect
      .poll(async () => (await picture.boundingBox())!.width)
      .toBeCloseTo(fits.width, 0);
  });
