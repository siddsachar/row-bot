/**
 * Row-Bot Voice in the browser: one socket on Row-Bot's own origin carries the
 * person's 16 kHz microphone frames up and the assistant's speech and events
 * down. The host decides turns, barge-in and what to say; this side captures,
 * plays, ducks and flushes on its word, and shows the state. While the person
 * shares their camera or screen, the host asks for a still at the end of each
 * spoken turn and this side sends one.
 */
import { setBuddyListening, setBuddyVoiceLevel } from '../buddy/living/voice';
import { clientError } from '../../api/errors';
import type { VoiceSocket } from '../../api/types';
import { BrowserVoiceAudio, type VoiceAudio } from './voice-audio';
import { approvalQuestion } from '../shell/tool-activity';
import type { DeviceNotice } from './devices';
import { VoicePresence } from './presence';
import {
  BrowserShare,
  sendStill,
  VoiceShare,
  type ShareCapture,
  type ShareSource,
  type ShareState,
} from './share';

const OPEN = 1;

export type VoiceOrb =
  | 'connecting'
  | 'listening'
  | 'thinking'
  | 'speaking'
  | 'waiting'
  | 'muted'
  | 'paused'
  | 'ended';

/** What Row-Bot's line was: its answer, or a line it says on its own while working. */
export type VoiceSpeechKind =
  'answer' | 'control' | 'progress' | 'approval' | 'later';

export type VoiceCaption = {
  text: string;
  final: boolean;
  kind?: VoiceSpeechKind;
  /** The language it is in (a code such as "fr"), when known. */
  language?: string;
};

/** The run's waiting approval: its card's title, and `voice` when a spoken yes or no may answer it.
 * `workflow`: the workflow a Say to run phrase started, when the card is in its run's chat, not this one.
 * `left`: asked about before a drop. The new host session doesn't know the card, so it never says it is gone. */
export type VoiceApproval = {
  id: string;
  title: string;
  voice: boolean;
  workflow?: string;
  left?: boolean;
};

/** The title the approval card shows ("Move a file?"), from the same fields and the same wording. */
export function cardTitle(card: unknown): string {
  const view = (card ?? {}) as {
    action_label?: string;
    question?: string;
    app?: { name: string; tool?: string };
  };
  return view.question || approvalQuestion(view.action_label ?? '', view.app);
}

export type VoiceLatency = {
  last: Record<string, number>;
  summary: {
    turns: number;
    stages: Record<string, { p50: number; p90: number }>;
  };
};

export type VoiceSnapshot = {
  orb: VoiceOrb;
  muted: boolean;
  held: boolean;
  pushToTalk: boolean;
  captionsDefault: boolean;
  you: VoiceCaption | null;
  rowBot: VoiceCaption | null;
  inputLevel: number;
  latency: VoiceLatency | null;
  approval: VoiceApproval | null;
  error: string;
  /** Something the person is told while voice goes on (a picture that was refused), or ''. */
  notice: string;
  /** The language the person was last heard speaking (a code), or null. */
  heard: string | null;
  /** A language Row-Bot's voice can't speak: its answers in it stay on screen. */
  unspoken: string | null;
  /** The camera or screen being shared, or null. */
  share: ShareState | null;
  /**
   * Whether sharing can start: yes; blind (this chat's model can't see
   * images, so the bar says so); no (hidden: still connecting, or a Live
   * voice provider that takes no images).
   */
  canShare: 'yes' | 'blind' | 'no';
  /** Cloud speech parts the person chose that run locally for now: their key is missing. */
  fallbacks: VoiceFallback[];
  /** The chosen microphone or speaker isn't connected, so the default is used (or no microphone is left). */
  device: DeviceNotice | null;
  /** The microphone is waiting on the person's permission prompt (VF4). */
  askingMic?: boolean;
};

/** How long the microphone may take to open before the bar says it waits for permission (VF4). */
const ASKING_AFTER_MS = 1000;

