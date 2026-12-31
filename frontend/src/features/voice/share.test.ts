import { afterEach, expect, it, vi } from 'vitest';
import type { VoiceSocket } from '../../api/types';
import { LIVE_STILL_MS, LiveVoiceSession } from './live-voice-session';
import {
  BrowserShare,
  mirrorPreview,
  shareError,
  stillSize,
  STILL_SIDE,
} from './share';
import { VoiceSession } from './voice-session';
import { FakeAudio, FakeShare, FakeSocket } from './voice-test-fakes';

const TICKET = 'ticket-xxxxxxxxxxxxxxxxxxxxxxxxxxxx';

function rowBotVoice() {
  const sockets: FakeSocket[] = [];
  const share = new FakeShare();
  const deps = {
    openSocket: vi.fn(() => {
      const socket = new FakeSocket();
      sockets.push(socket);
      return socket as unknown as VoiceSocket;
    }),
    ticket: vi.fn(async () => TICKET),
    stop: vi.fn(async () => undefined),
    audio: new FakeAudio(),
    share,
  };
  return { session: new VoiceSession(deps, TICKET), sockets, share, deps };
}

async function ready(
  session: { start(): Promise<void> },
  sockets: FakeSocket[],
  ready: Record<string, unknown>,
) {
  const started = session.start();
  await Promise.resolve();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000, ...ready });
  sockets[0].emit({ type: 'state', state: 'listening', muted: false });
  await started;
  return sockets[0];
}

/** What went up the socket after the hello: messages, and stills as their byte counts. */
function sent(socket: FakeSocket) {
  return socket.sent
    .slice(1)
    .map((item) =>
      item instanceof ArrayBuffer
        ? { bytes: item.byteLength }
        : (JSON.parse(String(item)) as Record<string, unknown>),
    );
}

async function settle() {
  for (let index = 0; index < 5; index++) await Promise.resolve();
  await new Promise((resolve) => setTimeout(resolve, 0));
}

afterEach(() => vi.useRealTimers());

it('captures nothing until the person shares, then answers each look with one announced still', async () => {
  const { session, sockets, share } = rowBotVoice();
  const socket = await ready(session, sockets, { sees_images: true });
  expect(session.getSnapshot().canShare).toBe('yes');
  socket.emit({ type: 'look' });
  await settle();
  expect(share.start).not.toHaveBeenCalled();
  expect(share.still).not.toHaveBeenCalled();
  await session.startShare('camera');
  expect(session.getSnapshot().share).toMatchObject({
    source: 'camera',
    facingUser: true,
  });
  socket.emit({ type: 'look' });
  await settle();
  expect(sent(socket)).toEqual([
    { type: 'share', source: 'camera' },
    { type: 'still', bytes: share.bytes.length },
    { bytes: share.bytes.length },
  ]);
  session.stopShare();
  expect(share.stop).toHaveBeenCalled();
  expect(session.getSnapshot().share).toBeNull();
  expect(sent(socket).at(-1)).toEqual({ type: 'share', source: null });
});

it('a chat whose model can’t see images shares nothing', async () => {
  const { session, sockets, share } = rowBotVoice();
  await ready(session, sockets, { sees_images: false });
  expect(session.getSnapshot().canShare).toBe('blind');
  await session.startShare('screen');
  expect(share.start).not.toHaveBeenCalled();
  expect(session.getSnapshot().share).toBeNull();
});

it('the browser’s own stop, a host pause and ending voice each release what is shared', async () => {
  const { session, sockets, share } = rowBotVoice();
  const socket = await ready(session, sockets, {});
  await session.startShare('screen');
  share.ended?.();
  expect(session.getSnapshot().share).toBeNull();
  expect(sent(socket).at(-1)).toEqual({ type: 'share', source: null });
  await session.startShare('camera');
  const told = sent(socket).length;
  socket.emit({ type: 'sharing', source: null });
  expect(session.getSnapshot().share).toBeNull();
  expect(sent(socket)).toHaveLength(told);
  await session.startShare('camera');
  share.stop.mockClear();
  await session.end();
  expect(share.stop).toHaveBeenCalled();
  expect(session.getSnapshot()).toMatchObject({ orb: 'ended', share: null });
});

