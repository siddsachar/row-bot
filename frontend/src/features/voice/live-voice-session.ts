/**
 * Live voice in the browser, shown in the same voice bar as Row-Bot Voice.
 *
 * The page talks only to Row-Bot: one socket on its own origin (opened with a
 * single-use ticket) carries the session's events and what Row-Bot asks the
 * front to say. Gemini Live and Grok Voice are relayed by the host, so their
 * audio rides that socket too (16 kHz microphone frames up, 24 kHz speech
 * down, through the same capture and playback as Row-Bot Voice). OpenAI
 * Realtime keeps its WebRTC call for the media (the host exchanged its SDP);
 * the call's events go up the socket. A front that sees images (Gemini Live)
 * can be shown the camera or screen: while it is shared, a still goes up the
 * socket about every two seconds and the host relays it.
 */
import { setBuddyListening, setBuddyVoiceLevel } from '../buddy/living/voice';
import {
  startRealtimeRuntime,
  type RealtimeRuntime,
} from '../../../../src/row_bot/voice/realtime_runtime.js';
import {
  BrowserVoiceAudio,
  CAPTURE_CONSTRAINTS,
  followStreamLevel,
  type VoiceAudio,
} from './voice-audio';
import {
  canChooseOutput,
  deviceChoice,
  onDeviceChoice,
  openMicrophone,
} from './devices';
import { VoicePresence } from './presence';
import {
  BrowserShare,
  sendStill,
  VoiceShare,
  type ShareCapture,
  type ShareSource,
} from './share';
import {
  microphoneError,
  askingForMic,
  voiceError,
  VoiceNotices,
  type VoiceOrb,
  type VoiceSnapshot,
} from './voice-session';
import type { VoiceSocket } from '../../api/types';

const OPEN = 1;

export type LiveTransport = 'openai_realtime' | 'gemini_live' | 'grok_voice';

export type LiveVoiceDeps = {
  transport: LiveTransport;
  /** The lease's identity: the socket's events belong to its session and chat. */
  sessionId: number;
  conversationId: string;
  openSocket(): VoiceSocket;
  /** A fresh single-use ticket (the first comes with the start). */
  ticket(): Promise<string>;
  /** Stop the lease on the host (best effort when the socket is gone). */
  stop(): Promise<unknown>;
  /** OpenAI: the host exchanges the call's SDP; `signal` cancels it when the session ends first. */
  exchange(sdp: string, signal: AbortSignal): Promise<string>;
  audio?: VoiceAudio;
  share?: ShareCapture;
  startRuntime?: typeof startRealtimeRuntime;
};

/** How often a front that sees images is shown a still while the person shares. */
export const LIVE_STILL_MS = 2000;

const EVENTS = new Set([
  'connected',
  'disconnected',
  'fatal_error',
  'speech_started',
  'speech_stopped',
  'transcript_final',
  'assistant_transcript_final',
  'function_call_ready',
  'output_started',
  'output_item_started',
  'response_done',
  'response_cancelled',
  'output_audio_done',
  'barge_in_cancelled',
  'provider_response_create_sent',
]);
const IDENTIFIER = /^[A-Za-z0-9:_-]{1,128}$/;
const ORIGINS = new Set(['', 'front', 'row_bot']);

const ERRORS: Record<string, string> = {
  realtime_auth_unavailable:
    'The provider refused its key. Check it in Models.',
  realtime_quota_or_rate_limit:
    'The provider’s quota or rate limit was reached. Try again later.',
  realtime_provider_unavailable:
    'The provider isn’t responding. Try again in a moment.',
  realtime_disconnected: 'Live voice disconnected.',
  realtime_not_resumed:
    'The provider ended its connection, and Live voice couldn’t go on in a new one.',
};

const NOTICES: Record<string, string> = {
  voice_share_unavailable:
    'This Live voice can’t see what you share, so nothing is sent.',
  voice_still_refused:
    'A picture of what you share couldn’t be sent. You can keep talking.',
};
const COMPANIES: Record<LiveTransport, string> = {
  openai_realtime: 'OpenAI',
  gemini_live: 'Google',
  grok_voice: 'xAI',
};