/**
 * Watch the microphone opening: when it takes long enough that the person is
 * answering a permission prompt, `asking` says so until `done()`, and `done()`
 * returns true. The first ticket lasts 30 s, so the caller then gets a fresh
 * one (VF4).
 */
export function askingForMic(asking: (on: boolean) => void) {
  let waited = false;
  const timer = setTimeout(() => {
    waited = true;
    asking(true);
  }, ASKING_AFTER_MS);
  return {
    done() {
      clearTimeout(timer);
      if (waited) asking(false);
      return waited;
    },
  };
}

/**
 * What the microphone hears before the host is ready (it loads its speech
 * models first): up to 15 s of 20 ms frames, sent once it listens, so the
 * first words of a cold start are not lost.
 */
const BACKLOG_FRAMES = 750;
/** Unsent audio past which live frames are dropped rather than queued, to keep latency low. */
const SEND_LIMIT = 64 * 1024;

/**
 * A connection that is lost is tried again for this long, with these pauses in between (the last one repeats),
 * and at once when the browser is online again.
 */
const TRY_FOR_MS = 20_000;
const TRY_PAUSES_MS = [0, 1000, 2000, 3000, 4000, 5000];
/** One try waits this long for its ticket and its socket. */
const ONE_TRY_MS = 5000;
/** A connection that worked this long starts the count afresh; the most tries without one that did. */
const STEADY_MS = 5000;
const MOST_TRIES = 12;

/** Why the host won't give this page its voice back, in words; '' when it may yet (it wasn't reached, or is busy). */
function refusal(error: unknown): string {
  const { code = '', status = 0 } = (error ?? {}) as {
    code?: string;
    status?: number;
  };
  if (!code && !status) return '';
  const later = status >= 500 || status === 408 || status === 429;
  // Other windows hold every voice there is: waiting some seconds doesn't change that.
  if (later && code !== 'voice_session_limit') return '';
  return NOT_STARTED[code] ?? clientError(error).message;
}

/** A chosen cloud service standing in for: "listen" (speech to text) or "speak" (its voice). */
export type VoiceFallback = { part: 'listen' | 'speak'; company: string };

export type VoiceSessionDeps = {
  openSocket(): VoiceSocket;
  /** A fresh single-use ticket (the first comes with the start). */
  ticket(): Promise<string>;
  /** Stop the lease on the host (best effort when the socket is gone). */
  stop(): Promise<unknown>;
  audio?: VoiceAudio;
  share?: ShareCapture;
};

const ERRORS: Record<string, string> = {
  voice_policy_changed:
    'The model or approval setting changed. End voice and start it again.',
  revision_conflict:
    'This chat changed. End voice and start it again to keep talking.',
  generation_active: 'Row-Bot is still working on something here.',
  voice_admission_failed: 'Row-Bot could not take that. Try saying it again.',
  voice_phrase_gone:
    'That workflow is no longer there, so its phrase did nothing.',
  microphone: 'Row-Bot can’t use the microphone. Check its permission.',
  no_microphone: 'No microphone was found.',
  microphone_failed: 'The microphone couldn’t start. Try again.',
  disconnected: 'Voice disconnected.',
  cloud_speech_failed:
    'The speech service didn’t answer, so that wasn’t heard. Check your key in Settings › Voice.',
  cloud_voice_failed:
    'The voice service didn’t answer, so that stays on screen. Check your key in Settings › Voice.',
  cloud_key_missing:
    'A speech service key is missing. Add it in Settings › Voice.',
  whisper_model_missing:
    'Row-Bot needs a speech model to hear you. Set one up in Voice settings.',
  kokoro_model_missing:
    'Row-Bot needs the Kokoro voice to answer you. Set it up in Voice settings.',
  speech_engine_closed:
    'Voice stopped: the speech engine closed. Start Talk again.',
  voice_start_failed:
    'Voice couldn’t start. Start Talk again; if it happens again, check Settings › Voice.',
};

/**
 * Why voice couldn't start, as the host says on the socket before it closes, where the words differ
 * from a refused start's (`api/errors.ts`). The other codes it can send use `ERRORS`.
 */
