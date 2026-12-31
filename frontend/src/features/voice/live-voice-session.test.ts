import { afterEach, expect, it, vi } from 'vitest';
import {
  startRealtimeRuntime,
  type RealtimeOptions,
  type RealtimeRuntime,
} from '../../../../src/row_bot/voice/realtime_runtime.js';
import type { VoiceSocket } from '../../api/types';
import { LiveVoiceSession, projectEvent } from './live-voice-session';
import { buddyListening, buddyVoiceLevel } from '../buddy/living/voice';
import { chooseDevice } from './devices';
import { FakeAudio, FakeSocket, audioFrame } from './voice-test-fakes';

const TICKET = 'ticket-xxxxxxxxxxxxxxxxxxxxxxxxxxxx';

function fakeRuntime() {
  const runtime = {
    session: null,
    stop: vi.fn(async () => undefined),
    sendFunctionOutput: vi.fn(() => true),
    sendRunEvent: vi.fn(() => true),
    clearGeneration: vi.fn(() => true),
    setGeneration: vi.fn(() => true),
    cancelActiveOutput: vi.fn(() => true),
  } satisfies RealtimeRuntime;
  let options!: RealtimeOptions;
  const start = vi.fn(async (given: RealtimeOptions) => {
    options = given;
    given.onRuntime?.(runtime);
    return runtime;
  });
  return { runtime, start, options: () => options };
}

function session(transport: 'openai_realtime' | 'gemini_live') {
  const sockets: FakeSocket[] = [];
  const audio = new FakeAudio();
  const runtime = fakeRuntime();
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
    exchange: vi.fn(
      async (_sdp: string, _signal: AbortSignal) => 'v=0 host answer',
    ),
    audio,
    startRuntime: runtime.start as never,
  };
  return {
    live: new LiveVoiceSession(deps, TICKET, null),
    sockets,
    audio,
    runtime,
    deps,
  };
}

afterEach(() => vi.restoreAllMocks());

it('OpenAI: the call starts once the socket is ready, its events go up the socket and the host’s words come back to it', async () => {
  const { live, sockets, runtime, deps } = session('openai_realtime');
  const started = live.start();
  sockets[0].open();
  expect(sockets[0].json()[0]).toEqual({ type: 'hello', ticket: TICKET });
  expect(runtime.start).not.toHaveBeenCalled();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  await started;
  const options = runtime.options();
  expect(options.exchangeManaged).toBe(true);
  await options.exchange('v=0 offer', '');
  expect(deps.exchange).toHaveBeenCalledWith(
    'v=0 offer',
    expect.any(AbortSignal),
  );
  options.emit({ type: 'connected' });
  options.emit({
    type: 'transcript_final',
    text: 'Hello',
    item_id: 'u1',
    private_raw: 'never sent',
  });
  const event = sockets[0].json().at(-1)!;
  expect(event).toMatchObject({
    type: 'event',
    event: { type: 'transcript_final', text: 'Hello', item_id: 'u1' },
  });
  expect(JSON.stringify(event)).not.toContain('never sent');
  // An event's result moves the call to the admitted run and answers its call.
  sockets[0].emit({
    type: 'event_result',
    run_id: 'run-1',
    call_id: 'wait',
    function_output: '{"status":"waiting"}',
    silent: true,
  });
  expect(runtime.runtime.setGeneration).toHaveBeenCalledWith(
    3,
    'A',
    '',
    'run-1',
  );
  expect(runtime.runtime.sendFunctionOutput).toHaveBeenCalledWith(
    'wait',
    '{"status":"waiting"}',
    { thread_id: 'A', generation_id: 'run-1', silent: true },
  );
  sockets[0].emit({
    type: 'say',
    kind: 'status',
    text: 'Pass on this status from Row-Bot in a few words: Working on: web search.',
  });
  expect(runtime.runtime.sendRunEvent).toHaveBeenCalledWith(
    'Pass on this status from Row-Bot in a few words: Working on: web search.',
    { thread_id: 'A', generation_id: 'run-1', origin: 'status' },
  );
  sockets[0].emit({
    type: 'say',
    kind: 'function_output',
    call_id: 'consult-1',
    text: '{"status":"completed","answer":"Sunny."}',
  });
  expect(runtime.runtime.sendFunctionOutput).toHaveBeenLastCalledWith(
    'consult-1',
    '{"status":"completed","answer":"Sunny."}',
    { thread_id: 'A', generation_id: 'run-1' },
  );
  sockets[0].emit({ type: 'state', state: 'speaking', muted: false });
  expect(live.getSnapshot().orb).toBe('speaking');
  await live.end();
  expect(sockets[0].json().at(-1)).toEqual({ type: 'end' });
  expect(deps.stop).toHaveBeenCalled();
  expect(runtime.runtime.stop).toHaveBeenCalled();
});

