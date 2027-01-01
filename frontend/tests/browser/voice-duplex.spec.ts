import type { Page, WebSocketRoute } from '@playwright/test';
import { accessibility, expect, screenshot, test } from './evidence';
import {
  blockFixtureServiceWorkers,
  composer,
  fixtureState,
  newConversation,
  releaseProducer,
} from './unified-helpers';

/*
 * Row-Bot Voice in the real client: a synthetic microphone (a tone the test
 * turns up to "speak") feeds the real capture worklet; the host runs the real
 * engine and socket with synthetic hearing and speech (fixture_app.py).
 */
test.beforeEach(async ({ context, page }) => {
  await blockFixtureServiceWorkers(context);
  await page.addInitScript(() => {
    const mic = { level: 0, acquired: 0, stopped: 0 };
    const held: MediaStreamTrack[] = [];
    // Set by a test: the microphone waits on a permission prompt until allow().
    let prompt: Promise<void> | null = null;
    Object.assign(window, {
      __voiceMic: {
        state: mic,
        speak(ms: number) {
          mic.level = 0.6;
          setTimeout(() => (mic.level = 0), ms);
        },
        ask() {
          prompt = new Promise<void>((resolve) =>
            Object.assign(window, { __allowMic: resolve }),
          );
        },
      },
    });
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: async () => {
          if (prompt) await prompt;
          mic.acquired++;
          const context = new AudioContext();
          await context.resume();
          const tone = context.createOscillator();
          tone.frequency.value = 300;
          const gain = context.createGain();
          gain.gain.value = 0;
          const out = context.createMediaStreamDestination();
          tone.connect(gain).connect(out);
          tone.start();
          const timer = setInterval(() => (gain.gain.value = mic.level), 10);
          for (const track of out.stream.getTracks()) {
            // Held here: WebKit forgets a replaced stop() once nothing holds the track.
            held.push(track);
            const stop = track.stop.bind(track);
            track.stop = () => {
              mic.stopped++;
              clearInterval(timer);
              stop();
              void context.close();
            };
          }
          return out.stream;
        },
      },
    });
  });
});

// A test that stops early still ends its voice session, so the next can start one.
test.afterEach(async ({ page }) => {
  const bar = page.getByRole('region', { name: 'Voice conversation' });
  if (await bar.isVisible().catch(() => false))
    await bar
      .getByRole('button', { name: 'End voice' })
      .click()
      .catch(() => undefined);
});

async function startVoice(page: Page) {
  await page.getByRole('button', { name: 'Talk', exact: true }).click();
  const item = page.getByRole('menuitem', { name: 'Talk with Row-Bot' });
  if (await item.isVisible().catch(() => false)) await item.click();
  return page.getByRole('region', { name: 'Voice conversation' });
}

test('Talk starts again at once after the network ended it, while the server still holds the lost one (U198)', async ({
  page,
}, info) => {
  let down = false;
  let startOutage = () => {};
  const outage = new Promise<void>((resolve) => (startOutage = resolve));
  // An open stream outlives a route change, so its first request waits for the outage.
  await page.route(
    (url) => url.pathname.startsWith('/api/v1/'),
    async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (!down && path === '/api/v1/events') await outage;
      // The lost Talk's stop never comes, not even late.
      if (down || /\/voice\/talk\/[^/]+\/stop$/.test(path))
        await route.abort('internetdisconnected').catch(() => undefined);
      else await route.continue().catch(() => undefined);
    },
  );
  const connections: WebSocketRoute[] = [];
  await page.routeWebSocket(/\/api\/v1\/voice\/stream$/, (socket) => {
    const server = socket.connectToServer();
    socket.onMessage((message) => server.send(message));
    server.onMessage((message) => socket.send(message));
    // The server never hears that the page's end is gone.
    socket.onClose(() => undefined);
    server.onClose(() => void socket.close());
    connections.push(socket);
  });
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature: 'Failed to load resource: net::ERR_INTERNET_DISCONNECTED',
      count: 60,
      upTo: true,
      owner: 'U198 voice after the network went',
      fixture: 'page.route refuses /api/v1/ for the outage',
    }),
  });
  await newConversation(page);
  const bar = await startVoice(page);
  await expect(bar).toHaveAttribute('data-state', 'listening');

  down = true;
  startOutage();
  await connections[0].close();
  await expect(page.locator('.reconnecting-notice')).toBeVisible({
    timeout: 15_000,
  });
  await expect(bar).toBeHidden();

  down = false;
  await expect(page.locator('.reconnecting-notice')).toHaveCount(0, {
    timeout: 30_000,
  });
  await startVoice(page);
  await expect(bar).toHaveAttribute('data-state', 'listening');
  expect(connections).toHaveLength(2);
  await bar.getByRole('button', { name: 'End voice' }).click();
  await expect(bar).toBeHidden();
});