const NOT_STARTED: Record<string, string> = {
  speech_model_missing:
    'Voice can’t start: the speech model isn’t downloaded. Download it in Settings › Voice, or choose Whisper.',
  sensevoice_unavailable:
    'Voice can’t start: SenseVoice isn’t ready. Install it in Settings › Voice, or choose Whisper.',
  voice_provider_unavailable:
    'Voice can’t start: the voice service you chose isn’t available. Choose another in Settings › Voice.',
  voice_output_unavailable:
    'Voice stopped: Row-Bot’s voice couldn’t be played. Start Talk again.',
  voice_session_busy:
    'Voice is in use in another window. Finish it there, then start Talk again.',
  voice_session_expired: 'This voice session ended. Start Talk again.',
  action_denied: 'This voice session ended. Start Talk again.',
};

/** Faults that end voice whenever they come: the bar says why, and the next Talk starts afresh. */
const ENDING = new Set(['speech_engine_closed']);

/** What the person is told while voice goes on. */
const NOTICES: Record<string, string> = {
  voice_share_unavailable:
    'This chat’s model can’t see images, so nothing can be shared.',
  voice_share_paused: 'Voice is paused. Resume it to share.',
  voice_still_refused:
    'A picture of what you share couldn’t be sent. You can keep talking.',
};

/** How long a passing notice stays, after it was last said. */
const NOTICE_MS = 8000;

/** The voice bar's notice: one that passes after a few seconds, over one that stays. */
export class VoiceNotices {
  private timer: ReturnType<typeof setTimeout> | undefined;
  private staying = '';

  constructor(
    private show: (notice: string) => void,
    private words: Record<string, string> = NOTICES,
  ) {}

  say(code: string) {
    const notice = this.words[code];
    if (!notice) return;
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this.show(this.staying), NOTICE_MS);
    this.show(notice);
  }

  stay(notice: string) {
    this.staying = notice;
    this.show(notice);
  }

  clear() {
    this.staying = '';
    clearTimeout(this.timer);
    this.show('');
  }
}

/** Why the microphone could not start, as one of the codes above. */
export function microphoneError(error: unknown) {
  const name = (error as { name?: string })?.name ?? '';
  if (name === 'NotAllowedError' || name === 'SecurityError')
    return 'microphone';
  if (name === 'NotFoundError' || name === 'OverconstrainedError')
    return 'no_microphone';
  return 'microphone_failed';
}

function fallbacksOf(value: unknown): VoiceFallback[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item) => {
    const row = (item ?? {}) as { part?: unknown; company?: unknown };
    return (row.part === 'listen' || row.part === 'speak') &&
      typeof row.company === 'string'
      ? [{ part: row.part, company: row.company }]
      : [];
  });
}

/** A voice failure in words; `otherwise` is what else is known about a code with none here. */
export function voiceError(
  code: string,
  otherwise = 'Voice stopped working. End it and start again.',
) {
  return ERRORS[code] ?? otherwise;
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
  approval: null,
  error: '',
  notice: '',
  heard: null,
  unspoken: null,
  share: null,
  canShare: 'no',
  fallbacks: [],
  device: null,
};

export class VoiceSession {
  private snapshot: VoiceSnapshot = INITIAL;
  private listeners = new Set<() => void>();
  private socket: VoiceSocket | null = null;
  private audio: VoiceAudio;
  private pendingCaptions = new Map<number, VoiceCaption>();
  private reported = new Set<number>();
  private ended = false;
  /** When this connection began to work: null before it does, and while a lost one is tried again. */
  private worksSince: number | null = null;
  /** A connection of this session worked once: a lost one is tried again. */
  private worked = false;
  private lostAt = 0;
  private tries = 0;
  /** Counts up whenever a try is over: what an earlier one still brings is not for this one. */
  private attempt = 0;
  private trying: ReturnType<typeof setTimeout> | undefined;
  /**
   * The person muted, or voice paused (its microphone let go of). Kept here:
   * a new host session starts out listening, whatever the last one knew.
   */
  private muted = false;
  private paused = false;
  /** The host said it is ready on this socket (its models loaded). */
  private ready = false;
  /** Audio messages this connection brought: with its idle, the host knows whether all it sent has played. */
  private received = 0;
  private wakeLock: { release(): Promise<void> } | null = null;
  private levelAt = 0;
  private share: VoiceShare;
  private presence: VoicePresence | null = null;
  private notices = new VoiceNotices((notice) => this.set({ notice }));
  /** The microphone's frames from its opening until the host first listens; then null. */
  private backlog: ArrayBuffer[] | null = [];
  /** How much of that backlog may still sit unsent, so live audio behind it is not dropped. */
  private draining = 0;