/** Only the whitelisted fields of one of the call's events, checked. */
export function projectEvent(
  raw: Record<string, unknown>,
): Record<string, string> | null {
  if (typeof raw.type !== 'string' || !EVENTS.has(raw.type)) return null;
  const event: Record<string, string> = {
    event_id: crypto.randomUUID(),
    type: raw.type,
  };
  for (const key of [
    'generation_id',
    'response_id',
    'output_item_id',
    'item_id',
    'call_id',
    'name',
  ]) {
    const value = raw[key] ?? '';
    if (typeof value !== 'string' || (value && !IDENTIFIER.test(value)))
      throw new Error('invalid_voice_event');
    if (value) event[key] = value;
  }
  for (const [key, limit] of [
    ['arguments', 8192],
    ['text', 4000],
  ] as const) {
    const value = raw[key] ?? '';
    if (typeof value !== 'string' || value.length > limit)
      throw new Error('voice_event_too_large');
    if (value) event[key] = value;
  }
  const origin = raw.origin ?? '';
  if (typeof origin !== 'string' || !ORIGINS.has(origin))
    throw new Error('invalid_voice_event');
  if (origin) event.origin = origin;
  return event;
}

const INITIAL: VoiceSnapshot = {
  orb: 'connecting',
  muted: false,
  held: false,
  pushToTalk: false,
  captionsDefault: true,
  you: null,
  rowBot: null,
  inputLevel: 0,
  latency: null,
  // Live voice answers approvals on their cards only.
  approval: null,
  error: '',
  notice: '',
  heard: null,
  unspoken: null,
  share: null,
  canShare: 'no',
  // Live voice speaks with its own voice: no cloud speech part stands in.
  fallbacks: [],
  device: null,
};

export class LiveVoiceSession {
  private snapshot: VoiceSnapshot = INITIAL;
  private listeners = new Set<() => void>();
  private socket: VoiceSocket | null = null;
  private audio: VoiceAudio | null = null;
  private runtime: RealtimeRuntime | null = null;
  private generation = '';
  private ended = false;
  private reconnected = false;
  /** The person muted. Kept here: a new host session starts out listening. */
  private muted = false;
  /** OpenAI: the call itself is up. Until then nobody hears the microphone. */
  private called = false;
  /** OpenAI: cancels the call's SDP exchange if the session ends while it's under way. */
  private exchanging = new AbortController();
  private ready: (() => void) | null = null;
  private levelAt = 0;
  private stopped: Promise<unknown> = Promise.resolve();
  private share: VoiceShare;
  private showing: ReturnType<typeof setInterval> | null = null;
  private presence: VoicePresence | null = null;
  private notices = new VoiceNotices((notice) => this.set({ notice }), NOTICES);
  // OpenAI's call: its speech's loudness for Buddy, and the device choice it follows.
  private unfollowLevel: (() => void) | null = null;
  private unchoose: (() => void) | null = null;

  constructor(
    private deps: LiveVoiceDeps,
    private firstTicket: string,
    generation: string | null,
  ) {
    this.generation = generation ?? '';
    this.share = new VoiceShare(deps.share ?? new BrowserShare(), {
      changed: (share, error) => this.set(error ? { share, error } : { share }),
      tell: (source) => {
        this.send({ type: 'share', source });
        this.showStills(source !== null);
      },
    });
  }

  private get relayed() {
    return this.deps.transport !== 'openai_realtime';
  }

  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = () => this.snapshot;

  private set(patch: Partial<VoiceSnapshot>) {
    this.snapshot = { ...this.snapshot, ...patch };
    setBuddyListening(this.snapshot.orb === 'listening');
    this.presence?.update(this.snapshot);
    this.listeners.forEach((listener) => listener());
  }

  async start() {
    let ticket = this.firstTicket;
    if (this.relayed) {
      const audio = this.deps.audio ?? new BrowserVoiceAudio();
      this.audio = audio;
      const asking = askingForMic((askingMic) => this.set({ askingMic }));
      try {
        await audio.startCapture({
          frame: (pcm) => this.sendAudio(pcm),
          level: (level) => this.inputLevel(level),
          device: (device) => this.set({ device }),
        });
      } catch (error) {
        asking.done();
        this.finish(microphoneError(error));
        return;
      }
      audio.onPlayback({
        started: () => undefined,
        idle: () => undefined,
        level: (level, shape) => setBuddyVoiceLevel(level, shape),
      });
      if (asking.done() && !this.ended) {
        try {
          ticket = await this.deps.ticket();
        } catch {
          this.finish('realtime_disconnected');
          return;
        }
      }
    }
    if (this.ended) return;
    const opened = new Promise<void>((resolve) => (this.ready = resolve));
    this.connect(ticket);
    await opened;
    if (this.ended) return;
    this.presence = new VoicePresence({
      mute: (muted) => this.setMuted(muted),
      end: () => void this.end(),
    });
    this.presence.update(this.snapshot);
    if (!this.relayed) {
      await this.call();
      this.followCall();
    }
  }

