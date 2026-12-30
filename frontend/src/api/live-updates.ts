import type { LiveFrame } from './types';

/**
 * App-wide live updates (B407): one push channel for background state.
 *
 * Background work changes what the sidebar, Home and Monitor show without the
 * person asking: a workflow run starts, a helper finishes, an approval is
 * raised in another chat. The server keeps a revision per *topic* and sends
 * every open window the revisions (names and numbers only, never content) on
 * one authenticated stream: its open conversation's, or one of its own while
 * it shows none. A browser allows six connections to one address, all its
 * windows together, and a seventh request waits for ever. When a topic moves
 * on, whatever shows it reads it again at once through its normal API.
 *
 * Topics (the server's `row_bot.application.live_updates` lists who publishes):
 * - `conversations`: the conversation list, only for what its rows show
 *   (created, renamed, pinned, deleted, moved up; a conversation starting,
 *   waiting on the person or settling). The controller gathers a burst of
 *   them into one read of the list (`LIST_SIGNAL_WINDOW_MS`).
 * - `waits`: what conversations wait for (a wait or watch made, checked or
 *   ended): the sidebar's "Waiting for" and the waits' cards.
 * - `runs`: workflow runs started, finished, failed, stopped or waiting.
 * - `approvals`: approvals and questions raised, answered or expired.
 * - `helpers`: helper (agent) runs started, changing state or ended.
 * - `processes`: background processes started, stopped or ended.
 * - `monitor`: what Monitor lists as needing the person, and Row-Bot's own
 *   update (checked, found, moving, ready).
 * - `models`: the saved model catalog: refreshed, or a provider connected or
 *   disconnected (B411); a server added, or a model's check ended. The
 *   controller reads the pickers' models and the open chat again.
 * - `notices`: a new background notice, for windows with no conversation
 *   stream to carry it (Home, a new chat).
 * - `learning`: Row-Bot Learning (preview): a version, a comparison, the
 *   vault, a setting or a personal model's use changed.
 * - `proactive`: Proactive Row-Bot: a moment made, shown, settled or changed,
 *   a rule, a draft or an Activity line.
 * - `skill_offers`: "Save as a skill": an offer under a reply made or
 *   dismissed, a draft written or edited, or saved or rejected.
 * - `appearance`: the look saved, in Settings in any window or by Row-Bot
 *   from a chat, so every open window shows it.
 *
 * Subscribe with `controller.live.subscribe(topic, onChange)`, which returns
 * an unsubscribe, or in a component with `useLiveUpdate(topics, onChange)`
 * from `src/live.ts`. `onChange` carries nothing: read the state again.
 * The window's first connection is where things stand (its screens read as
 * they open); every later one (a reconnect, the window coming back into view,
 * a new server) fires every topic once, so nothing that changed meanwhile
 * stays missed. Keep a slow timer (a minute) only as a fallback for when the
 * stream is unavailable (`fallbackDue`).
 */
export type LiveTopic =
  | 'conversations'
  | 'runs'
  | 'approvals'
  | 'helpers'
  | 'processes'
  | 'monitor'
  | 'models'
  | 'notices'
  | 'learning'
  | 'proactive'
  | 'skill_offers'
  | 'waits'
  | 'appearance'
  | 'links'
  | 'chat_documents'
  | 'projects';

/** How often a screen re-reads anyway, for when the live stream is unavailable. */
export const LIVE_FALLBACK_MS = 60_000;

/**
 * Whether a timer read is due: always while the live stream is down (the
 * screen's own pace keeps it current), otherwise only once a minute since
 * `readAt`, as a fallback.
 */
export function fallbackDue(
  live: Pick<LiveUpdates, 'connected'> | null | undefined,
  readAt: number,
  now = Date.now(),
): boolean {
  return !live?.connected || now - readAt >= LIVE_FALLBACK_MS;
}

export type LiveTransport = {
  observeLive?(signal: AbortSignal): AsyncIterable<LiveFrame>;
  pollLive?(
    position: { after: number; epoch: string } | undefined,
    signal: AbortSignal,
  ): Promise<LiveFrame>;
};

const RETRY_MS = [1000, 2000, 5000, 10_000, 30_000];

const aborted = (error: unknown) =>
  (error as { name?: string } | null)?.name === 'AbortError';

export class LiveUpdates {
  private listeners = new Map<LiveTopic, Set<() => void>>();
  private seen: LiveFrame | null = null;
  private baseline: Pick<LiveFrame, 'epoch' | 'topics'> | null = null;
  // The next frame starts a later connection: every topic reads again.
  private resync = false;
  // The window couldn't sign in: what its screens read meanwhile was lost.
  private unread = false;
  private receiving = false;
  private run: AbortController | null = null;
  private failures = 0;
  private streamFailures = 0;
  /**
   * Told when this window's own stream fails (R12): with no conversation's
   * stream open, as on Home, it is the only sign Row-Bot stopped answering.
   */
  onDrop: ((error: unknown) => void) | null = null;

