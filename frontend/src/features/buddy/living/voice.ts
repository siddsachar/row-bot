import { NEUTRAL_MOUTH, type MouthShape } from './viseme';

/**
 * Speech loudness for lip sync. While Buddy's voice plays, the talk controls
 * follow the clip's loudness envelope (read from its WAV samples, so the
 * audio itself is never rerouted) and living Buddies read it every frame. A
 * level not refreshed for a quarter second counts as silence.
 */
let level = 0;
let updated = -Infinity;
// The mouth's shape while it speaks (painted mouths blend by it; see viseme.ts).
let shape: MouthShape = NEUTRAL_MOUTH;

function keepLevel(value: number, next: MouthShape = NEUTRAL_MOUTH) {
  level = Number.isFinite(value) ? Math.max(0, Math.min(1, value)) : 0;
  const unit = (part: number) =>
    Number.isFinite(part) ? Math.max(0, Math.min(1, part)) : 0;
  shape = { round: unit(next.round), wide: unit(next.wide) };
  updated = performance.now();
}

export function setBuddyVoiceLevel(value: number, next?: MouthShape) {
  const was = level;
  keepLevel(value, next);
  share(was > 0 !== level > 0);
}

/** How rounded or wide the speaking mouth is now (neutral when silent). */
export function buddyVoiceShape(now = performance.now()): MouthShape {
  return now - updated < 250 && level > 0 ? shape : NEUTRAL_MOUTH;
}

export function buddyVoiceLevel(now = performance.now()): number {
  return now - updated < 250 ? level : 0;
}

let listening = false;
let heard = -Infinity;

/** Row-Bot Voice is listening to the person: Buddy listens too. */
export function setBuddyListening(value: boolean) {
  const changed = value !== listening;
  listening = value;
  share(changed);
}

export function buddyListening(now = performance.now()): boolean {
  // Told by another window: only while it keeps saying so.
  return listening && (!receiving || now - heard < 2000);
}

/**
 * The desktop pet is its own window: the main window shares Buddy's voice
 * state with it on a same-origin channel (two numbers, about 25 times a
 * second while it speaks; nothing else).
 */
const CHANNEL = 'row-bot-buddy-voice';
type Channel = Pick<BroadcastChannel, 'postMessage' | 'close'> & {
  onmessage: ((event: MessageEvent) => void) | null;
};
type ChannelClass = new (name: string) => Channel;
let outbound: Channel | null = null;
let receiving = false;
let sentAt = -Infinity;

function share(now: boolean) {
  if (!outbound) return;
  const at = performance.now();
  // While it speaks, about 25 a second; while it listens, twice a second.
  if (!now && at - sentAt < (level > 0 ? 40 : 500)) return;
  sentAt = at;
  outbound.postMessage({ listening, level, ...shape });
}

/** The main window: tell other windows (the desktop pet) how Buddy should listen and talk. */
export function shareBuddyVoice(
  Channel: ChannelClass | undefined = globalThis.BroadcastChannel,
): () => void {
  if (typeof Channel !== 'function') return () => undefined;
  const channel = new Channel(CHANNEL);
  outbound = channel;
  return () => {
    if (outbound === channel) outbound = null;
    channel.close();
  };
}

/** The desktop pet: Buddy listens and lip-syncs to voice in the main window. */
export function receiveBuddyVoice(
  Channel: ChannelClass | undefined = globalThis.BroadcastChannel,
): () => void {
  if (typeof Channel !== 'function') return () => undefined;
  const channel = new Channel(CHANNEL);
  receiving = true;
  channel.onmessage = (event) => {
    const data = (event.data ?? {}) as {
      listening?: unknown;
      level?: unknown;
      round?: unknown;
      wide?: unknown;
    };
    listening = data.listening === true;
    heard = performance.now();
    const part = (value: unknown) => (typeof value === 'number' ? value : 0);
    keepLevel(part(data.level), {
      round: part(data.round),
      wide: part(data.wide),
    });
  };
  return () => {
    receiving = false;
    channel.close();
  };
}

const WINDOW_MS = 20;

/**
 * Loudness per 20 ms of a 16-bit PCM WAV, scaled so its loud parts reach 1.
 * Anything else (compressed audio, a malformed header) gives null.
 */
export function wavEnvelope(buffer: ArrayBuffer): Float32Array | null {
  const view = new DataView(buffer);
  const text = (offset: number) =>
    String.fromCharCode(...new Uint8Array(buffer, offset, 4));
  if (buffer.byteLength < 44 || text(0) !== 'RIFF' || text(8) !== 'WAVE')
    return null;
  let channels = 0;
  let rate = 0;
  let bits = 0;
  let offset = 12;
  while (offset + 8 <= buffer.byteLength) {
    const id = text(offset);
    const size = view.getUint32(offset + 4, true);
    const body = offset + 8;
    if (id === 'fmt ' && size >= 16) {
      if (view.getUint16(body, true) !== 1) return null;
      channels = view.getUint16(body + 2, true);
      rate = view.getUint32(body + 4, true);
      bits = view.getUint16(body + 14, true);
    } else if (id === 'data') {
      if (bits !== 16 || !channels || !rate) return null;
      const frames = Math.floor(
        Math.min(size, buffer.byteLength - body) / (2 * channels),
      );
      const perWindow = Math.max(1, Math.round((rate * WINDOW_MS) / 1000));
      const envelope = new Float32Array(Math.ceil(frames / perWindow));
      for (let w = 0; w < envelope.length; w++) {
        let sum = 0;
        const start = w * perWindow;
        const end = Math.min(frames, start + perWindow);
        for (let frame = start; frame < end; frame++) {
          const sample =
            view.getInt16(body + frame * 2 * channels, true) / 32768;
          sum += sample * sample;
        }
        envelope[w] = Math.sqrt(sum / Math.max(1, end - start));
      }
      const sorted = Float32Array.from(envelope).sort();
      const loud = sorted[Math.floor(sorted.length * 0.95)] || 1;
      for (let i = 0; i < envelope.length; i++)
        envelope[i] = Math.min(1, envelope[i] / loud);
      return envelope;
    }
    offset = body + size + (size % 2);
  }
  return null;
}

/** Keep Buddy's voice level in step with a playing clip; returns a stop. */
export function followBuddyVoice(
  audio: HTMLMediaElement,
  envelope: Float32Array,
): () => void {
  const timer = window.setInterval(() => {
    const index = Math.floor((audio.currentTime * 1000) / WINDOW_MS);
    setBuddyVoiceLevel(audio.paused ? 0 : (envelope[index] ?? 0));
  }, 40);
  return () => {
    window.clearInterval(timer);
    setBuddyVoiceLevel(0);
  };
}