  /** OpenAI: the WebRTC call, its SDP exchanged by the host and its events sent up the socket. */
  private async call() {
    const start = this.deps.startRuntime ?? startRealtimeRuntime;
    const chosen = deviceChoice();
    await start({
      // The microphone and speaker chosen in this browser (the default when it isn't connected).
      microphone: chosen.input
        ? { ...CAPTURE_CONSTRAINTS, deviceId: { ideal: chosen.input } }
        : CAPTURE_CONSTRAINTS,
      speaker: canChooseOutput() ? chosen.output : '',
      exchangeManaged: true,
      sessionId: this.deps.sessionId,
      threadId: this.deps.conversationId,
      generationId: this.generation,
      current: () => !this.ended,
      onRuntime: (runtime) => {
        this.runtime = runtime;
      },
      bootstrap: async () => ({ value: null }),
      exchange: (sdp) => this.deps.exchange(sdp, this.exchanging.signal),
      emit: (raw) => {
        if (this.ended) return;
        if (raw.type === 'fatal_error' || raw.type === 'disconnected') {
          this.finish('realtime_disconnected');
          return;
        }
        if (raw.type === 'connected') {
          this.called = true;
          this.set({ orb: this.snapshot.muted ? 'muted' : 'listening' });
        }
        if (raw.type === 'remote_audio_track') this.followSpeech();
        try {
          const event = projectEvent(raw);
          if (event) this.send({ type: 'event', event });
        } catch {
          this.finish('realtime_disconnected');
        }
      },
    });
  }

  /** Buddy lip-syncs to the call's speech, read from its stream (the audio itself is untouched). */
  private followSpeech() {
    const stream = this.runtime?.session?.audio.srcObject;
    this.unfollowLevel?.();
    this.unfollowLevel =
      stream instanceof MediaStream
        ? followStreamLevel(stream, (level, shape) =>
            setBuddyVoiceLevel(level, shape),
          )
        : null;
  }

  /** OpenAI's call: say when the default microphone stands in, and follow the device choice. */
  private followCall() {
    const call = this.runtime?.session;
    if (!call || this.ended) return;
    this.micChosen = deviceChoice().input;
    this.watchTrack(call.stream, this.micChosen);
    this.unchoose = onDeviceChoice(() => void this.switchDevices());
  }

  private watchTrack(stream: MediaStream | undefined, chosen: string) {
    const track = stream?.getAudioTracks()[0];
    if (!track) return;
    const used = track.getSettings?.().deviceId;
    this.set({ device: chosen && used && used !== chosen ? 'input' : null });
    // The device went away: the default takes over at once.
    track.addEventListener('ended', () => void this.switchMicrophone());
  }

  private micChosen = '';

  private async switchDevices() {
    const call = this.runtime?.session;
    if (!call || this.ended) return;
    const chosen = deviceChoice();
    const audio = call.audio as HTMLAudioElement & {
      setSinkId?(id: string): Promise<void>;
    };
    if (canChooseOutput() && audio.setSinkId)
      await audio.setSinkId(chosen.output).catch(() => undefined);
    if (chosen.input !== this.micChosen) await this.switchMicrophone();
  }

  /** Put the chosen microphone (or the default) on the call in place of the one it has. */
  private async switchMicrophone() {
    const call = this.runtime?.session;
    if (!call || this.ended) return;
    const chosen = deviceChoice().input;
    this.micChosen = chosen;
    let opened: Awaited<ReturnType<typeof openMicrophone>>;
    try {
      opened = await openMicrophone(CAPTURE_CONSTRAINTS, chosen);
    } catch {
      this.set({ device: 'no-input' });
      return;
    }
    const track = opened.stream.getAudioTracks()[0];
    const sender = call.pc
      .getSenders()
      .find((item) => item.track?.kind === 'audio' || item.track === null);
    if (this.ended || !track || !sender || this.runtime?.session !== call) {
      opened.stream.getTracks().forEach((item) => item.stop());
      return;
    }
    track.enabled = !this.snapshot.muted;
    await sender.replaceTrack(track);
    call.stream?.getTracks().forEach((item) => item.stop());
    call.stream = opened.stream;
    this.watchTrack(opened.stream, chosen);
  }

