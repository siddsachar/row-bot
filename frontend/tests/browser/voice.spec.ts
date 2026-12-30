import { accessibility, expect, screenshot, test } from './evidence';
import { fixtureHeaders } from './surface-helpers';
import {
  blockFixtureServiceWorkers,
  composer,
  fixtureState,
  newConversation,
  releaseProducer,
} from './unified-helpers';

// Dictate and Talk as a computer's composer shows them; a phone's are
// phone-composer-controls.spec's.
test.skip(
  ({ hasTouch }) => hasTouch,
  'Desktop composer; the phone has its own spec',
);

test.beforeEach(async ({ context, page }) => {
  await blockFixtureServiceWorkers(context);
  await page.addInitScript(() => {
    const audit = {
      acquired: 0,
      stopped: 0,
      denied: false,
      played: 0,
      sent: [] as string[],
      peerClosed: 0,
    };
    Object.assign(window, { __voiceFixture: audit });
    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: async () => {
          if (audit.denied)
            throw new DOMException('Synthetic denial', 'NotAllowedError');
          audit.acquired++;
          let stopped = false;
          return {
            getTracks: () => [
              {
                stop: () => {
                  if (!stopped) audit.stopped++;
                  stopped = true;
                },
              },
            ],
          };
        },
      },
    });
    class SyntheticRecorder {
      static isTypeSupported() {
        return true;
      }
      state = 'inactive';
      ondataavailable?: (event: { data: Blob }) => void;
      onstop?: () => void;
      start() {
        this.state = 'recording';
      }
      stop() {
        if (this.state !== 'recording') return;
        this.state = 'inactive';
        this.ondataavailable?.({
          data: new Blob(['synthetic browser audio'], { type: 'audio/webm' }),
        });
        this.onstop?.();
      }
    }
    Object.defineProperty(window, 'MediaRecorder', {
      configurable: true,
      value: SyntheticRecorder,
    });
    Object.defineProperty(window, 'AudioContext', {
      configurable: true,
      value: undefined,
    });
    class SyntheticAudio {
      onended?: () => void;
      onerror?: () => void;
      pause() {}
      async play() {
        audit.played++;
        queueMicrotask(() => this.onended?.());
      }
    }
    Object.defineProperty(window, 'Audio', {
      configurable: true,
      value: SyntheticAudio,
    });
    class SyntheticPeer {
      listeners = new Map<string, (event?: unknown) => void>();
      constructor() {
        Object.assign(window, { __voicePeer: this });
      }
      addTrack() {}
      close() {
        audit.peerClosed++;
      }
      createDataChannel() {
        return {
          readyState: 'open',
          addEventListener: (name: string, fn: (event?: unknown) => void) =>
            this.listeners.set(name, fn),
          send: (value: string) => audit.sent.push(value),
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
      deliver(payload: unknown) {
        this.listeners.get('message')?.({ data: JSON.stringify(payload) });
      }
    }
    Object.defineProperty(window, 'RTCPeerConnection', {
      configurable: true,
      value: SyntheticPeer,
    });
  });
});

