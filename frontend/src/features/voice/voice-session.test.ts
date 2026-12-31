import { afterEach, expect, it, vi } from 'vitest';
import type { VoiceSocket } from '../../api/types';
import { buddyListening } from '../buddy/living/voice';
import { cardTitle, VoiceSession } from './voice-session';
import { approvalQuestion } from '../shell/tool-activity';
import { FakeAudio, FakeSocket, audioFrame } from './voice-test-fakes';

function setup() {
  const sockets: FakeSocket[] = [];
  const audio = new FakeAudio();
  const deps = {
    openSocket: vi.fn(() => {
      const socket = new FakeSocket();
      sockets.push(socket);
      return socket as unknown as VoiceSocket;
    }),
    ticket: vi.fn(async () => 'second-ticket-xxxxxxxxxxxxxxxxxxxx'),
    stop: vi.fn(async () => undefined),
    audio,
  };
  const session = new VoiceSession(deps, 'first-ticket-xxxxxxxxxxxxxxxxxxxxx');
  return { session, sockets, audio, deps };
}

afterEach(() => vi.useRealTimers());

it('presents its ticket first, then streams microphone frames while listening', async () => {
  const { session, sockets, audio } = setup();
  await session.start();
  const socket = sockets[0];
  socket.open();
  expect(socket.json()[0]).toEqual({
    type: 'hello',
    ticket: 'first-ticket-xxxxxxxxxxxxxxxxxxxxx',
  });
  socket.emit({
    type: 'ready',
    output_sample_rate: 24000,
    captions: false,
    push_to_talk: false,
  });
  socket.emit({ type: 'state', state: 'listening', muted: false });
  expect(session.getSnapshot()).toMatchObject({
    orb: 'listening',
    captionsDefault: false,
  });
  expect(buddyListening()).toBe(true);
  const frame = new ArrayBuffer(640);
  audio.capture?.frame(frame);
  expect(socket.sent).toContain(frame);
  session.setMuted(true);
  audio.capture?.frame(new ArrayBuffer(640));
  expect(
    socket.sent.filter((item) => item instanceof ArrayBuffer),
  ).toHaveLength(1);
  expect(audio.setMicEnabled).toHaveBeenLastCalledWith(false);
  expect(socket.json().at(-1)).toEqual({ type: 'mute', muted: true });
});

it('shows a spoken sentence’s caption as its audio starts, and reports when it played', async () => {
  const { session, sockets, audio } = setup();
  await session.start();
  const socket = sockets[0];
  socket.open();
  socket.emit({
    type: 'caption',
    role: 'user',
    text: 'What time is it?',
    final: true,
  });
  socket.emit({
    type: 'caption',
    role: 'assistant',
    text: 'It is noon.',
    segment: 1,
    sample_rate: 24000,
    final: true,
  });
  expect(session.getSnapshot().rowBot).toBeNull();
  socket.emit(audioFrame(1));
  expect(audio.played).toEqual([1]);
  audio.playback?.started(1, 42.4);
  audio.playback?.started(1, 50);
  expect(session.getSnapshot().you?.text).toBe('What time is it?');
  expect(session.getSnapshot().rowBot?.text).toBe('It is noon.');
  const reports = socket.json().filter((event) => event.type === 'playback');
  expect(reports).toEqual([
    { type: 'playback', state: 'playing', segment: 1, delay_ms: 42 },
  ]);
  audio.playback?.idle();
  expect(socket.json().at(-1)).toEqual({
    type: 'playback',
    state: 'idle',
    played: 1,
  });
});

it('says with each idle how much of this connection’s audio had come by then', async () => {
  const { session, sockets, audio } = setup();
  await session.start();
  const idle = (socket: FakeSocket) => {
    audio.playback?.idle();
    return socket.json().at(-1)?.played;
  };
  sockets[0].open();
  sockets[0].emit({ type: 'state', state: 'listening', muted: false });
  sockets[0].emit(audioFrame(1));
  sockets[0].emit(audioFrame(1));
  expect(idle(sockets[0])).toBe(2);
  sockets[0].emit(audioFrame(2));
  expect(idle(sockets[0])).toBe(3);
  sockets[0].drop();
  await vi.waitFor(() => expect(sockets).toHaveLength(2));
  sockets[1].open();
  sockets[1].emit(audioFrame(1));
  expect(idle(sockets[1])).toBe(1);
});

it('ducks and flushes playback on the host’s word', async () => {
  const { session, sockets, audio } = setup();
  await session.start();
  const socket = sockets[0];
  socket.open();
  socket.emit({ type: 'duck', on: true });
  expect(audio.duck).toHaveBeenLastCalledWith(true);
  socket.emit({
    type: 'caption',
    role: 'assistant',
    text: 'Unheard.',
    segment: 2,
    final: true,
  });
  socket.emit({ type: 'flush', reason: 'barge_in' });
  expect(audio.flush).toHaveBeenCalled();
  audio.playback?.started(2, 10);
  expect(session.getSnapshot().rowBot).toBeNull();
});