  private connect(ticket: string) {
    const socket = this.deps.openSocket();
    this.socket = socket;
    socket.binaryType = 'arraybuffer';
    socket.onopen = () => {
      socket.send(JSON.stringify({ type: 'hello', ticket }));
      // It hears of this before any sound.
      if (this.muted) this.send({ type: 'mute', muted: true });
    };
    socket.onmessage = (message) => this.receive(message.data);
    socket.onclose = () => {
      if (this.socket !== socket || this.ended) return;
      this.socket = null;
      // One quiet retry with a fresh ticket covers a dropped phone connection.
      if (!this.reconnected && !this.ready) {
        this.reconnected = true;
        this.audio?.flush();
        this.set({ orb: 'connecting' });
        this.deps
          .ticket()
          .then((next) => !this.ended && this.connect(next))
          .catch(() => this.finish('realtime_disconnected'));
        return;
      }
      this.finish('realtime_disconnected');
    };
  }

  private receive(data: unknown) {
    if (data instanceof ArrayBuffer) {
      if (data.byteLength < 5 || !this.audio) return;
      const view = new DataView(data);
      if (view.getUint8(0) !== 1) return;
      this.audio.play(view.getUint32(1, true), new Int16Array(data.slice(5)));
      return;
    }
    if (typeof data !== 'string') return;
    let event: Record<string, unknown>;
    try {
      event = JSON.parse(data);
    } catch {
      return;
    }
    switch (event.type) {
      case 'ready':
        this.notices.clear(); // A new connection tells the time left again.
        this.audio?.setOutputRate(Number(event.output_sample_rate) || 24000);
        this.set({
          orb:
            this.relayed || this.called
              ? this.shown('listening')
              : 'connecting',
          canShare: event.sees_images === true ? 'yes' : 'no',
        });
        if (event.sees_images !== true) this.share.stop('', false);
        else if (this.share.state)
          this.send({ type: 'share', source: this.share.state.source });
        this.ready?.();
        this.ready = null;
        break;
      case 'state':
        this.set({
          // OpenAI's call connects in the browser: until it's up nobody hears the person, whatever the host says.
          orb:
            this.relayed || this.called
              ? this.shown(String(event.state) as VoiceOrb)
              : 'connecting',
          muted: this.muted || Boolean(event.muted),
        });
        break;
      case 'caption':
        this.set(
          event.role === 'user'
            ? { you: { text: String(event.text ?? ''), final: true } }
            : { rowBot: { text: String(event.text ?? ''), final: true } },
        );
        break;
      case 'flush':
        this.audio?.flush();
        break;
      case 'sharing':
        if (!event.source) {
          this.share.stop('', false);
          this.showStills(false);
        }
        break;
      case 'say':
        this.say(event);
        break;
      case 'event_result':
        this.result(event);
        break;
      case 'notice': {
        const code = String(event.code ?? '');
        // The host took no share: the camera or screen is let go of here too.
        if (code === 'voice_share_unavailable') {
          this.share.stop('', false);
          this.showStills(false);
        }
        this.notices.say(code);
        break;
      }
      case 'ending':
        if (event.code) this.notices.stay(this.ending(event));
        else this.notices.clear();
        break;
      case 'ended':
        this.finish('', this.over(event));
        break;
      case 'error':
        this.finish(String(event.code ?? ''));
        break;
    }
  }

  /** Why voice stops in a minute: it is quiet, Row-Bot is left alone with it, or the provider allows no longer. */
  private ending(event: Record<string, unknown>) {
    if (event.code === 'voice_provider_limit')
      return `Live voice stops in a minute. ${COMPANIES[this.deps.transport]} ends it after ${Number(event.minutes)} minutes.`;
    const why =
      event.code === 'voice_alone'
        ? 'you haven’t talked for a while'
        : 'it’s quiet';
    return `Live voice stops in a minute because ${why}. ${
      this.snapshot.muted ? 'Unmute' : 'Say something'
    } to keep it on.`;
  }

  private over(event: Record<string, unknown>) {
    const minutes = Number(event.minutes);
    return `${
      event.code === 'voice_provider_limit'
        ? `${COMPANIES[this.deps.transport]} ends Live voice after ${minutes} minutes.`
        : event.code === 'voice_alone'
          ? `Live voice stopped after ${minutes} minutes without talking.`
          : `Live voice stopped after ${minutes} quiet minutes.`
    } Start it again to go on talking.`;
  }

  private meta(extra: Record<string, unknown> = {}) {
    return {
      thread_id: this.deps.conversationId,
      generation_id: this.generation,
      ...extra,
    };
  }

  /** OpenAI: what Row-Bot asks the front to say, worded by the host. */
  private say(event: Record<string, unknown>) {
    const runtime = this.runtime;
    const text = String(event.text ?? '');
    if (!runtime || !text || text.length > 8192) return;
    if (event.kind === 'function_output') {
      const call = String(event.call_id ?? '');
      if (IDENTIFIER.test(call))
        runtime.sendFunctionOutput(call, text, this.meta());
    } else
      runtime.sendRunEvent(
        text,
        this.meta({ origin: event.kind === 'final' ? 'final' : 'status' }),
      );
  }

