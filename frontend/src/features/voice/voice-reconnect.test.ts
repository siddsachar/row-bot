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

beforeEach(() => {
  vi.useFakeTimers();
  const track = Object.assign(new EventTarget(), { stop() {}, enabled: true });
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] };
  vi.stubGlobal('navigator', {
    ...navigator,
    userAgent: 'Chrome',
    mediaDevices: { getUserMedia: async () => stream },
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
    /** The host says sentence *segment*, a second of audio long. */
    say(segment: number, text: string) {
      const socket = sockets.at(-1)!;
      socket.emit({ type: 'caption', role: 'assistant', text, segment });
      socket.emit(audioFrame(segment, SECOND));
    },
    async reconnect() {
      sockets.at(-1)!.drop();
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
