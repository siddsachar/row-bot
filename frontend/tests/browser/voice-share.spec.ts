import type { Page, WebSocketRoute } from '@playwright/test';
import { accessibility, expect, screenshot, test } from './evidence';
import { asPairedPhone, onPhone, PHONES } from './phone-helpers';
import {
  blockFixtureServiceWorkers,
  fixtureState,
  newConversation,
  releaseProducer,
} from './unified-helpers';

/*
 * Sharing the camera or screen during Row-Bot Voice. A synthetic microphone
 * (a tone the test turns up to "speak") and a synthetic camera and screen
 * (painted canvases) stand in for the devices; nothing real is captured.
 */
test.beforeEach(async ({ context, page }) => {
  await blockFixtureServiceWorkers(context);
  await page.addInitScript(() => {
    const devices = { level: 0, video: 0, videoStopped: 0, screen: 0 };
    const held: MediaStreamTrack[] = [];
    function painted(label: string, hue: number, facing?: string) {
      const canvas = document.createElement('canvas');
      canvas.width = 640;
      canvas.height = 480;
      const context = canvas.getContext('2d')!;
      let frame = 0;
      const paint = () => {
        context.fillStyle = `hsl(${hue} 55% 42%)`;
        context.fillRect(0, 0, 640, 480);
        context.fillStyle = 'white';
        context.font = 'bold 44px sans-serif';
        context.fillText(label, 40, 250);
        context.fillRect(40 + (frame++ % 200), 300, 80, 16);
      };
      paint();
      const timer = setInterval(paint, 100);
      const stream = canvas.captureStream(10);
      for (const track of stream.getTracks()) {
        // Held here: WebKit forgets a replaced stop() once nothing holds the track.
        held.push(track);
        // A phone's camera says which way it faces; a screen says nothing.
        const settings = track.getSettings.bind(track);
        track.getSettings = () => ({
          ...settings(),
          ...(facing && { facingMode: facing }),
        });
        const stop = track.stop.bind(track);
        track.stop = () => {
          devices.videoStopped++;
          clearInterval(timer);
          stop();
        };
      }
      return stream;
    }
    async function microphone() {
      const context = new AudioContext();
      await context.resume();
      const tone = context.createOscillator();
      tone.frequency.value = 300;
      const gain = context.createGain();
      gain.gain.value = 0;
      const out = context.createMediaStreamDestination();
      tone.connect(gain).connect(out);
      tone.start();
      setInterval(() => (gain.gain.value = devices.level), 10);
      return out.stream;
    }
    Object.assign(window, {
      __voiceDevices: {
        state: devices,
        speak(ms: number) {
          devices.level = 0.6;
          setTimeout(() => (devices.level = 0), ms);
        },
      },
    });
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: async (constraints: MediaStreamConstraints) => {
          if (constraints.video) {
            devices.video++;
            const facing =
              (constraints.video as MediaTrackConstraints).facingMode ?? 'user';
            return facing === 'environment'
              ? painted('Back camera', 160, 'environment')
              : painted('Front camera', 205, 'user');
          }
          return microphone();
        },
        getDisplayMedia: async () => {
          devices.video++;
          devices.screen++;
          return painted('Synthetic screen', 265);
        },
        enumerateDevices: async () => [
          { kind: 'videoinput', deviceId: 'front', label: 'Front' },
          { kind: 'videoinput', deviceId: 'back', label: 'Back' },
        ],
      },
    });
  });
});

async function startVoice(page: Page) {
  await page.getByRole('button', { name: 'Talk', exact: true }).click();
  const item = page.getByRole('menuitem', { name: 'Talk with Row-Bot' });
  if (await item.isVisible().catch(() => false)) await item.click();
  return page.getByRole('region', { name: 'Voice conversation' });
}

async function share(page: Page, source: 'Camera' | 'Screen or window') {
  const bar = page.getByRole('region', { name: 'Voice conversation' });
  const trigger = bar.getByRole('button', { name: /^Share camera/ });
  await trigger.click();
  const item = page.getByRole('menuitem', { name: source });
  if (await item.isVisible().catch(() => false)) await item.click();
}

function videoInUse(page: Page) {
  return page.evaluate(() => {
    const state = (
      window as unknown as {
        __voiceDevices: { state: { video: number; videoStopped: number } };
      }
    ).__voiceDevices.state;
    return state.video - state.videoStopped;
  });
}

