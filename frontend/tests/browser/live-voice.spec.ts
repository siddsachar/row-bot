import type { Page, Route } from '@playwright/test';
import { assertNoOverflow, expect, screenshot, test } from './evidence';
import { blockFixtureServiceWorkers, newConversation } from './unified-helpers';

/*
 * Live voice in the real client: the Talk menu, the one-time disclosure, and a
 * session in the voice bar. Gemini Live is a fixture relay on the host (it
 * hears the page's audio through Row-Bot's socket); OpenAI's call is a
 * synthetic peer. OpenAI's and Google's keys are saved in the fixture, xAI's
 * is not. The page never connects anywhere but Row-Bot.
 */
test.beforeEach(async ({ context, page }) => {
  await blockFixtureServiceWorkers(context);
  await page.addInitScript(() => {
    const mic = { acquired: 0, stopped: 0 };
    const held: MediaStreamTrack[] = [];
    Object.assign(window, { __liveMic: mic });
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: async () => {
          mic.acquired++;
          const context = new AudioContext();
          const tone = context.createOscillator();
          const gain = context.createGain();
          gain.gain.value = 0;
          const out = context.createMediaStreamDestination();
          tone.connect(gain).connect(out);
          tone.start();
          for (const track of out.stream.getTracks()) {
            // Held here: WebKit forgets a replaced stop() once nothing holds the track.
            held.push(track);
            const stop = track.stop.bind(track);
            track.stop = () => {
              mic.stopped++;
              stop();
              void context.close();
            };
          }
          return out.stream;
        },
      },
    });
    class SyntheticPeer {
      listeners = new Map<string, (event?: unknown) => void>();
      addTrack() {}
      close() {}
      createDataChannel() {
        return {
          readyState: 'open',
          addEventListener: (name: string, fn: (event?: unknown) => void) =>
            this.listeners.set(name, fn),
          send() {},
          close() {},
        };
      }
      async createOffer() {
        return { sdp: 'v=0\r\nsynthetic-browser-offer' };
      }
      async setLocalDescription() {}
      async setRemoteDescription() {
        this.listeners.get('open')?.();
      }
    }
    Object.defineProperty(window, 'RTCPeerConnection', {
      configurable: true,
      value: SyntheticPeer,
    });
  });
});

async function menu(page: Page) {
  await page.getByRole('button', { name: 'Talk', exact: true }).click();
  await expect(
    page.getByRole('menuitem', { name: 'Talk with Row-Bot' }),
  ).toBeVisible();
}

async function startLive(page: Page, label: string, first: boolean) {
  await menu(page);
  await page.getByRole('menuitem', { name: label }).click();
  if (first)
    await page
      .getByRole('region', { name: 'Live voice' })
      .getByRole('button', { name: `Start ${label}` })
      .click();
  const bar = page.getByRole('region', { name: 'Voice conversation' });
  await expect(bar).toContainText(`${label} · Listening`);
  return bar;
}