  constructor(
    private deps: VoiceSessionDeps,
    private firstTicket: string,
  ) {
    this.audio = deps.audio ?? new BrowserVoiceAudio();
    this.share = new VoiceShare(deps.share ?? new BrowserShare(), {
      changed: (share, error) => this.set(error ? { share, error } : { share }),
      tell: (source) => this.send({ type: 'share', source }),
    });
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
    const asking = askingForMic((askingMic) => this.set({ askingMic }));
    try {
      await this.audio.startCapture({
        frame: (pcm) => this.sendAudio(pcm),
        level: (level) => this.inputLevel(level),
        device: (device) => this.set({ device }),
      });
    } catch (error) {
      asking.done();
      this.finish(microphoneError(error));
      return;
    }
    if (asking.done() && !this.ended) {
      try {
        ticket = await this.deps.ticket();
      } catch {
        this.finish('disconnected');
        return;
      }
    }
    if (this.ended) return;
    this.presence = new VoicePresence({
      mute: (muted) => this.setMuted(muted),
      end: () => void this.end(),
    });
    this.presence.update(this.snapshot);
    this.audio.onPlayback({
      started: (segment, delayMs) => this.played(segment, delayMs),
      idle: () =>
        this.send({ type: 'playback', state: 'idle', played: this.received }),
      level: (level, shape) => setBuddyVoiceLevel(level, shape),
    });
    this.connect(ticket);
    void this.holdWakeLock();
  }

  private connect(ticket: string) {
    const socket = this.deps.openSocket();
    this.socket = socket;
    this.ready = false;
    this.received = 0;
    // A new host session counts its sentences from one again.
    this.pendingCaptions.clear();
    this.reported.clear();
    socket.binaryType = 'arraybuffer';
    socket.onopen = () => {
      if (this.socket !== socket) return;
      // It answers now: loading its speech models may take it longer than one try.
      if (this.worked) this.giveUpAfter(TRY_FOR_MS);
      socket.send(JSON.stringify({ type: 'hello', ticket }));
      // It hears of these before any sound.
      if (this.muted) this.send({ type: 'mute', muted: true });
      if (this.snapshot.held) this.send({ type: 'hold', held: true });
    };
    socket.onmessage = (message) => {
      if (this.socket === socket) this.receive(message.data);
    };
    socket.onclose = () => {
      if (this.socket !== socket || this.ended) return;
      this.socket = null;
      if (!this.worked) this.finish('disconnected');
      else if (this.worksSince === null) this.tryLater();
      else this.lost();
    };
  }

  /** The host listens on this connection. */
  private works() {
    if (this.worksSince !== null) return;
    this.worksSince = Date.now();
    this.worked = true;
    clearTimeout(this.trying);
    window.removeEventListener('online', this.online);
  }

  /** The connection is gone (a phone between two networks): what it left is put away, and it is tried again. */
  private lost() {
    this.lostAt = Date.now();
    if (this.lostAt - (this.worksSince ?? 0) >= STEADY_MS) this.tries = 0;
    this.worksSince = null;
    this.audio.flush();
    const { you, approval } = this.snapshot;
    this.set({
      orb: 'connecting',
      // Half heard: the new host session never gets the rest.
      you: you?.final ? you : null,
      // Only the host session that asked about a card takes a spoken answer to it.
      approval: approval && { ...approval, voice: false, left: true },
      // The new one says it again if it still holds.
      error: '',
    });
    window.addEventListener('online', this.online);
    this.tryLater();
  }