it('a paused session lets go of the microphone and asks for it again on resume', async () => {
  const { session, sockets, audio } = setup();
  await session.start();
  const socket = sockets[0];
  socket.open();
  socket.emit({ type: 'state', state: 'paused', muted: false });
  expect(audio.pauseCapture).toHaveBeenCalled();
  audio.capture?.frame(new ArrayBuffer(640));
  expect(socket.sent.some((item) => item instanceof ArrayBuffer)).toBe(false);
  await session.resume();
  expect(audio.resumeCapture).toHaveBeenCalled();
  expect(socket.json().at(-1)).toEqual({ type: 'resume' });
});

it('a dropped connection reconnects once with a fresh ticket, then ends clearly', async () => {
  const { session, sockets, deps, audio } = setup();
  await session.start();
  sockets[0].open();
  sockets[0].emit({ type: 'state', state: 'listening', muted: false });
  sockets[0].drop();
  await vi.waitFor(() => expect(sockets).toHaveLength(2));
  sockets[1].open();
  expect(sockets[1].json()[0]).toEqual({
    type: 'hello',
    ticket: 'second-ticket-xxxxxxxxxxxxxxxxxxxx',
  });
  sockets[1].emit({ type: 'state', state: 'listening', muted: false });
  sockets[1].drop();
  expect(session.getSnapshot()).toMatchObject({
    orb: 'ended',
    error: 'Voice disconnected.',
  });
  expect(audio.close).toHaveBeenCalled();
  expect(deps.ticket).toHaveBeenCalledTimes(1);
});

it('voice that can’t start says why in plain words, not “Voice disconnected.”', async () => {
  const { session, sockets, deps } = setup();
  await session.start();
  sockets[0].open();
  sockets[0].emit({ type: 'state', state: 'connecting', muted: false });
  sockets[0].emit({ type: 'error', code: 'speech_model_missing' });
  sockets[0].drop(); // The host closes after it said why.
  expect(session.getSnapshot()).toMatchObject({
    orb: 'ended',
    error:
      'Voice can’t start: the speech model isn’t downloaded. Download it in Settings › Voice, or choose Whisper.',
  });
  expect(sockets).toHaveLength(1); // No quiet retry: it would fail the same way.
  expect(deps.stop).toHaveBeenCalled();
});

it('a closed speech engine ends voice with its reason, and the next Talk starts afresh', async () => {
  const { session, sockets, deps } = setup();
  await session.start();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  sockets[0].emit({ type: 'state', state: 'listening', muted: false });
  sockets[0].emit({ type: 'error', code: 'speech_engine_closed' });
  expect(session.getSnapshot()).toMatchObject({
    orb: 'ended',
    error: 'Voice stopped: the speech engine closed. Start Talk again.',
  });
  expect(deps.stop).toHaveBeenCalled();
});

it('ending sends end, stops the lease and releases the devices', async () => {
  const { session, sockets, deps, audio } = setup();
  await session.start();
  sockets[0].open();
  await session.end();
  expect(sockets[0].json().at(-1)).toEqual({ type: 'end' });
  expect(deps.stop).toHaveBeenCalled();
  expect(audio.close).toHaveBeenCalled();
  expect(session.getSnapshot().orb).toBe('ended');
  expect(buddyListening()).toBe(false);
});

it('a spoken End voice ends it as the button does', async () => {
  const { session, sockets, deps, audio } = setup();
  await session.start();
  sockets[0].open();
  sockets[0].emit({ type: 'state', state: 'thinking', muted: false });
  sockets[0].emit({ type: 'end' });
  await vi.waitFor(() => expect(deps.stop).toHaveBeenCalled());
  expect(sockets[0].json().at(-1)).toEqual({ type: 'end' });
  expect(audio.close).toHaveBeenCalled();
  expect(session.getSnapshot()).toMatchObject({ orb: 'ended', error: '' });
  expect(buddyListening()).toBe(false);
});

it('a card of a phrase-started workflow carries its name', async () => {
  const { session, sockets } = setup();
  await session.start();
  sockets[0].open();
  sockets[0].emit({
    type: 'approval',
    approval_id: 'wf-card',
    voice: true,
    card: { action_label: '', question: 'Move a file?' },
    workflow: 'Morning brief',
  });
  expect(session.getSnapshot().approval).toEqual({
    id: 'wf-card',
    title: 'Move a file?',
    voice: true,
    workflow: 'Morning brief',
  });
  expect(sockets[0].json().at(-1)).toEqual({
    type: 'approval_title',
    approval_id: 'wf-card',
    title: 'Move a file?',
  });
});