it('a relayed front: microphone frames go up the socket, its speech plays and a flush stops it', async () => {
  const { live, sockets, audio, runtime } = session('gemini_live');
  const started = live.start();
  await Promise.resolve();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  await started;
  expect(runtime.start).not.toHaveBeenCalled();
  audio.capture!.frame(new ArrayBuffer(640));
  expect(sockets[0].sent.at(-1)).toBeInstanceOf(ArrayBuffer);
  sockets[0].emit(audioFrame(2));
  expect(audio.played).toEqual([2]);
  sockets[0].emit({ type: 'flush' });
  expect(audio.flush).toHaveBeenCalled();
  live.setMuted(true);
  const sent = sockets[0].sent.length;
  audio.capture!.frame(new ArrayBuffer(640));
  expect(sockets[0].sent.length).toBe(sent);
  expect(sockets[0].json().at(-1)).toEqual({ type: 'mute', muted: true });
  live.stopSpeaking();
  expect(sockets[0].json().at(-1)).toEqual({ type: 'stop_speaking' });
  sockets[0].emit({ type: 'error', code: 'realtime_auth_unavailable' });
  expect(live.getSnapshot()).toMatchObject({
    orb: 'ended',
    error: 'The provider refused its key. Check it in Models.',
  });
});

it.each(['openai_realtime', 'gemini_live'] as const)(
  '%s: stays muted when a dropped connection comes back, and says so before anything else',
  async (transport) => {
    const { live, sockets, audio, runtime } = session(transport);
    const started = live.start();
    await Promise.resolve();
    sockets[0].open();
    sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
    await started;
    if (transport === 'openai_realtime')
      runtime.options().emit?.({ type: 'connected' });
    live.setMuted(true);
    sockets[0].drop();
    await vi.waitFor(() => expect(sockets).toHaveLength(2));
    sockets[1].open();
    expect(sockets[1].json().slice(0, 2)).toEqual([
      { type: 'hello', ticket: TICKET },
      { type: 'mute', muted: true },
    ]);
    sockets[1].emit({ type: 'ready', output_sample_rate: 24000 });
    expect(live.getSnapshot()).toMatchObject({ orb: 'muted', muted: true });
    sockets[1].emit({ type: 'state', state: 'listening', muted: false });
    expect(live.getSnapshot()).toMatchObject({ orb: 'muted', muted: true });
    expect(audio.setMicEnabled).not.toHaveBeenCalledWith(true);
    await live.end();
  },
);

it('projects only whitelisted fields and refuses malformed ones', () => {
  expect(projectEvent({ type: 'server_event' })).toBeNull();
  expect(() =>
    projectEvent({ type: 'function_call_ready', call_id: 'bad id!' }),
  ).toThrow();
  expect(() =>
    projectEvent({ type: 'transcript_final', text: 'x'.repeat(4001) }),
  ).toThrow();
});

it('Buddy listens and lip-syncs during a relayed Live voice session, and stops when it ends', async () => {
  const { live, sockets, audio } = session('gemini_live');
  const started = live.start();
  await Promise.resolve();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  await started;
  expect(buddyListening()).toBe(true);
  sockets[0].emit({ type: 'state', state: 'thinking', muted: false });
  expect(buddyListening()).toBe(false);
  // The front's speech plays through the same playback, whose loudness Buddy follows.
  audio.playback!.level(0.8);
  expect(buddyVoiceLevel()).toBeCloseTo(0.8);
  await live.end();
  expect(buddyVoiceLevel()).toBe(0);
  expect(buddyListening()).toBe(false);
});

/** OpenAI's call, with an audio context to read its speech's loudness. */
function speechLevel(value: number) {
  const closed = vi.fn(async () => undefined);
  vi.stubGlobal(
    'AudioContext',
    class {
      sampleRate = 48000;
      createAnalyser = () => ({
        fftSize: 4,
        frequencyBinCount: 2,
        context: this,
        getFloatTimeDomainData: (samples: Float32Array) => samples.fill(value),
        getFloatFrequencyData: (spectrum: Float32Array) => spectrum.fill(-100),
      });
      createMediaStreamSource = () => ({ connect: () => undefined });
      close = closed;
    },
  );
  vi.stubGlobal('MediaStream', class {});
  const frames: FrameRequestCallback[] = [];
  vi.stubGlobal('requestAnimationFrame', (run: FrameRequestCallback) =>
    frames.push(run),
  );
  vi.stubGlobal('cancelAnimationFrame', vi.fn());
  return { closed, frame: () => frames.shift()?.(0) };
}

