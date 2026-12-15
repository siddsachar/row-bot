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

/** Where the stage's events come from: the server's stream, or a storyboard. */
export type SceneSource =
  | { kind: 'live'; controller: ClientController; surface: 'stage' | 'pill' }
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

  useEffect(() => {
    if (source.kind !== 'live') return;
    const { controller, surface } = source;
    const abort = new AbortController();
    void (async () => {
      let attempt = 0;
      while (!abort.signal.aborted) {
        try {
          for await (const event of controller.presenceLive(
            surface,
            abort.signal,
          )) {
            attempt = 0;
            setConnected(true);
            dispatch({ event, now: performance.now() });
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
