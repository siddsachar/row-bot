import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { VoiceSocket } from '../../api/types';
import { VoiceSession } from './voice-session';
import { FakeAudio, FakeSocket } from './voice-test-fakes';

/** Talk on a phone between two networks (U198): a lost connection is tried again for some 20 seconds. */

const SECOND = 1000;
const wait = (ms: number) => vi.advanceTimersByTimeAsync(ms);
const noNetwork = () => new TypeError('Failed to fetch');
const goesOnline = () => window.dispatchEvent(new Event('online'));

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

async function talking() {
  const sockets: FakeSocket[] = [];
  const audio = new FakeAudio();
  let tickets = 0;
  const deps = {
    openSocket: vi.fn(() => {
      sockets.push(new FakeSocket());
      return sockets.at(-1) as unknown as VoiceSocket;
    }),
    ticket: vi.fn(async () => `ticket-${++tickets}`),
    stop: vi.fn(async () => undefined),
    audio,
  };
  const session = new VoiceSession(deps, 'ticket-0');
  const voice = {
    session,
    sockets,
    audio,
    deps,
    last: () => sockets.at(-1)!,
    /** The connections that are open or opening now. */
    open: () => sockets.filter((socket) => socket.readyState < 2),
    listens() {
      voice.last().open();
      voice.last().emit({ type: 'ready', output_sample_rate: 24000 });
      voice.last().emit({ type: 'state', state: 'listening', muted: false });
    },
    away: () =>
      deps.ticket.mockImplementation(() => Promise.reject(noNetwork())),
    back: () =>
      deps.ticket.mockImplementation(async () => `ticket-${++tickets}`),
    speaks() {
      const frame = new ArrayBuffer(640);
      audio.capture!.frame(frame);
      return frame;
    },
    orb: () => session.getSnapshot().orb,
    error: () => session.getSnapshot().error,
  };
  await session.start();
  voice.listens();
  return voice;
}

it.each([1, 3, 6, 12])(
  'a connection that drops again %i s after it came back comes back again',
  async (seconds) => {
    const voice = await talking();
    for (let drop = 1; drop <= 5; drop++) {
      await wait(seconds * SECOND);
      voice.last().drop();
      expect(voice.orb()).toBe('connecting');
      for (let waited = 0; waited < 5 && !voice.open().length; waited++)
        await wait(SECOND);
      expect(voice.sockets).toHaveLength(drop + 1);
      voice.listens();
      expect(voice.orb()).toBe('listening');
    }
    await voice.session.end();
  },
);

it('a phone without a network for some seconds goes on talking once it has one', async () => {
  const voice = await talking();
  voice.away();
  voice.last().drop();
  await wait(9 * SECOND);
  expect(voice.orb()).toBe('connecting');
  expect(voice.sockets).toHaveLength(1);
  voice.back();
  await wait(5 * SECOND);
  expect(voice.sockets).toHaveLength(2);
  voice.listens();
  expect(voice.orb()).toBe('listening');
  expect(voice.deps.stop).not.toHaveBeenCalled();
  await voice.session.end();
});

it('tries with growing pauses and says voice disconnected after some 20 seconds', async () => {
  const voice = await talking();
  const lost = Date.now();
  const at: number[] = [];
  voice.deps.ticket.mockImplementation(() => {
    at.push((Date.now() - lost) / SECOND);
    return Promise.reject(noNetwork());
  });
  voice.last().drop();
  await wait(19 * SECOND);
  expect(voice.orb()).toBe('connecting');
  await wait(2 * SECOND);
  expect(at).toEqual([0, 1, 3, 6, 10, 15, 20]);
  expect(voice.orb()).toBe('ended');
  expect(voice.error()).toBe('Voice disconnected.');
  expect(voice.deps.stop).toHaveBeenCalledTimes(1);
  await wait(60 * SECOND);
  expect(at).toHaveLength(7);
});

it('tries at once when the browser is online again', async () => {
  const voice = await talking();
  voice.away();
  voice.last().drop();
  await wait(6.5 * SECOND); // The next try is at 10 s.
  voice.back();
  goesOnline();
  await wait(0);
  expect(voice.sockets).toHaveLength(2);
  voice.listens();
  await wait(0);
  goesOnline(); // It works: nothing to try.
  await wait(30 * SECOND);
  expect(voice.sockets).toHaveLength(2);
  expect(voice.orb()).toBe('listening');
  await voice.session.end();
});