  /** The try that runs is over, if one does; the next comes after its pause, until the time is up. */
  private tryLater() {
    this.dropTry();
    const pause = TRY_PAUSES_MS[Math.min(this.tries, TRY_PAUSES_MS.length - 1)];
    if (
      this.tries >= MOST_TRIES ||
      Date.now() + pause - this.lostAt > TRY_FOR_MS
    ) {
      this.finish('disconnected');
      return;
    }
    this.tries += 1;
    if (pause) this.trying = setTimeout(() => void this.tryAgain(), pause);
    else void this.tryAgain();
  }

  /** Never two connections at a time: the one still opening is closed before another is asked for. */
  private dropTry() {
    clearTimeout(this.trying);
    this.attempt += 1;
    const socket = this.socket;
    this.socket = null;
    if (!socket) return;
    socket.onclose = null;
    socket.close();
  }

  private giveUpAfter(ms: number) {
    clearTimeout(this.trying);
    this.trying = setTimeout(() => this.tryLater(), ms);
  }

  /** One try: a fresh ticket, then a socket for it. */
  private async tryAgain() {
    const attempt = this.attempt;
    this.giveUpAfter(ONE_TRY_MS);
    try {
      const ticket = await this.deps.ticket();
      if (attempt === this.attempt) this.connect(ticket);
    } catch (error) {
      if (attempt !== this.attempt) return;
      const words = refusal(error);
      if (words) this.finish('disconnected', words);
      else this.tryLater();
    }
  }

  /** The browser is online again: no pause is waited out, nor a try made while it wasn't. */
  private online = () => {
    if (this.socket?.readyState === OPEN) return;
    this.dropTry();
    void this.tryAgain();
  };