test('Live voice (OpenAI) runs in the voice bar, exchanges through the host and answers its consult', async ({
  page,
}, info) => {
  const remote: string[] = [];
  page.on('request', (request) => {
    if (request.url().startsWith('https://api.openai.com/'))
      remote.push(request.url());
  });
  const id = await newConversation(page);
  await composer(page).fill('Retain the realtime draft.');
  await page.getByRole('button', { name: 'Talk', exact: true }).click();
  await page.getByRole('menuitem', { name: 'OpenAI Realtime' }).click();
  await page
    .getByRole('region', { name: 'Live voice' })
    .getByRole('button', { name: 'Start OpenAI Realtime' })
    .click();
  const bar = page.getByRole('region', { name: 'Voice conversation' });
  await expect(bar).toContainText('OpenAI Realtime · Listening');
  await screenshot(page, info, 'realtime-listening-unified-conversation');
  await accessibility(page, info, 'realtime-listening-unified-conversation');
  await page.evaluate(() => {
    const peer = (
      window as unknown as { __voicePeer: { deliver(payload: unknown): void } }
    ).__voicePeer;
    peer.deliver({
      type: 'response.output_item.done',
      response_id: 'response-one',
      item: {
        type: 'function_call',
        call_id: 'call-one',
        name: 'row_bot_agent_consult',
        arguments: '{"request":"Explain this synthetic fixture"}',
      },
    });
  });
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
  await expect(page.getByRole('log', { name: 'Conversation' })).toContainText(
    'Synthetic stream settled.',
  );
  await expect
    .poll(() =>
      page.evaluate(() =>
        (
          window as unknown as { __voiceFixture: { sent: string[] } }
        ).__voiceFixture.sent.join('\n'),
      ),
    )
    .toContain('Synthetic stream settled.');
  await bar.getByRole('button', { name: 'End voice' }).click();
  await expect(bar).toHaveCount(0);
  await expect(composer(page)).toHaveValue('Retain the realtime draft.');
  await expect(composer(page)).toHaveCount(1);
  expect(remote).toEqual([]);
  await expect
    .poll(() =>
      page.evaluate(() => {
        const value = (
          window as unknown as {
            __voiceFixture: { acquired: number; stopped: number };
          }
        ).__voiceFixture;
        return value.acquired - value.stopped;
      }),
    )
    .toBe(0);
  await screenshot(page, info, 'realtime-final-response-in-chat');
});

test('Dictation appends to the current draft once and cancellation releases browser capture', async ({
  page,
}, info) => {
  await newConversation(page);
  const before = await fixtureState(page);
  await composer(page).fill('Typed before recording.');
  await page.getByRole('button', { name: 'Dictate', exact: true }).click();
  await expect(
    page.getByRole('button', { name: 'Finish dictation', exact: true }),
  ).toBeVisible();
  await composer(page).fill('Edited while recording.');
  await screenshot(page, info, 'dictation-recording');
  await accessibility(page, info, 'dictation-recording');
  await page
    .getByRole('button', { name: 'Finish dictation', exact: true })
    .click();
  await expect(composer(page)).toHaveValue(
    'Edited while recording. Browser dictated fixture text.',
  );
  await expect(
    page.getByRole('button', { name: 'Dictate', exact: true }),
  ).toBeEnabled();
  await expect
    .poll(() =>
      page.evaluate(
        () =>
          (window as unknown as { __voiceFixture: { stopped: number } })
            .__voiceFixture.stopped,
      ),
    )
    .toBe(1);
  await page.getByRole('button', { name: 'Dictate', exact: true }).click();
  await expect(
    page.getByRole('button', { name: 'Finish dictation', exact: true }),
  ).toBeVisible();
  await page
    .getByRole('button', { name: 'Cancel dictation', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: 'Dictate', exact: true }),
  ).toBeEnabled();
  await expect(composer(page)).toHaveValue(
    'Edited while recording. Browser dictated fixture text.',
  );
  await expect(composer(page)).toHaveCount(1);
  expect(
    await page.evaluate(
      () =>
        (
          window as unknown as {
            __voiceFixture: { acquired: number; stopped: number };
          }
        ).__voiceFixture,
    ),
  ).toMatchObject({ acquired: 2, stopped: 2 });
  expect((await fixtureState(page)).calls).toHaveLength(before.calls.length);
  await screenshot(page, info, 'dictation-draft-retained');
});

test('Denied browser microphone permission keeps the draft and permits recovery', async ({
  page,
}) => {
  await newConversation(page);
  await composer(page).fill('Keep this draft.');
  await page.evaluate(() => {
    (
      window as unknown as { __voiceFixture: { denied: boolean } }
    ).__voiceFixture.denied = true;
  });
  await page.getByRole('button', { name: 'Dictate', exact: true }).click();
  await expect(
    page
      .getByRole('alert')
      .filter({ hasText: 'Microphone permission was denied' }),
  ).toBeVisible();
  await expect(
    page.getByRole('button', { name: 'Dictate', exact: true }),
  ).toBeEnabled();
  await expect(composer(page)).toHaveValue('Keep this draft.');
  await page.evaluate(() => {
    (
      window as unknown as { __voiceFixture: { denied: boolean } }
    ).__voiceFixture.denied = false;
  });
  await page.getByRole('button', { name: 'Dictate', exact: true }).click();
  await expect(
    page.getByRole('button', { name: 'Finish dictation', exact: true }),
  ).toBeVisible();
  await page
    .getByRole('button', { name: 'Cancel dictation', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: 'Dictate', exact: true }),
  ).toBeEnabled();
});