it('an outage has its whole time again after voice worked in between', async () => {
  const voice = await talking();
  for (let outage = 1; outage <= 2; outage++) {
    voice.away();
    voice.last().drop();
    await wait(16 * SECOND);
    voice.back();
    await wait(5 * SECOND);
    voice.listens();
    expect(voice.orb()).toBe('listening');
    await wait(6 * SECOND);
  }
  await voice.session.end();
});

it('a host that lets go of every connection at once is not asked for ever', async () => {
  const voice = await talking();
  voice.last().drop();
  for (let second = 0; second < 120 && voice.orb() !== 'ended'; second++) {
    await wait(SECOND);
    if (voice.open().length) {
      voice.listens();
      voice.last().drop();
    }
  }
  expect(voice.orb()).toBe('ended');
  expect(voice.sockets.length).toBeLessThan(15);
});

it('never has two connections at a time, and one given up on is not heard', async () => {
  const voice = await talking();
  voice.last().drop();
  await wait(0);
  const stuck = voice.last(); // Opening, on a network that is gone.
  await wait(6.5 * SECOND);
  expect(voice.sockets).toHaveLength(3);
  expect(voice.open()).toEqual([voice.last()]);
  goesOnline();
  await wait(0);
  expect(voice.sockets).toHaveLength(4);
  expect(voice.open()).toEqual([voice.last()]);
  stuck.emit({ type: 'state', state: 'listening', muted: false });
  stuck.onopen?.();
  expect(voice.orb()).toBe('connecting');
  expect(stuck.sent).toEqual([]);
  voice.listens();
  expect(voice.orb()).toBe('listening');
  await voice.session.end();
  expect(voice.open()).toEqual([]);
});

it('a ticket that comes after its try was given up opens nothing', async () => {
  const voice = await talking();
  const slow: ((ticket: string) => void)[] = [];
  voice.deps.ticket.mockImplementation(
    () => new Promise((resolve) => slow.push(resolve)),
  );
  voice.last().drop();
  await wait(5 * SECOND); // Given up; the next asks a second later.
  await wait(SECOND);
  expect(slow).toHaveLength(2);
  slow[0]('late');
  await wait(0);
  expect(voice.sockets).toHaveLength(1);
  slow[1]('in-time');
  await wait(0);
  expect(voice.sockets).toHaveLength(2);
  voice.listens();
  expect(voice.last().json()[0]).toEqual({ type: 'hello', ticket: 'in-time' });
  await voice.session.end();
});

it('a host that is slow to load its speech models is waited for', async () => {
  const voice = await talking();
  voice.last().drop();
  await wait(0);
  voice.last().open();
  await wait(15 * SECOND);
  expect(voice.sockets).toHaveLength(2);
  voice.last().emit({ type: 'state', state: 'listening', muted: false });
  expect(voice.orb()).toBe('listening');
  await voice.session.end();
});

it('End voice stops the tries at once', async () => {
  const voice = await talking();
  voice.away();
  voice.last().drop();
  await wait(2 * SECOND);
  const asked = voice.deps.ticket.mock.calls.length;
  await voice.session.end();
  expect(voice.orb()).toBe('ended');
  expect(voice.error()).toBe('');
  voice.back();
  goesOnline();
  await wait(60 * SECOND);
  expect(voice.deps.ticket).toHaveBeenCalledTimes(asked);
  expect(voice.sockets).toHaveLength(1);
});

it('a ticket on its way when voice ends opens nothing', async () => {
  const voice = await talking();
  let arrives = (_ticket: string) => {};
  voice.deps.ticket.mockImplementation(
    () => new Promise((resolve) => (arrives = resolve)),
  );
  voice.last().drop();
  await voice.session.end();
  arrives('late');
  await wait(30 * SECOND);
  expect(voice.sockets).toHaveLength(1);
});