  constructor(
    private readonly transport: LiveTransport,
    private readonly wait: (
      ms: number,
      signal: AbortSignal,
    ) => Promise<void> = (ms, signal) =>
      new Promise((resolve) => {
        const timer = setTimeout(resolve, ms);
        signal.addEventListener(
          'abort',
          () => {
            clearTimeout(timer);
            resolve();
          },
          { once: true },
        );
      }),
    private readonly random: () => number = Math.random,
  ) {}

  /** Call `onChange` whenever `topic` changes; returns the unsubscribe. */
  subscribe(topic: LiveTopic, onChange: () => void): () => void {
    let listeners = this.listeners.get(topic);
    if (!listeners) {
      listeners = new Set();
      this.listeners.set(topic, listeners);
    }
    listeners.add(onChange);
    return () => {
      listeners.delete(onChange);
    };
  }

  /** Where `topic` stands: the same words while nothing changed it. */
  at(topic: LiveTopic): string {
    return this.seen
      ? `${this.seen.epoch}:${this.seen.topics[topic] ?? 0}`
      : '';
  }

  /** Where `topic` stood when the window last signed in, in the words of `at`; '' when the stream didn't say. */
  signedInAt(topic: LiveTopic): string {
    return this.baseline
      ? `${this.baseline.epoch}:${this.baseline.topics[topic] ?? 0}`
      : '';
  }

  /** Whether frames are arriving now. */
  get connected(): boolean {
    return this.receiving;
  }

  /**
   * Open a stream of its own (once), `after` a moment when the conversation's
   * is expected to carry the updates instead.
   */
  start(after = 0): void {
    if (this.run || (!this.transport.observeLive && !this.transport.pollLive))
      return;
    const run = new AbortController();
    this.run = run;
    this.receiving = false;
    void this.loop(run.signal, after);
  }

  /** The open conversation's stream brought this: no stream of its own beside it. */
  carry(frame: LiveFrame): void {
    this.run?.abort();
    this.run = null;
    this.receive(frame);
  }

  /** The conversation's stream dropped: the next frame reads every topic again. */
  lost(): void {
    if (this.run) return;
    this.receiving = false;
    this.resync = true;
  }

  /** The window couldn't sign in: the next frame, even its first, reads every topic again. */
  away(): void {
    this.unread = true;
  }

  /** Stop listening; the next frame reads every topic again. */
  stop(): void {
    this.run?.abort();
    this.run = null;
    this.resync = true;
    this.receiving = false;
  }

  private async loop(signal: AbortSignal, after: number): Promise<void> {
    this.failures = 0;
    if (after) await this.wait(after, signal);
    while (!signal.aborted) {
      const streaming = Boolean(
        this.transport.observeLive && this.streamFailures < 2,
      );
      let framed = false;
      try {
        if (streaming) {
          for await (const frame of this.transport.observeLive!(signal)) {
            if (signal.aborted) return;
            framed = true;
            this.streamFailures = 0;
            this.receive(frame);
          }
          if (signal.aborted) return;
          throw new Error('stream ended');
        }
        if (!this.transport.pollLive) throw new Error('unavailable');
        const position = this.seen
          ? { after: this.seen.revision, epoch: this.seen.epoch }
          : undefined;
        this.receive(await this.transport.pollLive(position, signal));
      } catch (error) {
        if (signal.aborted || aborted(error)) return;
        // A stream that never delivers twice (a proxy holding it back, say):
        // long-poll instead.
        if (streaming && !framed) this.streamFailures += 1;
        this.failures += 1;
        this.receiving = false;
        // The next frame is a reconnect: read everything again.
        this.resync = true;
        this.onDrop?.(error);
        const delay = RETRY_MS[Math.min(this.failures, RETRY_MS.length) - 1];
        await this.wait(delay * (0.8 + this.random() * 0.4), signal);
      }
    }
  }

  private receive(frame: LiveFrame): void {
    const previous = this.seen;
    this.seen = frame;
    if (frame.baseline)
      this.baseline = { epoch: frame.epoch, topics: frame.baseline.topics };
    this.failures = 0;
    this.receiving = true;
    // The window's first frame is where things stand: its screens read as
    // they open. Only what moved on since the window signed in (its
    // baseline, before any screen read) is read again. A window that first
    // tried in vain has screens whose reads were lost: they all read again.
    const since = previous ?? frame.baseline;
    const everything =
      this.unread ||
      (Boolean(previous) && (this.resync || previous?.epoch !== frame.epoch));
    this.resync = false;
    this.unread = false;
    if (!since && !everything) return;
    for (const [topic, listeners] of this.listeners) {
      if (
        !everything &&
        (frame.topics[topic] ?? 0) === (since?.topics[topic] ?? 0)
      )
        continue;
      for (const listener of [...listeners]) {
        try {
          listener();
        } catch {
          // One screen's failure never stops the others hearing it.
        }
      }
    }
  }
}
