import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { VoiceSocket } from '../../api/types';
import { BrowserVoiceAudio } from './voice-audio';
import { VoiceSession } from './voice-session';
import { FakeSocket, audioFrame } from './voice-test-fakes';

/** The page's real playback over an audio context that plays nowhere. */
class SilentContext {
  state = 'running';
  currentTime = 0;
  destination = {};
  audioWorklet = { addModule: async () => undefined };
  private node = () => ({
    connect: (next: unknown) => next,
    gain: { value: 1, setTargetAtTime() {}, setValueAtTime() {} },
    getFloatTimeDomainData() {},
  });
  createMediaStreamSource = this.node;
  createGain = this.node;
  createAnalyser = this.node;
  createBufferSource = () => ({ connect() {}, start() {}, stop() {} });
  createBuffer = (_channels: number, length: number, rate: number) => ({
    duration: length / rate,
    getChannelData: () => new Float32Array(length),
  });
  close = async () => undefined;
}

const SECOND = 24000; // Samples.

/** Every microphone track opened, oldest first. */
let tracks: { enabled: boolean; stopped: boolean }[] = [];
/** Whether the page's microphone picks anything up. */
const hears = () => tracks.some((track) => track.enabled && !track.stopped);

beforeEach(() => {
  vi.useFakeTimers();
  tracks = [];
  const open = async () => {
    const track = Object.assign(new EventTarget(), {
      enabled: true,
      stopped: false,
      stop() {
        track.stopped = true;
      },
    });
    tracks.push(track);
    return { getTracks: () => [track], getAudioTracks: () => [track] };
  };
  vi.stubGlobal('navigator', {
    ...navigator,
    userAgent: 'Chrome',
    mediaDevices: { getUserMedia: open },
  });
  vi.stubGlobal('AudioContext', SilentContext);
  vi.stubGlobal(
    'AudioWorkletNode',
    class {
      port = {};
      connect = (next: unknown) => next;
    },
  );
  vi.stubGlobal('requestAnimationFrame', () => 0);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

async function talking() {
  const sockets: FakeSocket[] = [];
  const session = new VoiceSession(
    {
      openSocket: () => {
        sockets.push(new FakeSocket());
        return sockets.at(-1) as unknown as VoiceSocket;
      },
      ticket: async () => 'second-ticket-xxxxxxxxxxxxxxxxxxxx',
      stop: async () => undefined,
      audio: new BrowserVoiceAudio(),
    },
    'first-ticket-xxxxxxxxxxxxxxxxxxxxx',
  );
  const listen = () => {
    sockets.at(-1)!.open();
    sockets.at(-1)!.emit({ type: 'state', state: 'listening', muted: false });
  };
  await session.start();
  listen();
  return {
    session,
    emit: (event: Record<string, unknown>) => sockets.at(-1)!.emit(event),
    /** What this connection's host session was told, in order. */
    told: () => sockets.at(-1)!.json(),
    /** The host says sentence *segment*, a second of audio long. */
    say(segment: number, text: string) {
      const socket = sockets.at(-1)!;
      socket.emit({ type: 'caption', role: 'assistant', text, segment });
      socket.emit(audioFrame(segment, SECOND));
    },
    async reconnect(meanwhile = () => {}) {
      sockets.at(-1)!.drop();
      meanwhile();
      await vi.advanceTimersByTimeAsync(0);
      expect(sockets).toHaveLength(2);
      listen();
    },
    caption: () => session.getSnapshot().rowBot?.text,
    playing: () =>
      sockets
        .at(-1)!
        .json()
        .filter((event) => event.state === 'playing')
        .map((event) => event.segment),
    end: () => session.end(),
  };
}

it('shows the captions of a connection that came back, whose sentences are counted from one again', async () => {
  const voice = await talking();
  voice.say(1, 'Before the drop.');
  await vi.advanceTimersByTimeAsync(100);
  expect(voice.caption()).toBe('Before the drop.');
  await voice.reconnect();
  voice.say(1, 'Back again.');
  await vi.advanceTimersByTimeAsync(100);
  expect(voice.caption()).toBe('Back again.');
  expect(voice.playing()).toEqual([1]);
  await voice.end();
});

it('never shows a sentence the drop cut off before it was heard, nor the new one ahead of its voice', async () => {
  const voice = await talking();
  voice.say(1, 'Heard.');
  voice.say(2, 'Never heard.'); // Waits for the first to end.
  await vi.advanceTimersByTimeAsync(100);
  await voice.reconnect();
  await vi.advanceTimersByTimeAsync(500);
  voice.say(1, 'Back again.');
  voice.say(2, 'And more.'); // Its voice starts a second from now.
  await vi.advanceTimersByTimeAsync(700);
  expect(voice.caption()).toBe('Back again.');
  expect(voice.playing()).toEqual([1]);
  await vi.advanceTimersByTimeAsync(500);
  expect(voice.caption()).toBe('And more.');
  expect(voice.playing()).toEqual([1, 2]);
  await voice.end();
});

it('stays muted when the connection comes back, and tells the new host session before it may listen', async () => {
  const voice = await talking();
  voice.session.setMuted(true);
  voice.emit({ type: 'state', state: 'muted', muted: true });
  await voice.reconnect(); // The new session says it listens: nobody told it yet.
  expect(voice.session.getSnapshot()).toMatchObject({
    orb: 'muted',
    muted: true,
  });
  expect(hears()).toBe(false);
  expect(voice.told().slice(0, 2)).toEqual([
    expect.objectContaining({ type: 'hello' }),
    { type: 'mute', muted: true },
  ]);
  voice.session.setMuted(false);
  expect(voice.told().at(-1)).toEqual({ type: 'mute', muted: false });
  voice.emit({ type: 'state', state: 'listening', muted: false });
  expect(voice.session.getSnapshot()).toMatchObject({
    orb: 'listening',
    muted: false,
  });
  expect(hears()).toBe(true);
  await voice.session.end();
});

it('stays paused when the connection comes back, until the person resumes it', async () => {
  const voice = await talking();
  voice.emit({ type: 'state', state: 'paused', muted: false });
  await voice.reconnect();
  expect(voice.session.getSnapshot().orb).toBe('paused');
  expect(hears()).toBe(false);
  // The new session isn't paused, so it has nothing new to say when it hears of the resume.
  await voice.session.resume();
  expect(voice.told().at(-1)).toEqual({ type: 'resume' });
  expect(voice.session.getSnapshot().orb).toBe('listening');
  expect(hears()).toBe(true);
  await voice.session.end();
});

it('resuming after a reconnect leaves a muted microphone off', async () => {
  const voice = await talking();
  voice.session.setMuted(true);
  voice.emit({ type: 'state', state: 'paused', muted: true });
  await voice.reconnect();
  await voice.session.resume();
  expect(voice.session.getSnapshot().orb).toBe('muted');
  expect(hears()).toBe(false);
  await voice.session.end();
});

it('a button still held to talk is heard by the new host session, one let go meanwhile is not', async () => {
  const voice = await talking();
  voice.session.hold(true);
  await voice.reconnect();
  expect(voice.told()).toContainEqual({ type: 'hold', held: true });
  await voice.session.end();

  const released = await talking();
  released.session.hold(true);
  await released.reconnect(() => released.session.hold(false));
  expect(released.told().some((event) => event.type === 'hold')).toBe(false);
  await released.session.end();
});

it('a card the lost host session asked about asks for a tap, and a new one is asked about as ever', async () => {
  const voice = await talking();
  const card = { action_label: 'workspace_move_file', question: '' };
  voice.emit({ type: 'approval', approval_id: 'a', voice: true, card });
  await voice.reconnect();
  expect(voice.session.getSnapshot().approval).toEqual({
    id: 'a',
    title: 'Move a file?',
    voice: false,
    left: true,
  });
  voice.emit({ type: 'approval', approval_id: 'b', voice: true, card });
  expect(voice.session.getSnapshot().approval).toEqual({
    id: 'b',
    title: 'Move a file?',
    voice: true,
  });
  await voice.session.end();
});

it('drops words half heard and a fault only the lost host session could call over', async () => {
  const voice = await talking();
  voice.emit({ type: 'ready' });
  voice.emit({ type: 'caption', role: 'user', text: 'What is', final: false });
  voice.emit({ type: 'error', code: 'cloud_speech_failed' });
  expect(voice.session.getSnapshot().error).not.toBe('');
  await voice.reconnect();
  expect(voice.session.getSnapshot()).toMatchObject({ you: null, error: '' });
  voice.emit({ type: 'caption', role: 'user', text: 'Hello.', final: true });
  await voice.session.end();
});