it('a reconnected socket hears that the camera is still shared', async () => {
  const { session, sockets } = rowBotVoice();
  await ready(session, sockets, {});
  await session.startShare('camera');
  sockets[0].drop();
  await settle();
  sockets[1].open();
  sockets[1].emit({ type: 'ready', output_sample_rate: 24000 });
  expect(sent(sockets[1])).toEqual([{ type: 'share', source: 'camera' }]);
});

it('a picture asked for before a drop never goes to the new host session', async () => {
  const { session, sockets, share } = rowBotVoice();
  await ready(session, sockets, {});
  await session.startShare('camera');
  let taken!: (still: Blob) => void;
  share.still.mockReturnValueOnce(
    new Promise((resolve) => {
      taken = resolve;
    }),
  );
  sockets[0].emit({ type: 'look' });
  sockets[0].drop();
  await settle();
  sockets[1].open();
  taken(new Blob([share.bytes]));
  await settle();
  expect(sent(sockets[1]).some((item) => 'bytes' in item)).toBe(false);
});

it('paused voice opens no camera, whichever host session it talks to', async () => {
  const { session, sockets, share } = rowBotVoice();
  await ready(session, sockets, {});
  sockets[0].emit({ type: 'state', state: 'paused', muted: false });
  sockets[0].drop();
  await settle();
  sockets[1].open();
  sockets[1].emit({ type: 'ready', output_sample_rate: 24000 });
  sockets[1].emit({ type: 'state', state: 'listening', muted: false });
  await session.startShare('camera');
  expect(share.started).toEqual([]);
  expect(session.getSnapshot()).toMatchObject({
    share: null,
    notice: 'Voice is paused. Resume it to share.',
  });
});

it('a camera that can’t start says why; a cancelled screen picker says nothing', async () => {
  const { session, sockets, share } = rowBotVoice();
  await ready(session, sockets, {});
  share.failure = new DOMException('denied', 'NotAllowedError');
  await session.startShare('camera');
  expect(session.getSnapshot()).toMatchObject({
    share: null,
    error: 'Row-Bot can’t use the camera. Check its permission.',
  });
  expect(shareError(share.failure, 'screen')).toBe('');
  expect(shareError(new Error('x'), 'screen')).toBe(
    'Screen sharing isn’t available here.',
  );
});

it('a still is scaled down to fit 768 pixels, never up', () => {
  expect(stillSize(1920, 1080)).toEqual({ width: STILL_SIDE, height: 432 });
  expect(stillSize(720, 1280)).toEqual({ width: 432, height: STILL_SIDE });
  expect(stillSize(640, 480)).toEqual({ width: 640, height: 480 });
});

function live(transport: 'openai_realtime' | 'gemini_live') {
  const sockets: FakeSocket[] = [];
  const share = new FakeShare();
  const deps = {
    transport,
    sessionId: 3,
    conversationId: 'A',
    openSocket: () => {
      const socket = new FakeSocket();
      sockets.push(socket);
      return socket as unknown as VoiceSocket;
    },
    ticket: vi.fn(async () => TICKET),
    stop: vi.fn(async () => undefined),
    exchange: vi.fn(async () => 'v=0'),
    audio: new FakeAudio(),
    share,
    startRuntime: vi.fn(async () => undefined) as never,
  };
  return { session: new LiveVoiceSession(deps, TICKET, null), sockets, share };
}

it('Gemini Live is shown a still now and then while the person shares, and none after', async () => {
  const { session, sockets, share } = live('gemini_live');
  const socket = await ready(session, sockets, { sees_images: true });
  expect(session.getSnapshot().canShare).toBe('yes');
  vi.useFakeTimers();
  await session.startShare('camera');
  await vi.advanceTimersByTimeAsync(0);
  const stills = () =>
    sent(socket).filter((item) => item.type === 'still').length;
  expect(stills()).toBe(1);
  await vi.advanceTimersByTimeAsync(LIVE_STILL_MS * 2);
  expect(stills()).toBe(3);
  session.stopShare();
  await vi.advanceTimersByTimeAsync(LIVE_STILL_MS * 3);
  expect(stills()).toBe(3);
  expect(sent(socket).at(-1)).toEqual({ type: 'share', source: null });
  expect(share.stop).toHaveBeenCalled();
});