  private result(event: Record<string, unknown>) {
    const runtime = this.runtime;
    if (!runtime) return;
    const next = String(event.run_id ?? '');
    if (next && next !== this.generation && next.length <= 128) {
      runtime.setGeneration(
        this.deps.sessionId,
        this.deps.conversationId,
        this.generation,
        next,
      );
      this.generation = next;
    }
    const call = String(event.call_id ?? '');
    const output = String(event.function_output ?? '');
    if (call && output && IDENTIFIER.test(call) && output.length <= 8192)
      runtime.sendFunctionOutput(
        call,
        output,
        this.meta({ silent: Boolean(event.silent) }),
      );
  }

  /** While sharing, a still now and then about every two seconds (the host relays one a second at most). */
  private showStills(on: boolean) {
    if (this.showing) clearInterval(this.showing);
    this.showing = null;
    if (!on) return;
    const show = async () => {
      const data = await this.share.still();
      const socket = this.socket;
      // A slow link keeps its audio: a still waits for the next round.
      if (
        data &&
        socket?.readyState === OPEN &&
        // A new connection is told of the sharing first, once it is ready.
        this.snapshot.orb !== 'connecting' &&
        socket.bufferedAmount < 64 * 1024
      )
        sendStill(socket, data);
    };
    void show();
    this.showing = setInterval(() => void show(), LIVE_STILL_MS);
  }

  startShare(source: ShareSource) {
    if (this.ended || this.snapshot.canShare !== 'yes')
      return Promise.resolve();
    return this.share.start(source);
  }

  stopShare() {
    this.share.stop();
  }

  switchCamera() {
    return this.share.switchCamera();
  }

  private inputLevel(level: number) {
    const now = performance.now();
    if (now - this.levelAt < 66) return;
    this.levelAt = now;
    this.set({ inputLevel: Math.min(1, level * 4) });
  }

  private sendAudio(pcm: ArrayBuffer) {
    const socket = this.socket;
    if (
      socket?.readyState !== OPEN ||
      this.snapshot.muted ||
      this.snapshot.orb === 'connecting'
    )
      return;
    // Keep latency low on a slow link: drop audio rather than queue it.
    if (socket.bufferedAmount > 64 * 1024) return;
    socket.send(pcm);
  }

  /** The host's state as the bar shows it: a host that listens hears nothing while muted here. */
  private shown(state: VoiceOrb): VoiceOrb {
    return state === 'listening' && this.muted ? 'muted' : state;
  }

  private send(message: Record<string, unknown>) {
    const socket = this.socket;
    if (socket?.readyState === OPEN) socket.send(JSON.stringify(message));
  }

  setMuted(muted: boolean) {
    this.muted = muted;
    this.audio?.setMicEnabled(!muted);
    const call = this.runtime?.session;
    call?.stream?.getAudioTracks().forEach((track) => (track.enabled = !muted));
    this.set({
      muted,
      orb:
        muted && this.snapshot.orb === 'listening'
          ? 'muted'
          : this.snapshot.orb,
    });
    this.send({ type: 'mute', muted });
  }

  /** Live voice is always hands-free: the provider decides when a turn ends. */
  hold() {}

  stopSpeaking() {
    this.runtime?.cancelActiveOutput('stop_speaking');
    this.send({ type: 'stop_speaking' });
  }

  async resume() {}

  async end() {
    // Before the host hears of the end: an exchange still under way is cancelled, never sent to a gone session.
    this.exchanging.abort();
    this.send({ type: 'end' });
    this.finish('');
    await this.stopped;
  }

  private finish(code: string, notice = '') {
    if (this.ended) return;
    this.ended = true;
    this.exchanging.abort();
    this.ready?.();
    this.ready = null;
    // However it ends, the host's lease goes too, so voice can start again.
    this.stopped = this.deps.stop().catch(() => undefined);
    const socket = this.socket;
    this.socket = null;
    if (socket) {
      socket.onclose = null;
      socket.close();
    }
    this.audio?.close();
    this.presence?.release();
    this.presence = null;
    this.unfollowLevel?.();
    this.unfollowLevel = null;
    this.unchoose?.();
    this.unchoose = null;
    this.showStills(false);
    this.share.stop('', false);
    void this.runtime?.stop();
    setBuddyVoiceLevel(0);
    this.notices.clear();
    this.set({
      orb: 'ended',
      notice,
      error: code ? (ERRORS[code] ?? voiceError(code)) : '',
    });
    setBuddyListening(false);
  }
}