it('a refused microphone ends the session with a plain reason', async () => {
  const { session, sockets, audio } = setup();
  audio.startCapture.mockRejectedValueOnce(new Error('NotAllowedError'));
  await session.start();
  expect(sockets).toHaveLength(0);
  expect(session.getSnapshot().error).toMatch(/microphone/);
});

it('keeps what kind of line was said, and the waiting approval until it clears', async () => {
  const { session, sockets, audio } = setup();
  await session.start();
  const socket = sockets[0];
  socket.open();
  socket.emit({
    type: 'caption',
    role: 'assistant',
    text: 'Checking your calendar…',
    segment: 1,
    sample_rate: 24000,
    kind: 'progress',
    final: true,
  });
  socket.emit(audioFrame(1));
  audio.playback?.started(1, 10);
  expect(session.getSnapshot().rowBot).toEqual({
    text: 'Checking your calendar…',
    final: true,
    kind: 'progress',
  });
  socket.emit({
    type: 'approval',
    approval_id: 'approval-1',
    voice: true,
    card: { action_label: 'workspace_move_file', question: '' },
  });
  // The card's own title, which Row-Bot is sent back to say in the same words.
  expect(session.getSnapshot().approval).toEqual({
    id: 'approval-1',
    title: 'Move a file?',
    voice: true,
  });
  expect(socket.json().at(-1)).toEqual({
    type: 'approval_title',
    approval_id: 'approval-1',
    title: 'Move a file?',
  });
  socket.emit({ type: 'approval', approval_id: '' });
  expect(session.getSnapshot().approval).toBeNull();
  socket.emit({
    type: 'approval',
    approval_id: 'approval-2',
    voice: false,
    card: { action_label: 'send_gmail_message', question: '' },
  });
  expect(session.getSnapshot().approval?.title).toBe('Send an email?');
  await session.end();
  expect(session.getSnapshot().approval).toBeNull();
});

it('words a card title exactly as the approval card does', () => {
  for (const [card, title] of [
    [{ action_label: 'workspace_move_file' }, 'Move a file?'],
    [{ action_label: 'send_gmail_message' }, 'Send an email?'],
    [{ action_label: 'workspace_file_delete' }, 'Delete a file?'],
    [
      { action_label: 'send_file', question: 'Send report.pdf to Telegram?' },
      'Send report.pdf to Telegram?',
    ],
  ] as const) {
    expect(cardTitle(card)).toBe(title);
    expect(cardTitle(card)).toBe(
      ('question' in card && card.question) ||
        approvalQuestion(card.action_label),
    );
    expect(cardTitle(card)).not.toContain('/');
  }
});

it('keeps the language heard, and shows an answer the voice can’t speak at once', async () => {
  const { session, sockets, audio } = setup();
  await session.start();
  const socket = sockets[0];
  socket.open();
  socket.emit({
    type: 'caption',
    role: 'user',
    text: 'Wie spät ist es?',
    final: true,
    language: 'de',
  });
  socket.emit({ type: 'caption', role: 'user', text: 'Und', final: false });
  expect(session.getSnapshot().heard).toBe('de');
  socket.emit({
    type: 'caption',
    role: 'assistant',
    text: 'Es ist drei Uhr.',
    segment: 1,
    kind: 'answer',
    final: true,
    spoken: false,
  });
  socket.emit({ type: 'unspoken', language: 'de' });
  expect(session.getSnapshot()).toMatchObject({
    rowBot: { text: 'Es ist drei Uhr.', kind: 'answer' },
    unspoken: 'de',
  });
  // The next answer it can speak clears the notice as it starts playing.
  socket.emit({
    type: 'caption',
    role: 'assistant',
    text: 'It is three.',
    segment: 2,
    sample_rate: 24000,
    final: true,
  });
  socket.emit(audioFrame(2));
  audio.playback?.started(2, 10);
  expect(session.getSnapshot()).toMatchObject({
    rowBot: { text: 'It is three.' },
    unspoken: null,
  });
});

it('hears which chosen cloud speech parts run locally for now, and a cloud failure in words (V5)', async () => {
  const { session, sockets } = setup();
  await session.start();
  const socket = sockets[0];
  socket.open();
  socket.emit({
    type: 'ready',
    output_sample_rate: 24000,
    fallbacks: [
      { part: 'listen', id: 'deepgram', company: 'Deepgram' },
      { part: 'nonsense', company: 'Nobody' },
    ],
  });
  expect(session.getSnapshot().fallbacks).toEqual([
    { part: 'listen', company: 'Deepgram' },
  ]);
  socket.emit({ type: 'error', code: 'cloud_voice_failed' });
  expect(session.getSnapshot().error).toMatch(
    /voice service didn’t answer, so that stays on screen/,
  );
});