it('Gemini Live is shown nothing after a drop until the new connection knows of the sharing', async () => {
  const { session, sockets } = live('gemini_live');
  await ready(session, sockets, { sees_images: true });
  vi.useFakeTimers();
  await session.startShare('camera');
  sockets[0].drop();
  await vi.advanceTimersByTimeAsync(0);
  sockets[1].open();
  await vi.advanceTimersByTimeAsync(LIVE_STILL_MS * 2);
  expect(sent(sockets[1])).toEqual([]);
  sockets[1].emit({ type: 'ready', sees_images: true });
  await vi.advanceTimersByTimeAsync(LIVE_STILL_MS);
  expect(sent(sockets[1])[0]).toEqual({ type: 'share', source: 'camera' });
  expect(sent(sockets[1]).some((item) => 'bytes' in item)).toBe(true);
  await session.end();
});

it('a Live voice front that takes no images offers no sharing', async () => {
  const { session, sockets, share } = live('openai_realtime');
  await ready(session, sockets, { sees_images: false });
  expect(session.getSnapshot().canShare).toBe('no');
  await session.startShare('camera');
  expect(share.start).not.toHaveBeenCalled();
});

it('only a camera facing the person is previewed mirrored; the back camera and a screen never are', () => {
  expect(mirrorPreview('camera', 'user')).toBe(true);
  // A computer's webcam reports no facing: a selfie view too.
  expect(mirrorPreview('camera', undefined)).toBe(true);
  expect(mirrorPreview('camera', 'environment')).toBe(false);
  expect(mirrorPreview('screen', undefined)).toBe(false);
  expect(mirrorPreview('screen', 'user')).toBe(false);
});

it('the still sent to Row-Bot is the frame as the camera sees it, never mirrored', async () => {
  const drawn: unknown[][] = [];
  const context = {
    drawImage: vi.fn((...args: unknown[]) => drawn.push(args)),
    scale: vi.fn(),
    translate: vi.fn(),
    setTransform: vi.fn(),
    transform: vi.fn(),
  };
  const track = {
    getSettings: () => ({ facingMode: 'user' }),
    addEventListener: vi.fn(),
    stop: vi.fn(),
  };
  const stream = {
    getVideoTracks: () => [track],
    getTracks: () => [track],
  } as unknown as MediaStream;
  vi.stubGlobal('navigator', {
    ...navigator,
    mediaDevices: {
      getUserMedia: vi.fn(async () => stream),
      enumerateDevices: vi.fn(async () => []),
    },
  });
  const spies = [
    vi
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockImplementation(async () => undefined),
    vi
      .spyOn(HTMLMediaElement.prototype, 'readyState', 'get')
      .mockReturnValue(4),
    vi
      .spyOn(HTMLVideoElement.prototype, 'videoWidth', 'get')
      .mockReturnValue(1280),
    vi
      .spyOn(HTMLVideoElement.prototype, 'videoHeight', 'get')
      .mockReturnValue(720),
    vi
      .spyOn(HTMLCanvasElement.prototype, 'getContext')
      .mockReturnValue(context as unknown as CanvasRenderingContext2D),
    vi
      .spyOn(HTMLCanvasElement.prototype, 'toBlob')
      .mockImplementation((done) => done(new Blob(['jpeg']))),
  ];
  try {
    const share = new BrowserShare();
    // The front camera's preview is mirrored...
    expect((await share.start('camera')).facingUser).toBe(true);
    // ...but its still is drawn straight, scaled to fit 768 px.
    expect(await share.still()).toBeInstanceOf(Blob);
    expect(drawn).toHaveLength(1);
    expect(drawn[0].slice(1)).toEqual([0, 0, STILL_SIDE, 432]);
    for (const flip of [
      'scale',
      'translate',
      'setTransform',
      'transform',
    ] as const)
      expect(context[flip]).not.toHaveBeenCalled();
    share.stop();
    expect(track.stop).toHaveBeenCalled();
  } finally {
    spies.forEach((spy) => spy.mockRestore());
    vi.unstubAllGlobals();
  }
});