test('a spoken turn reaches the chat, is answered aloud, and ending releases the microphone', async ({
  page,
}, info) => {
  const id = await newConversation(page);
  const bar = await startVoice(page);
  await expect(bar).toHaveAttribute('data-state', 'listening');
  await page.evaluate(() =>
    (
      window as unknown as { __voiceMic: { speak(ms: number): void } }
    ).__voiceMic.speak(900),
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
  await expect(bar).toHaveAttribute('data-state', 'thinking');
  await releaseProducer(
    page,
    (await fixtureState(page)).calls.find(
      (call) => call.conversation_id === id,
    )!,
  );
  const log = page.getByRole('log', { name: 'Conversation' });
  await expect(log).toContainText("What's on my calendar today?");
  await expect(log).toContainText('Synthetic stream settled.');
  await expect(bar).toContainText('Synthetic stream settled.');
  // The bar sits in the layout above the composer: the newest message stays
  // in view above it, and nothing in the chat is hidden behind it.
  const newest = log.getByText('Synthetic stream settled.').last();
  await expect(newest).toBeInViewport();
  const message = (await newest.boundingBox())!;
  const barBox = (await bar.boundingBox())!;
  const transcript = (await log.boundingBox())!;
  expect(message.y + message.height).toBeLessThanOrEqual(barBox.y);
  expect(transcript.y + transcript.height).toBeLessThanOrEqual(barBox.y + 1);
  await screenshot(page, info, 'row-bot-voice-answered');
  await accessibility(page, info, 'row-bot-voice-answered');
  await expect(bar).toHaveAttribute('data-state', 'listening', {
    timeout: 20_000,
  });
  await bar.getByRole('button', { name: 'End voice' }).click();
  await expect(bar).toBeHidden();
  await expect
    .poll(() =>
      page.evaluate(() => {
        const mic = (
          window as unknown as {
            __voiceMic: { state: { acquired: number; stopped: number } };
          }
        ).__voiceMic.state;
        return mic.acquired - mic.stopped;
      }),
    )
    .toBe(0);
});

for (const [size, width, height, scheme] of [
  ['desktop', 1440, 900, 'light'],
  ['phone', 390, 844, 'dark'],
] as const) {
  test(`a first Talk waiting on the microphone prompt says so, then starts once it is allowed (VF4, ${size})`, async ({
    page,
  }, info) => {
    await page.setViewportSize({ width, height });
    await page.emulateMedia({ colorScheme: scheme });
    await newConversation(page);
    await page.evaluate(() =>
      (window as unknown as { __voiceMic: { ask(): void } }).__voiceMic.ask(),
    );
    const bar = await startVoice(page);
    const notice = bar.getByRole('status').filter({
      hasText: 'Waiting for the microphone.',
    });
    await expect(notice).toContainText(
      'Allow it in the prompt, which may be near the top of this window.',
    );
    await expect(bar).toHaveAttribute('data-state', 'connecting');
    await screenshot(page, info, `voice-mic-prompt-${size}-${scheme}`);
    // Allowed after a wait: the call starts on a fresh ticket.
    await page.waitForTimeout(2000);
    await page.evaluate(() =>
      (window as unknown as { __allowMic(): void }).__allowMic(),
    );
    await expect(bar).toHaveAttribute('data-state', 'listening');
    await expect(notice).toHaveCount(0);
  });
}

test('Talk comes back each time its connection drops, also after seconds without a network (U198)', async ({
  page,
}, info) => {
  const connections: WebSocketRoute[] = [];
  await page.routeWebSocket(/\/api\/v1\/voice\/stream$/, (socket) => {
    socket.connectToServer();
    connections.push(socket);
  });
  await newConversation(page);
  const bar = await startVoice(page);
  await expect(bar).toHaveAttribute('data-state', 'listening');
  // Dropped, back, and dropped again within a second or two.
  for (const back of [2, 3]) {
    await connections.at(-1)!.close();
    await expect.poll(() => connections.length).toBe(back);
    await expect(bar).toHaveAttribute('data-state', 'listening');
  }
  // No network for a moment: the page can't ask for its new ticket either.
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      signature: 'Failed to load resource: net::ERR_INTERNET_DISCONNECTED',
      count: 10,
      upTo: true,
      owner: 'U198 voice without a network',
      fixture: 'page.route refuses the voice ticket for some seconds',
    }),
  });
  const ticket = /\/voice\/talk\/[^/]+\/ticket$/;
  await page.route(ticket, (route) => route.abort('internetdisconnected'));
  await connections.at(-1)!.close();
  await expect(bar).toHaveAttribute('data-state', 'connecting');
  await screenshot(page, info, 'voice-connecting-again');
  await page.waitForTimeout(3000);
  await expect(bar).toHaveAttribute('data-state', 'connecting');
  await page.unroute(ticket);
  await expect(bar).toHaveAttribute('data-state', 'listening', {
    timeout: 15_000,
  });
  expect(connections).toHaveLength(4);
  await bar.getByRole('button', { name: 'End voice' }).click();
  await expect(bar).toBeHidden();
});