it('a fault’s words go once that service works again, and only its own', async () => {
  const { session, sockets } = setup();
  await session.start();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  sockets[0].emit({ type: 'error', code: 'cloud_speech_failed' });
  sockets[0].emit({ type: 'error_over', code: 'cloud_voice_failed' });
  expect(session.getSnapshot().error).toMatch(/speech service didn’t answer/);
  sockets[0].emit({ type: 'error_over', code: 'cloud_speech_failed' });
  expect(session.getSnapshot().error).toBe('');
});

it('waiting on the microphone prompt says so, and the call starts with a fresh ticket (VF4)', async () => {
  vi.useFakeTimers();
  const { session, sockets, audio, deps } = setup();
  let allow = () => {};
  audio.startCapture.mockImplementationOnce(
    (callbacks) =>
      new Promise<void>((resolve) => {
        audio.capture = callbacks;
        allow = resolve;
      }),
  );
  const started = session.start();
  await vi.advanceTimersByTimeAsync(500);
  expect(session.getSnapshot().askingMic).toBeFalsy();
  await vi.advanceTimersByTimeAsync(60_000);
  expect(session.getSnapshot()).toMatchObject({
    orb: 'connecting',
    askingMic: true,
  });
  expect(sockets).toHaveLength(0);

  allow();
  await started;
  expect(session.getSnapshot().askingMic).toBe(false);
  expect(deps.ticket).toHaveBeenCalledOnce();
  sockets[0].open();
  expect(sockets[0].json()[0]).toEqual({
    type: 'hello',
    ticket: 'second-ticket-xxxxxxxxxxxxxxxxxxxx',
  });
});

it('a cold start keeps what the person says from the microphone’s opening and sends it once the host listens', async () => {
  const { session, sockets, audio } = setup();
  const frames = Array.from({ length: 800 }, (_, index) => {
    const frame = new ArrayBuffer(640);
    new Int16Array(frame)[0] = index;
    return frame;
  });
  const said = (from: number, to: number) => frames.slice(from, to);
  const audioSent = (socket: FakeSocket) =>
    socket.sent.filter((item) => item instanceof ArrayBuffer);

  // Speech from t=0: before the socket opens, and while the host loads its models.
  await session.start();
  said(0, 10).forEach((frame) => audio.capture?.frame(frame));
  const socket = sockets[0];
  socket.open();
  socket.emit({ type: 'state', state: 'connecting', muted: false });
  said(10, 800).forEach((frame) => audio.capture?.frame(frame));
  expect(audioSent(socket)).toEqual([]);
  expect(socket.sent).toEqual([expect.stringContaining('"hello"')]);

  // The host listens: the last 15 s go first, in order, then live audio.
  socket.emit({ type: 'ready', output_sample_rate: 24000 });
  socket.emit({ type: 'state', state: 'listening', muted: false });
  expect(audioSent(socket)).toEqual(said(50, 800));
  socket.bufferedAmount = 400 * 1024; // the backlog still going out on a slow link
  const live = new ArrayBuffer(640);
  audio.capture?.frame(live);
  expect(audioSent(socket).at(-1)).toBe(live);

  // Once it has gone, a slow link drops live audio again rather than queue it.
  socket.bufferedAmount = 0;
  audio.capture?.frame(new ArrayBuffer(640));
  socket.bufferedAmount = 100 * 1024;
  audio.capture?.frame(new ArrayBuffer(640));
  expect(audioSent(socket)).toHaveLength(750 + 2);
});

it('a cold start keeps nothing said while muted, and a paused host gets none of it', async () => {
  const { session, sockets, audio } = setup();
  await session.start();
  const socket = sockets[0];
  socket.open();
  session.setMuted(true);
  audio.capture?.frame(new ArrayBuffer(640));
  session.setMuted(false);
  const heard = new ArrayBuffer(640);
  audio.capture?.frame(heard);
  socket.emit({ type: 'state', state: 'listening', muted: false });
  expect(socket.sent.filter((item) => item instanceof ArrayBuffer)).toEqual([
    heard,
  ]);

  const paused = setup();
  await paused.session.start();
  paused.sockets[0].open();
  paused.audio.capture?.frame(new ArrayBuffer(640));
  paused.sockets[0].emit({ type: 'state', state: 'paused', muted: false });
  paused.sockets[0].emit({ type: 'state', state: 'listening', muted: false });
  expect(
    paused.sockets[0].sent.some((item) => item instanceof ArrayBuffer),
  ).toBe(false);
});