  private receive(data: unknown) {
    if (data instanceof ArrayBuffer) {
      if (data.byteLength < 5) return;
      const view = new DataView(data);
      if (view.getUint8(0) !== 1) return;
      const segment = view.getUint32(1, true);
      this.received++;
      this.audio.play(segment, new Int16Array(data.slice(5)));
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
        this.ready = true;
        this.audio.setOutputRate(Number(event.output_sample_rate) || 24000);
        this.set({
          pushToTalk: Boolean(event.push_to_talk),
          captionsDefault: event.captions !== false,
          canShare: event.sees_images === false ? 'blind' : 'yes',
          fallbacks: fallbacksOf(event.fallbacks),
        });
        if (event.sees_images === false) this.share.stop('', false);
        // A reconnected socket is a new host session: it hears the sharing again.
        else if (this.share.state)
          this.send({ type: 'share', source: this.share.state.source });
        break;
      case 'sharing':
        // The host stopped it (a pause): the camera or screen is released here too.
        if (!event.source) this.share.stop('', false);
        break;
      case 'look':
        void this.look();
        break;
      case 'state': {
        const orb = String(event.state) as VoiceOrb;
        if (orb !== 'connecting') this.works();
        if (orb === 'paused') this.paused = true;
        this.set({
          orb: this.shown(orb),
          muted: this.muted || Boolean(event.muted),
        });
        if (orb === 'paused') this.audio.pauseCapture();
        if (orb !== 'connecting') this.sendBacklog();
        break;
      }
      case 'caption':
        if (event.role === 'user') {
          const language =
            typeof event.language === 'string' ? event.language : undefined;
          this.set({
            you: {
              text: String(event.text ?? ''),
              final: Boolean(event.final),
              language,
            },
            ...(language ? { heard: language } : {}),
          });
        } else if (event.spoken === false) {
          // A language the voice can't speak: nothing will play, so the words show now.
          this.set({
            rowBot: {
              text: String(event.text ?? ''),
              final: true,
              kind: (event.kind as VoiceSpeechKind | undefined) ?? 'answer',
            },
          });
        } else if (typeof event.segment === 'number') {
          this.pendingCaptions.set(event.segment, {
            text: String(event.text ?? ''),
            final: true,
            kind: (event.kind as VoiceSpeechKind | undefined) ?? 'answer',
          });
          this.audio.setOutputRate(Number(event.sample_rate) || 24000);
        }
        break;
      case 'unspoken':
        this.set({ unspoken: String(event.language ?? '') || null });
        break;
      case 'duck':
        this.audio.duck(Boolean(event.on));
        break;
      case 'flush':
        this.audio.flush();
        this.pendingCaptions.clear();
        break;
      case 'latency':
        this.set({ latency: event as unknown as VoiceLatency });
        break;
      case 'end':
        // The person said "End voice": it ends as the End voice button does.
        void this.end();
        break;
      case 'approval': {
        if (!event.approval_id) {
          this.set({ approval: null });
          break;
        }
        const id = String(event.approval_id);
        const title = cardTitle(event.card);
        const workflow = event.workflow ? String(event.workflow) : undefined;
        this.set({
          approval: { id, title, voice: event.voice === true, workflow },
        });
        // Row-Bot says the title the card shows, in the same words.
        this.send({ type: 'approval_title', approval_id: id, title });
        break;
      }
      case 'error': {
        const code = String(event.code ?? '');
        // This page's own earlier try still holds voice: another window's would have been refused a ticket.
        if (
          code === 'voice_session_busy' &&
          this.worked &&
          this.worksSince === null
        ) {
          this.tryLater();
          break;
        }
        // Before voice is ready an error is why it couldn't start: the host closes next, so voice
        // ends here with that reason rather than a bare "Voice disconnected."
        if (!this.ready || ENDING.has(code))
          this.finish(code || 'disconnected', NOT_STARTED[code]);
        else this.set({ error: voiceError(code) });
        break;
      }
      case 'error_over':
        // What went wrong works again; another fault's words stay.
        if (this.snapshot.error === voiceError(String(event.code ?? '')))
          this.set({ error: '' });
        break;
      case 'notice': {
        const code = String(event.code ?? '');
        // The host took no share: the camera or screen is let go of here too.
        if (code.startsWith('voice_share_')) this.share.stop('', false);
        this.notices.say(code);
        break;
      }
    }
  }

  /** The host's state as the bar shows it: a host that listens hears nothing while muted or paused here. */
  private shown(state: VoiceOrb): VoiceOrb {
    if (state !== 'listening' && state !== 'muted') return state;
    return this.paused ? 'paused' : this.muted ? 'muted' : state;
  }

  /** The host needs a still of what is shared, for the turn that just ended. */
  private async look() {
    const socket = this.socket;
    const data = await this.share.still();
    // Only the host session that asked gets it.
    if (data && socket === this.socket && socket?.readyState === OPEN)
      sendStill(socket, data);
  }

  startShare(source: ShareSource) {
    if (this.ended || this.snapshot.canShare !== 'yes')
      return Promise.resolve();
    if (this.paused) {
      this.notices.say('voice_share_paused');
      return Promise.resolve();
    }
    return this.share.start(source);
  }

  stopShare() {
    this.share.stop();
  }

  switchCamera() {
    return this.share.switchCamera();
  }

  private played(segment: number, delayMs: number) {
    const caption = this.pendingCaptions.get(segment);
    if (caption !== undefined) {
      this.pendingCaptions.delete(segment);
      this.set({ rowBot: caption, unspoken: null });
    }
    if (!this.reported.has(segment)) {
      this.reported.add(segment);
      this.send({
        type: 'playback',
        state: 'playing',
        segment,
        delay_ms: Math.max(0, Math.round(delayMs)),
      });
    }
  }

  private inputLevel(level: number) {
    const now = performance.now();
    // About fifteen updates a second is smooth for a meter, light for React.
    if (now - this.levelAt < 66) return;
    this.levelAt = now;
    this.set({ inputLevel: Math.min(1, level * 4) });
  }