it.each(['gemini_live', 'row_bot'] as const)(
  'a picture that was refused is a passing notice and the call goes on (%s)',
  async (kind) => {
    const { session, sockets, share } =
      kind === 'row_bot' ? rowBotVoice() : live(kind);
    const socket = await ready(session, sockets, { sees_images: true });
    socket.emit({ type: 'state', state: 'listening', muted: false });
    vi.useFakeTimers();
    await session.startShare('camera');
    socket.emit({ type: 'notice', code: 'voice_still_refused' });
    const now = () => session.getSnapshot();
    expect(now()).toMatchObject({
      orb: 'listening',
      error: '',
      notice:
        'A picture of what you share couldn’t be sent. You can keep talking.',
    });
    // The next pictures still go: one refusal stops neither the sharing nor the call.
    expect(now().share?.source).toBe('camera');
    expect(share.stop).not.toHaveBeenCalled();
    expect(socket.readyState).toBe(1);
    await vi.advanceTimersByTimeAsync(5000);
    socket.emit({ type: 'notice', code: 'voice_still_refused' });
    await vi.advanceTimersByTimeAsync(5000);
    expect(now().notice).not.toBe('');
    await vi.advanceTimersByTimeAsync(5000);
    expect(now().notice).toBe('');
    void session.end();
  },
);

it.each([
  ['row_bot', 'voice_share_unavailable', /model can’t see images/],
  ['row_bot', 'voice_share_paused', /Voice is paused/],
  ['gemini_live', 'voice_share_unavailable', /can’t see what you share/],
] as const)(
  'a share the host won’t take lets go of the camera and says why (%s, %s)',
  async (kind, code, why) => {
    const { session, sockets, share } =
      kind === 'row_bot' ? rowBotVoice() : live(kind);
    const socket = await ready(session, sockets, { sees_images: true });
    await session.startShare('camera');
    socket.emit({ type: 'notice', code });
    expect(session.getSnapshot()).toMatchObject({ share: null, error: '' });
    expect(session.getSnapshot().notice).toMatch(why);
    expect(session.getSnapshot().orb).not.toBe('ended');
    expect(share.stop).toHaveBeenCalled();
    void session.end();
  },
);

it('Live voice says it is about to stop, takes that back once it is used, and says why it stopped', async () => {
  const { session, sockets } = live('gemini_live');
  const socket = await ready(session, sockets, { sees_images: true });
  const notice = () => session.getSnapshot().notice;
  vi.useFakeTimers();
  const soon =
    'Live voice stops in a minute because it’s quiet. Say something to keep it on.';
  socket.emit({ type: 'ending', code: 'voice_quiet', minutes: 5 });
  expect(notice()).toBe(soon);
  // A passing notice gives way to it again.
  socket.emit({ type: 'notice', code: 'voice_still_refused' });
  await vi.advanceTimersByTimeAsync(20_000);
  expect(notice()).toBe(soon);
  socket.emit({ type: 'ending', code: null, minutes: 5 });
  expect(notice()).toBe('');
  session.setMuted(true);
  socket.emit({ type: 'ending', code: 'voice_quiet', minutes: 5 });
  expect(notice()).toMatch(/Unmute to keep it on\.$/);
  socket.emit({ type: 'ended', code: 'voice_quiet', minutes: 5 });
  // Nobody talked: nothing about it reads as a failure, and the words stay.
  await vi.advanceTimersByTimeAsync(20_000);
  expect(session.getSnapshot()).toMatchObject({
    orb: 'ended',
    notice:
      'Live voice stopped after 5 quiet minutes. Start it again to go on talking.',
    error: '',
  });
});

it('Live voice left alone with a long task says how long that was', async () => {
  const { session, sockets } = live('gemini_live');
  const socket = await ready(session, sockets, {});
  socket.emit({ type: 'ending', code: 'voice_alone', minutes: 30 });
  expect(session.getSnapshot().notice).toBe(
    'Live voice stops in a minute because you haven’t talked for a while. Say something to keep it on.',
  );
  socket.emit({ type: 'ended', code: 'voice_alone', minutes: 30 });
  expect(session.getSnapshot()).toMatchObject({
    notice:
      'Live voice stopped after 30 minutes without talking. Start it again to go on talking.',
    error: '',
  });
});

it('a provider’s own longest session is said with its name', async () => {
  const { session, sockets } = live('openai_realtime');
  const socket = await ready(session, sockets, {});
  const limit = { code: 'voice_provider_limit', minutes: 60 };
  socket.emit({ type: 'ending', ...limit });
  expect(session.getSnapshot().notice).toBe(
    'Live voice stops in a minute. OpenAI ends it after 60 minutes.',
  );
  socket.emit({ type: 'ended', ...limit });
  expect(session.getSnapshot()).toMatchObject({
    notice:
      'OpenAI ends Live voice after 60 minutes. Start it again to go on talking.',
    error: '',
  });
});