it('sound from the gap is neither sent nor kept', async () => {
  const voice = await talking();
  voice.away();
  voice.last().drop();
  voice.speaks();
  await wait(2 * SECOND);
  voice.back();
  await wait(2 * SECOND);
  voice.speaks();
  voice.last().open();
  voice.speaks();
  voice.last().emit({ type: 'state', state: 'listening', muted: false });
  const heard = voice.speaks();
  const sounds = voice.sockets.flatMap((socket) =>
    socket.sent.filter((item) => item instanceof ArrayBuffer),
  );
  expect(sounds).toHaveLength(1);
  expect(sounds[0]).toBe(heard);
  await voice.session.end();
});

it('mute and a held button are told to the connection a second drop brings', async () => {
  const voice = await talking();
  for (let drop = 1; drop <= 2; drop++) {
    await wait(6 * SECOND);
    voice.last().drop();
    voice.session.setMuted(true);
    voice.session.hold(true);
    await wait(0);
    voice.listens();
    expect(voice.last().json().slice(1, 3)).toEqual([
      { type: 'mute', muted: true },
      { type: 'hold', held: true },
    ]);
    expect(voice.orb()).toBe('muted');
  }
  await voice.session.end();
});

it.each([
  [
    'signed out',
    { code: 'session_expired', status: 401 },
    'Your session ended. Reconnect to continue.',
  ],
  [
    'voice taken by another page, or over',
    { code: 'voice_session_expired', status: 410 },
    'This voice session ended. Start Talk again.',
  ],
  [
    'every voice is taken',
    { code: 'voice_session_limit', status: 429 },
    'Voice is already in use in another window.',
  ],
  [
    'the chat is being deleted',
    { code: 'conversation_deleting', status: 409 },
    'This conversation is being deleted.',
  ],
])(
  '%s: voice ends with those words, without another try',
  async (_why, refused, words) => {
    const voice = await talking();
    voice.deps.ticket.mockImplementation(() => Promise.reject(refused));
    voice.last().drop();
    await wait(0);
    expect(voice.orb()).toBe('ended');
    expect(voice.error()).toBe(words);
    await wait(60 * SECOND);
    expect(voice.deps.ticket).toHaveBeenCalledTimes(1);
  },
);

it.each([
  ['busy for a moment', { code: 'rate_limited', status: 429 }],
  [
    'restarting behind its proxy',
    { code: 'dependency_unavailable', status: 502 },
  ],
])('a host %s is asked again', async (_why, refused) => {
  const voice = await talking();
  voice.deps.ticket.mockImplementationOnce(() => Promise.reject(refused));
  voice.last().drop();
  await wait(SECOND);
  expect(voice.sockets).toHaveLength(2);
  voice.listens();
  expect(voice.orb()).toBe('listening');
  await voice.session.end();
});

it('this page’s own earlier try that still holds voice is waited out, never called another window', async () => {
  const voice = await talking();
  voice.last().drop();
  await wait(0);
  voice.last().open();
  voice.last().emit({ type: 'error', code: 'voice_session_busy' });
  expect(voice.orb()).toBe('connecting');
  await wait(SECOND);
  expect(voice.sockets).toHaveLength(3);
  expect(voice.open()).toEqual([voice.last()]);
  voice.listens();
  expect(voice.orb()).toBe('listening');
  await voice.session.end();
});

it('a host that says why it cannot start voice again ends it with those words', async () => {
  const voice = await talking();
  voice.last().drop();
  await wait(0);
  voice.last().open();
  voice.last().emit({ type: 'error', code: 'kokoro_model_missing' });
  expect(voice.orb()).toBe('ended');
  expect(voice.error()).toContain('Kokoro');
  await wait(60 * SECOND);
  expect(voice.sockets).toHaveLength(2);
});

it('a first connection that never worked ends as before, without tries', async () => {
  const sockets: FakeSocket[] = [];
  const ticket = vi.fn(async () => 'again');
  const session = new VoiceSession(
    {
      openSocket: () => {
        sockets.push(new FakeSocket());
        return sockets.at(-1) as unknown as VoiceSocket;
      },
      ticket,
      stop: async () => undefined,
      audio: new FakeAudio(),
    },
    'first',
  );
  await session.start();
  sockets[0].open();
  sockets[0].drop();
  expect(session.getSnapshot().orb).toBe('ended');
  await wait(60 * SECOND);
  expect(ticket).not.toHaveBeenCalled();
});