  private sendAudio(pcm: ArrayBuffer) {
    if (this.backlog) {
      // Still connecting: keep what the person says until the host can hear it.
      if (this.snapshot.muted) return;
      this.backlog.push(pcm);
      if (this.backlog.length > BACKLOG_FRAMES) this.backlog.shift();
      return;
    }
    const socket = this.socket;
    if (
      socket?.readyState !== OPEN ||
      this.snapshot.muted ||
      this.snapshot.orb === 'paused' ||
      this.snapshot.orb === 'connecting'
    )
      return;
    // Keep latency low on a slow link: drop audio rather than queue it.
    if (socket.bufferedAmount > SEND_LIMIT + this.draining) return;
    if (socket.bufferedAmount <= SEND_LIMIT) this.draining = 0;
    socket.send(pcm);
  }

  /** The host listens for the first time: what was said meanwhile goes first, all of it, in order. */
  private sendBacklog() {
    const frames = this.backlog;
    this.backlog = null;
    const socket = this.socket;
    if (
      !frames ||
      socket?.readyState !== OPEN ||
      this.snapshot.orb !== 'listening'
    )
      return;
    frames.forEach((pcm) => socket.send(pcm));
    this.draining = frames.length * (frames[0]?.byteLength ?? 0);
  }

  private send(message: Record<string, unknown>) {
    const socket = this.socket;
    if (socket?.readyState === OPEN) socket.send(JSON.stringify(message));
  }

  setMuted(muted: boolean) {
    this.muted = muted;
    this.audio.setMicEnabled(!muted);
    this.set({
      muted,
      orb:
        muted && this.snapshot.orb === 'listening'
          ? 'muted'
          : this.snapshot.orb,
    });
    this.send({ type: 'mute', muted });
  }

  hold(held: boolean) {
    this.set({ held });
    this.send({ type: 'hold', held });
  }

  stopSpeaking() {
    this.send({ type: 'stop_speaking' });
  }

  async resume() {
    try {
      await this.audio.resumeCapture();
    } catch (error) {
      this.finish(microphoneError(error));
      return;
    }
    this.paused = false;
    this.send({ type: 'resume' });
    // A host session that never paused has no new state to say.
    if (this.snapshot.orb === 'paused')
      this.set({ orb: this.shown('listening') });
  }

  async end() {
    this.send({ type: 'end' });
    this.finish('');
    await this.stopped;
  }

  private stopped: Promise<unknown> = Promise.resolve();

  private finish(code: string, words?: string) {
    if (this.ended) return;
    this.ended = true;
    this.backlog = null;
    // However it ends, the host's lease goes too, so voice can start again.
    this.stopped = this.deps.stop().catch(() => undefined);
    window.removeEventListener('online', this.online);
    this.dropTry();
    this.audio.close();
    // Ending voice stops sharing: the camera or screen is released at once.
    this.share.stop('', false);
    setBuddyVoiceLevel(0);
    this.presence?.release();
    this.presence = null;
    void this.wakeLock?.release().catch(() => undefined);
    this.wakeLock = null;
    document.removeEventListener('visibilitychange', this.relock);
    this.notices.clear();
    this.set({
      orb: 'ended',
      notice: '',
      approval: null,
      error: words ?? (code ? voiceError(code) : ''),
    });
    setBuddyListening(false);
  }

  private relock = () => {
    if (document.visibilityState === 'visible' && !this.ended)
      void this.holdWakeLock();
  };

  private async holdWakeLock() {
    // Phones keep the screen on while talking; the lock is released on end.
    const lock = (
      navigator as Navigator & {
        wakeLock?: {
          request(type: 'screen'): Promise<{ release(): Promise<void> }>;
        };
      }
    ).wakeLock;
    if (!lock) return;
    document.addEventListener('visibilitychange', this.relock);
    try {
      this.wakeLock = await lock.request('screen');
    } catch {
      this.wakeLock = null;
    }
  }
}