for (const [size, width, height] of [
  ['desktop', 1280, 800],
  ['phone', 375, 812],
] as const) {
  for (const scheme of ['light', 'dark'] as const) {
    test(`the Talk menu offers Live voice, says what goes where before first use, and runs it in the bar (${size}, ${scheme})`, async ({
      page,
    }, info) => {
      await page.setViewportSize({ width, height });
      await page.emulateMedia({ colorScheme: scheme });
      // Nothing leaves for a provider: every request stays on Row-Bot's own host.
      const remote: string[] = [];
      page.on('request', (request) => {
        const url = new URL(request.url());
        if (
          /^(https?|wss?):$/.test(url.protocol) &&
          !['127.0.0.1', 'localhost'].includes(url.hostname)
        )
          remote.push(request.url());
      });
      await newConversation(page);
      await menu(page);
      // One short line per ready voice; those without a key fold into one row (R28).
      await expect(
        page.getByRole('menuitem', { name: 'Gemini Live' }),
      ).toContainText('Live voice · about');
      await expect(
        page.getByRole('menuitem', { name: 'Add a Live voice' }),
      ).toContainText('Grok Voice needs your xAI API key');
      await expect(
        page.getByRole('menuitem', { name: /Grok Voice$/ }),
      ).toHaveCount(0);
      await screenshot(page, info, `live-voice-menu-${size}-${scheme}`);
      await page.getByRole('menuitem', { name: 'Gemini Live' }).click();
      const panel = page.getByRole('region', { name: 'Live voice' });
      // The price says when it was checked (VF5), before first use.
      await expect(panel).toContainText(
        /published prices \(\d{1,2} \w{3} \d{4}\)/,
      );
      await expect(panel).toContainText(
        'Your voice, this chat’s recent messages, the agent profile’s name, a few related memories and what you share on camera or screen go to Google while you talk.',
      );
      await assertNoOverflow(page);
      await screenshot(page, info, `live-voice-disclosure-${size}-${scheme}`);
      await panel.getByRole('button', { name: 'Start Gemini Live' }).click();
      const bar = page.getByRole('region', { name: 'Voice conversation' });
      await expect(bar).toContainText('Gemini Live · Listening');
      await screenshot(page, info, `live-voice-active-${size}-${scheme}`);
      await bar.getByRole('button', { name: 'End voice' }).click();
      await expect(bar).toHaveCount(0);
      // Settings › Voice: each front's price, what goes to it, and its key.
      await page.goto('/app-v2/settings/voice');
      await page.getByText('Live voice, other speech models, costs').click();
      const missing = page.getByText('Needs your xAI API key');
      await missing.scrollIntoViewIfNeeded();
      await expect(missing).toBeVisible();
      await screenshot(page, info, `live-voice-settings-${size}-${scheme}`);
      expect(remote).toEqual([]);
    });
  }
}

test('ending OpenAI Realtime while its call still connects cancels the call, so nothing asks a session that has gone', async ({
  page,
}) => {
  await newConversation(page);
  // The call's SDP exchange is held until the session has ended on the host.
  let held!: Route;
  const exchanging = new Promise<void>((resolve) => {
    void page.route('**/voice/realtime/*/exchange', (route) => {
      held = route;
      resolve();
    });
  });
  await menu(page);
  await page.getByRole('menuitem', { name: 'OpenAI Realtime' }).click();
  await page
    .getByRole('region', { name: 'Live voice' })
    .getByRole('button', { name: 'Start OpenAI Realtime' })
    .click();
  await exchanging;
  const bar = page.getByRole('region', { name: 'Voice conversation' });
  // Nobody hears the person until the call is up, whatever the host says meanwhile.
  await expect(bar).toContainText('OpenAI Realtime · Connecting…');
  const stopped = page.waitForResponse(
    (response) =>
      response.url().endsWith('/stop') &&
      response.request().method() === 'POST',
  );
  await bar.getByRole('button', { name: 'End voice' }).click();
  await expect(bar).toHaveCount(0);
  expect((await stopped).status()).toBe(200);
  // The held exchange now reaches a host whose session has gone. The page cancelled it, so its 410 never comes
  // back to the page as an error.
  const late = await held.fetch();
  expect(late.status()).toBe(410);
  await held.fulfill({ response: late }).catch(() => undefined);
  await expect(page.locator('.conversation-voice-error')).toHaveCount(0);
});

test('Live voice starts and stops again and again on one page, and lets go of the microphone', async ({
  page,
}) => {
  await newConversation(page);
  const rounds = [
    ['Gemini Live', true],
    ['OpenAI Realtime', true],
    ['Gemini Live', false],
    ['OpenAI Realtime', false],
    ['Gemini Live', false],
  ] as const;
  for (const [label, first] of rounds) {
    const bar = await startLive(page, label, first);
    await bar.getByRole('button', { name: 'End voice' }).click();
    await expect(bar).toHaveCount(0);
  }
  await expect(page.locator('.conversation-voice-error')).toHaveCount(0);
  await expect
    .poll(() =>
      page.evaluate(() => {
        const mic = (
          window as unknown as {
            __liveMic: { acquired: number; stopped: number };
          }
        ).__liveMic;
        return mic.acquired - mic.stopped;
      }),
    )
    .toBe(0);
});