test('a still of the shared camera goes with the spoken turn and shows in the person’s message', async ({
  page,
  browserName,
}, info) => {
  test.skip(
    browserName === 'webkit',
    "Playwright's WebKit never gives a stream's video a size, so it has no still",
  );
  const id = await newConversation(page);
  // This chat's model sees images (a synthetic vision model describes them).
  const seeing = await page.request.post(`/__p4_fixture/voice/vision/${id}`, {
    headers: {
      'X-Fixture-Token': process.env.ROW_BOT_BROWSER_CONTROL_TOKEN!,
      Origin: new URL(process.env.ROW_BOT_BROWSER_BASE_URL!).origin,
    },
  });
  expect(seeing.ok()).toBe(true);
  const bar = await startVoice(page);
  await expect(bar).toHaveAttribute('data-state', 'listening');
  // Nothing is captured before the person shares.
  expect(await videoInUse(page)).toBe(0);
  await share(page, 'Camera');
  await expect(bar.getByText('Camera on')).toBeVisible();
  await expect(bar.locator('video.voice-share-preview')).toBeVisible();
  await page.evaluate(() =>
    (
      window as unknown as { __voiceDevices: { speak(ms: number): void } }
    ).__voiceDevices.speak(900),
  );
  await expect(bar).toContainText("What's on my calendar today?");
  await expect
    .poll(
      async () =>
        (await fixtureState(page)).calls.filter(
          (call) => call.conversation_id === id,
        ).length,
    )
    .toBe(1);
  await releaseProducer(
    page,
    (await fixtureState(page)).calls.find(
      (call) => call.conversation_id === id,
    )!,
  );
  const log = page.getByRole('log', { name: 'Conversation' });
  await expect(log).toContainText("What's on my calendar today?");
  await expect(log.getByText('Live camera.jpg').first()).toBeVisible();
  // The still itself shows in the message, as the person's own image would.
  await expect(log.getByText('Loading Live camera.jpg…')).toBeHidden();
  await expect(log.locator('.media-preview-error')).toHaveCount(0);
  await screenshot(page, info, 'voice-share-turn-with-still');
  // One tap stops sharing and releases the camera; voice goes on.
  await bar.getByRole('button', { name: 'Stop sharing' }).click();
  await expect(bar.getByText('Camera on')).toBeHidden();
  await expect.poll(() => videoInUse(page)).toBe(0);
  // Ending voice ends sharing too.
  await share(page, 'Camera');
  await expect(bar.getByText('Camera on')).toBeVisible();
  await bar.getByRole('button', { name: 'End voice' }).click();
  await expect(bar).toBeHidden();
  await expect.poll(() => videoInUse(page)).toBe(0);
});

/** The share control, indicator and notice, from a scripted socket (no host engine). */
for (const viewport of [
  { label: 'desktop', width: 1280, height: 800 },
  { label: 'phone', width: 375, height: 812 },
])
  for (const scheme of ['light', 'dark'] as const)
    test(`sharing in the voice bar · ${viewport.label} · ${scheme}`, async ({
      page,
    }, info) => {
      await page.setViewportSize({
        width: viewport.width,
        height: viewport.height,
      });
      await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
      let server: WebSocketRoute | null = null;
      const told: unknown[] = [];
      await page.routeWebSocket(/\/api\/v1\/voice\/stream$/, (socket) => {
        server = socket;
        socket.onMessage((message) => {
          if (typeof message === 'string') told.push(JSON.parse(message));
        });
      });
      await newConversation(page);
      const bar = await startVoice(page);
      await expect.poll(() => server !== null).toBe(true);
      const send = (event: Record<string, unknown>) =>
        server!.send(JSON.stringify(event));
      send({ type: 'ready', output_sample_rate: 24000, sees_images: true });
      send({ type: 'state', state: 'listening', muted: false });
      await expect(bar).toHaveAttribute('data-state', 'listening');
      const name = (shot: string) =>
        `voice-share-${viewport.label}-${scheme}-${shot}`;

      await share(page, 'Camera');
      await expect(bar.getByText('Camera on')).toBeVisible();
      await expect(
        bar.getByRole('button', { name: 'Switch camera' }),
      ).toBeVisible();
      expect(told).toContainEqual({ type: 'share', source: 'camera' });
      // The front camera is previewed as a mirror, like a selfie view.
      const preview = bar.locator('video.voice-share-preview');
      await expect(preview).toHaveAttribute('data-mirrored', 'true');
      await screenshot(page, info, name('camera'));
      await accessibility(page, info, name('camera'));
      // A picture that was refused is said, and voice and the sharing go on.
      send({ type: 'notice', code: 'voice_still_refused' });
      await expect(bar).toContainText(
        'A picture of what you share couldn’t be sent.',
      );
      await expect(bar).toHaveAttribute('data-state', 'listening');
      await expect(bar.getByText('Camera on')).toBeVisible();
      await screenshot(page, info, name('picture-refused'));
      if (viewport.label === 'phone') {
        // The back camera is never mirrored.
        await bar.getByRole('button', { name: 'Switch camera' }).click();
        await expect(preview).not.toHaveAttribute('data-mirrored');
        await bar.getByRole('button', { name: 'Full screen' }).click();
        await expect(bar).toHaveAttribute('data-focus', 'true');
        await expect(bar.locator('video.voice-share-preview')).toBeVisible();
        await screenshot(page, info, name('focus'));
        await bar.getByRole('button', { name: 'Leave full screen' }).click();
      }
      await bar.getByRole('button', { name: 'Stop sharing' }).click();
      expect(told).toContainEqual({ type: 'share', source: null });

      if (viewport.label === 'desktop') {
        await share(page, 'Screen or window');
        await expect(bar.getByText('Sharing your screen')).toBeVisible();
        await expect(
          bar.locator('video.voice-share-preview'),
        ).not.toHaveAttribute('data-mirrored');
        await screenshot(page, info, name('screen'));
        await bar.getByRole('button', { name: 'Stop sharing' }).click();
      }

      // A chat whose model can't see images: the bar says so, and nothing starts.
      send({ type: 'ready', output_sample_rate: 24000, sees_images: false });
      await bar.getByRole('button', { name: /^Share camera/ }).click();
      await expect(bar).toContainText('This chat’s model can’t see images');
      await expect(page.getByRole('menuitem')).toHaveCount(0);
      expect(await videoInUse(page)).toBe(0);
      await screenshot(page, info, name('blind'));
      await bar.getByRole('button', { name: 'End voice' }).click();
      await expect(bar).toBeHidden();
    });