test('Talk without the voice it answers in names it, and makes way for Dictate (5.5.2 T31)', async ({
  page,
}, info) => {
  const needs =
    'Row-Bot needs the Kokoro voice to answer you. Set it up in Voice settings.';
  const missing = async (code: string) =>
    expect(
      (
        await page.request.post(`/__voice_needs_fixture/${code}`, {
          headers: fixtureHeaders(),
        })
      ).ok(),
    ).toBe(true);
  info.annotations.push({
    type: 'expected-console-error',
    description: JSON.stringify({
      owner: 'ConversationVoice',
      fixture: 'voice_needs_fixture refuses two starts of Talk',
      signature:
        'Failed to load resource: the server responded with a status of 409 (Conflict)',
      count: 2,
    }),
  });
  await missing('kokoro_model_missing');
  try {
    await newConversation(page);
    const talk = page.getByRole('button', { name: 'Talk', exact: true });
    const row = page.getByRole('menuitem', { name: /Talk with Row-Bot/ });
    const note = page.getByRole('alert').filter({ hasText: needs });
    await talk.click();
    await expect(row).toContainText(needs);
    await row.click();
    await expect(note).toBeVisible();

    // Dictate works without that voice: the note goes, and its own line shows.
    await page.getByRole('button', { name: 'Dictate', exact: true }).click();
    await expect(page.getByText(/^Listening\./)).toBeVisible();
    await expect(note).toHaveCount(0);
    await page
      .getByRole('button', { name: 'Finish dictation', exact: true })
      .click();
    await expect(composer(page)).toHaveValue('Browser dictated fixture text.');
    await expect(note).toHaveCount(0);

    await talk.click();
    await row.click();
    await note.getByRole('button', { name: 'Open Voice settings' }).click();
    await expect(page).toHaveURL(/\/settings\/voice#voice-setup$/);
    await expect(
      page.getByRole('heading', { name: 'Voice', exact: true }),
    ).toBeVisible();

    // Installed there: the chat offers Talk again.
    await missing('nothing');
    await page.goBack();
    await talk.click();
    await expect(row).toBeVisible();
    await expect(row).not.toContainText(needs);
  } finally {
    await missing('nothing');
  }
});

test.describe('a Talk that can’t start, on a desktop', () => {
  test.skip(({ hasTouch }) => hasTouch, 'The phone has its own spec');
  for (const theme of ['light', 'dark'] as const)
    test(`a Talk that can't start says why when clicked, not only on hover (${theme})`, async ({
      page,
    }, info) => {
      // A host with no Talk and no Live voice: Talk is the one button.
      await page.route('**/voice/dictation/capability', async (route) => {
        const response = await route.fetch();
        const view = await response.json();
        await route.fulfill({
          response,
          json: {
            ...view,
            talk_available: false,
            talk_reason: 'host_unavailable',
            live_providers: [],
          },
        });
      });
      await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
      await newConversation(page);
      const talk = page.getByRole('button', { name: 'Talk', exact: true });
      await expect(talk).toHaveAttribute(
        'title',
        'Talk isn’t available in this Row-Bot. Restart Row-Bot to try again.',
      );
      // Playwright waits for an aria-disabled control to enable; a click does not.
      await talk.click({ force: true });
      const why = page.getByRole('alert');
      await expect(why).toHaveText(
        'Talk isn’t available in this Row-Bot. Restart Row-Bot to try again.',
      );
      // Just above the composer, by Talk: never on its border.
      const note = (await why.boundingBox())!;
      const frame = (await page.locator('.composer').boundingBox())!;
      const talkBox = (await talk.boundingBox())!;
      expect(note.y + note.height).toBeLessThan(frame.y);
      expect(note.x + note.width).toBeGreaterThanOrEqual(talkBox.x);
      await screenshot(page, info, `desktop-talk-why-${theme}`);
      // The next click anywhere puts it away.
      await page.mouse.click(10, 10);
      await expect(why).toHaveCount(0);
    });
});