it('OpenAI: says it listens once the call is up, not while it connects', async () => {
  const { live, sockets, runtime } = session('openai_realtime');
  const started = live.start();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  await started;
  expect(live.getSnapshot().orb).toBe('connecting');
  runtime.options().emit({ type: 'connected' });
  expect(live.getSnapshot().orb).toBe('listening');
  // A dropped socket comes back while the call itself stays up.
  sockets[0].drop();
  await vi.waitFor(() => expect(sockets).toHaveLength(2));
  sockets[1].open();
  sockets[1].emit({ type: 'ready', output_sample_rate: 24000 });
  expect(live.getSnapshot().orb).toBe('listening');
  await live.end();
});

it('OpenAI: the host saying it listens doesn’t, while the call still connects', async () => {
  const { live, sockets, runtime } = session('openai_realtime');
  const started = live.start();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  await started;
  sockets[0].emit({ type: 'state', state: 'listening', muted: false });
  expect(live.getSnapshot().orb).toBe('connecting');
  runtime.options().emit({ type: 'connected' });
  sockets[0].emit({ type: 'state', state: 'speaking', muted: false });
  expect(live.getSnapshot().orb).toBe('speaking');
  await live.end();
});

it('OpenAI: ending while the call’s SDP exchange is under way cancels it before the host hears of the end', async () => {
  const { live, sockets, runtime, deps } = session('openai_realtime');
  let exchange!: AbortSignal;
  deps.exchange.mockImplementation(
    (_sdp: string, signal: AbortSignal) =>
      new Promise<string>(() => {
        exchange = signal;
      }),
  );
  const atStop: boolean[] = [];
  deps.stop.mockImplementation(async () => {
    atStop.push(exchange.aborted);
  });
  const started = live.start();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  await started;
  void runtime.options().exchange('v=0 offer', '');
  expect(exchange.aborted).toBe(false);
  await live.end();
  // Cancelled first, so the page never asks a session that has gone (no 410 for it).
  expect(atStop).toEqual([true]);
});

it('OpenAI: Buddy lip-syncs to the call’s own speech, and the call uses the chosen microphone', async () => {
  const level = speechLevel(0.1);
  chooseDevice({ input: 'headset' });
  const { live, sockets, runtime } = session('openai_realtime');
  const started = live.start();
  sockets[0].open();
  sockets[0].emit({ type: 'ready', output_sample_rate: 24000 });
  await started;
  const options = runtime.options();
  expect(options.microphone).toMatchObject({
    echoCancellation: true,
    deviceId: { ideal: 'headset' },
  });
  runtime.runtime.session = {
    pc: {} as RTCPeerConnection,
    audio: { srcObject: new MediaStream() } as HTMLAudioElement,
  } as never;
  options.emit({ type: 'remote_audio_track', streams: 1 });
  level.frame();
  expect(buddyVoiceLevel()).toBeCloseTo(0.5);
  await live.end();
  expect(buddyVoiceLevel()).toBe(0);
  expect(level.closed).toHaveBeenCalled();
  chooseDevice({ input: '' });
  vi.unstubAllGlobals();
});

it('OpenAI: a long talk goes on past 200 replies and tool calls, each said to be whose it is', async () => {
  const channel = Object.assign(new EventTarget(), {
    readyState: 'open',
    send: vi.fn(),
    close: vi.fn(),
  });
  vi.stubGlobal(
    'RTCPeerConnection',
    class {
      addTrack = vi.fn();
      close = vi.fn();
      createDataChannel = () => channel;
      createOffer = async () => ({ type: 'offer', sdp: 'v=0' });
      setLocalDescription = async () => undefined;
      setRemoteDescription = async () => undefined;
    },
  );
  vi.stubGlobal('navigator', {
    mediaDevices: { getUserMedia: async () => ({ getTracks: () => [] }) },
  });
  const events: Record<string, unknown>[] = [];
  const runtime = await startRealtimeRuntime({
    sessionId: 3,
    threadId: 'A',
    exchangeManaged: true,
    bootstrap: async () => ({ value: null }),
    exchange: async () => 'v=0',
    emit: (event) => void events.push(event),
  } as RealtimeOptions);
  const tell = (payload: object) =>
    channel.dispatchEvent(
      new MessageEvent('message', { data: JSON.stringify(payload) }),
    );
  for (let turn = 0; turn < 250; turn += 1) {
    const response = {
      id: `r${turn}`,
      metadata: turn === 249 ? { row_bot_origin: 'final' } : {},
    };
    tell({ type: 'response.created', response });
    tell({
      type: 'response.function_call_arguments.done',
      response_id: `r${turn}`,
      call_id: `c${turn}`,
      name: 'wait_for_user',
      arguments: '{}',
    });
    tell({ type: 'response.done', response });
  }
  const of = (type: string) => events.filter((event) => event.type === type);
  expect(of('fatal_error')).toEqual([]);
  expect(of('function_call_ready')).toHaveLength(250);
  expect(of('response_done').at(-1)).toMatchObject({
    response_id: 'r249',
    origin: 'row_bot',
  });
  await runtime?.stop();
  vi.unstubAllGlobals();
});