/** The bar's buttons that aren't whole inside both the bar and the screen, by name. */
function buttonsOutside(page: Page) {
  return page.evaluate(() => {
    const bar = document.querySelector('.voice-bar')!.getBoundingClientRect();
    const right = Math.min(bar.right, document.documentElement.clientWidth);
    return [...document.querySelectorAll('.voice-bar-actions button')]
      .filter((button) => {
        const box = button.getBoundingClientRect();
        return (
          box.left < bar.left ||
          box.right > right ||
          box.bottom > bar.bottom ||
          box.width < 24
        );
      })
      .map((button) => button.getAttribute('aria-label') ?? button.textContent);
  });
}

// A finger's buttons are wider than a mouse's: only a touch phone shows whether the row fits.
for (const width of [320, 390])
  test.describe(`a touch phone ${width} wide`, () => {
    onPhone({
      ...PHONES[1],
      use: { ...PHONES[1].use, viewport: { width, height: 760 } },
    });

    test('every button of the voice bar stays on screen, also to hold to talk and full screen', async ({
      page,
    }, info) => {
      await asPairedPhone(page);
      const sockets: WebSocketRoute[] = [];
      await page.routeWebSocket(/\/api\/v1\/voice\/stream$/, (socket) => {
        sockets.push(socket);
        socket.onMessage(() => undefined);
      });
      await newConversation(page);
      const bar = await startVoice(page);
      await expect.poll(() => sockets.length).toBe(1);
      const listen = (hold: boolean) => {
        const socket = sockets.at(-1)!;
        for (const event of [
          { type: 'ready', sees_images: true, push_to_talk: hold },
          { type: 'state', state: 'listening', muted: false },
        ])
          socket.send(JSON.stringify(event));
      };
      listen(false);
      await expect(bar).toHaveAttribute('data-state', 'listening');
      expect(await buttonsOutside(page)).toEqual([]);
      await screenshot(page, info, `voice-row-${width}`);

      listen(true);
      await expect(
        bar.getByRole('button', { name: 'Hold to talk' }),
      ).toBeVisible();
      expect(await buttonsOutside(page)).toEqual([]);
      await screenshot(page, info, `voice-row-${width}-hold`);

      await bar.getByRole('button', { name: 'Full screen' }).click();
      await expect(bar).toHaveAttribute('data-focus', 'true');
      expect(await buttonsOutside(page)).toEqual([]);
      await screenshot(page, info, `voice-row-${width}-full`);
      await bar.getByRole('button', { name: 'End voice' }).click();
      await expect(bar).toBeHidden();
    });
  });
