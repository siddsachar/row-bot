import { useCallback, useEffect, useReducer, useState } from 'react';
import type { ClientController } from '../../../api/controller';
import type { PresenceEvent } from '../../../api/types';
import type { Beat } from './fake-driver';
import {
  dismiss,
  EMPTY_SCENE,
  nextExpiry,
  prune,
  reduce,
  replay,
  type Scene,
} from './scene';

type Action =
  | { event: PresenceEvent; now: number }
  | { prune: number }
  | { dismiss: number }
  | { replay: number };

function step(scene: Scene, action: Action): Scene {
  if ('event' in action) return reduce(scene, action.event, action.now);
  if ('dismiss' in action) return dismiss(scene, action.dismiss);
  if ('replay' in action) return replay(scene, action.replay);
  return prune(scene, action.prune);
}

/**
 * How the pill hands its events to the stage windows (same origin, same
 * WebView2 profile): the pill posts each event (`event`), and a stage window
 * that opens asks (`hello`) until the pill sends the ones so far (`scene`).
 */
export type RelayMessage =
  | { kind: 'hello' }
  | { kind: 'scene'; events: PresenceEvent[] }
  | { kind: 'event'; event: PresenceEvent };
export type PresenceRelay = {
  post: (message: RelayMessage) => void;
  listen: (on: (message: RelayMessage) => void) => void;
  close: () => void;
};

/** The relay between one app's pill and stage windows. */
export function broadcastRelay(): PresenceRelay {
  const channel = new BroadcastChannel('row-bot-presence');
  return {
    post: (message) => channel.postMessage(message),
    listen: (on) => {
      channel.onmessage = (event: MessageEvent<RelayMessage>) => on(event.data);
    },
    close: () => channel.close(),
  };
}

/** Events the pill keeps for a stage window that opens after them. */
const KEPT_EVENTS = 200;
/** How often a stage window asks again until the pill answers. */
const HELLO_EVERY_MS = 300;

/**
 * Where the stage's events come from: the server's stream, or a storyboard.
 * Only the pill reads the stream; the stage windows read it through the pill
 * (`relay`). The app's windows share six connections to the server, and a
 * stream per stage window left none for the pill's Stop, Deny and Approve.
 */
export type SceneSource =
  | {
      kind: 'live';
      controller: ClientController;
      surface: 'stage' | 'pill';
      relay?: () => PresenceRelay;
    }
  | { kind: 'storyboard'; beats: Beat[]; upTo?: number };

/**
 * The stage's scene from its events, with each thing taken away when its
 * time is up. A live stream reconnects (backing off) when it ends; `connected`
 * says whether it is reading now (the stage reports ready only then).
 */
export function useScene(source: SceneSource): {
  scene: Scene;
  connected: boolean;
  /** The person's own: dismiss a card, see teach mode's steps again. */
  dismiss: (id: number) => void;
  replay: () => void;
} {
  const [scene, dispatch] = useReducer(step, EMPTY_SCENE);
  const [connected, setConnected] = useState(source.kind === 'storyboard');

  useEffect(() => {
    if (source.kind !== 'storyboard') return;
    // `upTo`: the first beats at once, as a still for review that never fades; otherwise in time.
    const timers: number[] = [];
    source.beats.forEach((beat, index) => {
      if (source.upTo !== undefined) {
        if (index < source.upTo) dispatch({ event: beat.event, now: Infinity });
        return;
      }
      timers.push(
        window.setTimeout(
          () => dispatch({ event: beat.event, now: performance.now() }),
          beat.at,
        ),
      );
    });
    return () => timers.forEach((timer) => window.clearTimeout(timer));
  }, [source]);

  // A stage window: the pill's events, through the relay.
  useEffect(() => {
    if (source.kind !== 'live' || source.surface !== 'stage') return;
    const relay = (source.relay ?? broadcastRelay)();
    let answered = false;
    relay.listen((message) => {
      const now = performance.now();
      // Events before the scene would hide its older ones (seq): the scene has them all.
      if (message.kind === 'event' && answered)
        dispatch({ event: message.event, now });
      if (message.kind !== 'scene') return;
      answered = true;
      setConnected(true);
      // Already seen (by seq) is passed over: a later scene overlaps the events.
      for (const event of message.events) dispatch({ event, now });
    });
    relay.post({ kind: 'hello' });
    const asking = window.setInterval(() => {
      if (answered) window.clearInterval(asking);
      else relay.post({ kind: 'hello' });
    }, HELLO_EVERY_MS);
    return () => {
      window.clearInterval(asking);
      relay.close();
    };
  }, [source]);

  // The pill: the server's stream, handed on to the stage windows.
  useEffect(() => {
    if (source.kind !== 'live' || source.surface !== 'pill') return;
    const { controller, surface } = source;
    const abort = new AbortController();
    const relay = (source.relay ?? broadcastRelay)();
    const kept: PresenceEvent[] = [];
    let reading = false;
    relay.listen((message) => {
      if (message.kind === 'hello' && reading)
        relay.post({ kind: 'scene', events: [...kept] });
    });
    abort.signal.addEventListener('abort', () => relay.close());
    void (async () => {
      let attempt = 0;
      while (!abort.signal.aborted) {
        try {
          for await (const event of controller.presenceLive(
            surface,
            abort.signal,
          )) {
            attempt = 0;
            reading = true;
            setConnected(true);
            dispatch({ event, now: performance.now() });
            kept.push(event);
            if (kept.length > KEPT_EVENTS) kept.shift();
            relay.post({ kind: 'event', event });
          }
        } catch {
          if (abort.signal.aborted) return;
        }
        setConnected(false);
        await new Promise((resolve) => {
          const timer = window.setTimeout(
            resolve,
            Math.min(5000, 250 * 2 ** attempt),
          );
          abort.signal.addEventListener('abort', () => {
            window.clearTimeout(timer);
            resolve(undefined);
          });
        });
        attempt += 1;
      }
    })();
    return () => abort.abort();
  }, [source]);

  // One timer for whatever expires next.
  useEffect(() => {
    const when = nextExpiry(scene);
    if (when === null) return;
    const timer = window.setTimeout(
      () => dispatch({ prune: performance.now() }),
      Math.max(0, when - performance.now()) + 16,
    );
    return () => window.clearTimeout(timer);
  }, [scene]);

  const dismissMark = useCallback(
    (id: number) => dispatch({ dismiss: id }),
    [],
  );
  const replaySteps = useCallback(
    () => dispatch({ replay: performance.now() }),
    [],
  );
  return { scene, connected, dismiss: dismissMark, replay: replaySteps };
}