/** The bar's look in every state, from a scripted socket (no host engine). */
const STATES = [
  { name: 'connecting', events: [] },
  {
    name: 'listening',
    events: [{ type: 'state', state: 'listening', muted: false }],
  },
  {
    // A streaming speech model's live caption while the person speaks.
    name: 'listening',
    shot: 'hearing',
    events: [
      {
        type: 'caption',
        role: 'user',
        text: 'What’s on my calendar',
        final: false,
      },
    ],
  },
  {
    name: 'thinking',
    events: [
      {
        type: 'caption',
        role: 'user',
        text: 'What’s on my calendar today?',
        final: true,
      },
      { type: 'state', state: 'thinking', muted: false },
    ],
  },
  {
    name: 'speaking',
    events: [
      {
        type: 'caption',
        role: 'assistant',
        text: 'You have two meetings, and the first is at ten.',
        segment: 1,
        sample_rate: 24000,
        final: true,
      },
      { type: 'state', state: 'speaking', muted: false },
    ],
    audio: 1,
  },
  {
    name: 'waiting',
    events: [{ type: 'state', state: 'waiting', muted: false }],
  },
  { name: 'muted', events: [{ type: 'state', state: 'muted', muted: true }] },
  {
    name: 'paused',
    events: [{ type: 'state', state: 'paused', muted: false }],
  },
] as const;

function audioFrame(segment: number) {
  const pcm = new Int16Array(24000 * 3);
  for (let i = 0; i < pcm.length; i++)
    pcm[i] = Math.round(Math.sin(i / 20) * 1500);
  const out = Buffer.alloc(5 + pcm.byteLength);
  out.writeUInt8(1, 0);
  out.writeUInt32LE(segment, 1);
  Buffer.from(pcm.buffer).copy(out, 5);
  return out;
}

for (const viewport of [
  { label: 'desktop', width: 1280, height: 800 },
  { label: 'phone', width: 375, height: 812 },
])
  for (const scheme of ['light', 'dark'] as const)
    test(`the voice bar in every state · ${viewport.label} · ${scheme}`, async ({
      page,
    }, info) => {
      await page.setViewportSize({
        width: viewport.width,
        height: viewport.height,
      });
      await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
      let server: WebSocketRoute | null = null;
      await page.routeWebSocket(/\/api\/v1\/voice\/stream$/, (socket) => {
        server = socket;
        socket.onMessage(() => undefined);
      });
      await newConversation(page);
      // The page's own theme setting follows the system scheme by default.
      const bar = await startVoice(page);
      await expect(bar).toBeVisible();
      await expect.poll(() => server !== null).toBe(true);
      for (const state of STATES) {
        for (const event of state.events) server!.send(JSON.stringify(event));
        if ('audio' in state) server!.send(audioFrame(state.audio));
        await expect(bar).toHaveAttribute('data-state', state.name);
        // Row-Bot's caption shows as its words start playing.
        if (state.name === 'speaking')
          await expect(bar).toContainText('You have two meetings');
        if ('shot' in state)
          await expect(bar).toContainText('What’s on my calendar');
        await screenshot(
          page,
          info,
          `voice-bar-${viewport.label}-${scheme}-${'shot' in state ? state.shot : state.name}`,
        );
      }
      if (viewport.label === 'phone') {
        server!.send(
          JSON.stringify({ type: 'state', state: 'listening', muted: false }),
        );
        await bar.getByRole('button', { name: 'Full screen' }).click();
        await expect(bar).toHaveAttribute('data-focus', 'true');
        await screenshot(
          page,
          info,
          `voice-bar-${viewport.label}-${scheme}-focus`,
        );
        await accessibility(
          page,
          info,
          `voice-bar-${viewport.label}-${scheme}-focus`,
        );
      } else
        await accessibility(
          page,
          info,
          `voice-bar-${viewport.label}-${scheme}`,
        );
      // Ending stops the host's voice lease for the next test.
      await bar.getByRole('button', { name: 'End voice' }).click();
      await expect(bar).toBeHidden();
    });

/*
 * While Row-Bot works (V3): its progress line, a waiting approval (one voice may
 * answer, one only a tap may) beside the real card, and on the phone the newest
 * result in the focus view. The turn is the fixture's; the socket is scripted.
 */
for (const viewport of [
  { label: 'desktop', width: 1280, height: 800 },
  { label: 'phone', width: 375, height: 812 },
])
  for (const scheme of ['light', 'dark'] as const)
    test(`the voice bar while Row-Bot works · ${viewport.label} · ${scheme}`, async ({
      page,
    }, info) => {
      await page.setViewportSize({
        width: viewport.width,
        height: viewport.height,
      });
      await page.emulateMedia({ colorScheme: scheme, reducedMotion: 'reduce' });
      let server: WebSocketRoute | null = null;
      await page.routeWebSocket(/\/api\/v1\/voice\/stream$/, (socket) => {
        server = socket;
        socket.onMessage(() => undefined);
      });
      await newConversation(page);
      const bar = await startVoice(page);
      await expect.poll(() => server !== null).toBe(true);
      const send = (event: Record<string, unknown>) =>
        server!.send(JSON.stringify(event));
      send({ type: 'state', state: 'listening', muted: false });
      const say = async (text: string) => {
        await bar.getByRole('button', { name: 'Type instead' }).click();
        await composer(page).fill(text);
        await page.getByRole('button', { name: 'Send', exact: true }).click();
        await bar.getByRole('button', { name: 'Hide the keyboard' }).click();
      };
      await say('Make a picture and tidy my drafts, voice work fixture');
      const log = page.getByRole('log', { name: 'Conversation' });
      const card = page.getByRole('complementary', {
        name: /^Approval required/,
      });
      await expect(card).toBeVisible();
      await expect(log.locator('[data-media-ref]').first()).toBeVisible();
      send({
        type: 'caption',
        role: 'assistant',
        text: 'Making the picture…',
        segment: 1,
        sample_rate: 24000,
        kind: 'progress',
        final: true,
      });
      send({ type: 'state', state: 'speaking', muted: false });
      server!.send(audioFrame(1));
      await expect(
        bar.getByText('Making the picture…').locator('..'),
      ).toHaveAttribute('data-kind', 'progress');
      await screenshot(
        page,
        info,
        `voice-work-${viewport.label}-${scheme}-progress`,
      );
      send({ type: 'state', state: 'waiting', muted: false });
      send({
        type: 'approval',
        approval_id: 'approval-move',
        card: { action_label: 'workspace_move_file', question: '' },
        voice: true,
      });
      await expect(bar).toContainText('Say yes or no, or tap the card');
      // The bar names it exactly as its card does.
      await expect(card).toContainText('Move a file?');
      await expect(bar).toContainText('Move a file?');
      await screenshot(
        page,
        info,
        `voice-work-${viewport.label}-${scheme}-approval-voice`,
      );
      if (viewport.label === 'phone') {
        await bar.getByRole('button', { name: 'Full screen' }).click();
        await expect(bar).toHaveAttribute('data-focus', 'true');
        await expect(
          bar.getByRole('button', { name: /lighthouse at dawn/i }),
        ).toBeVisible();
        await screenshot(
          page,
          info,
          `voice-work-${viewport.label}-${scheme}-focus-result`,
        );
        await accessibility(
          page,
          info,
          `voice-work-${viewport.label}-${scheme}-focus-result`,
        );
        // Its card is behind the focus view: the bar's pointer leaves focus for it.
        await bar.getByRole('button', { name: 'Show the approval' }).click();
        await expect(bar).not.toHaveAttribute('data-focus');
      }
      // Denied on its card, then a turn whose card asks to delete.
      await card.getByRole('button', { name: 'Deny', exact: true }).click();
      await expect(card).toBeHidden();
      await say('Delete the old draft, voice work fixture');
      await expect(card).toContainText(/delete/i);
      send({
        type: 'approval',
        approval_id: 'approval-delete',
        card: { action_label: 'workspace_file_delete', question: '' },
        voice: false,
      });
      await expect(bar).toContainText('Needs a tap on Approve');
      await screenshot(
        page,
        info,
        `voice-work-${viewport.label}-${scheme}-approval-tap`,
      );
      if (viewport.label === 'desktop')
        await accessibility(
          page,
          info,
          `voice-work-${viewport.label}-${scheme}-approval`,
        );
      await bar.getByRole('button', { name: 'End voice' }).click();
      await expect(bar).toBeHidden();
    });
