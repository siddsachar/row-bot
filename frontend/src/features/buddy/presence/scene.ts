import type { PresenceEvent } from '../../../api/types';

/**
 * Buddy's stage, as pure data (WP1–WP4): what to draw from the presence
 * events computer use sends before it acts. A reducer and a pruning step
 * only, so every rule (what replaces what, how long each thing stays) is
 * tested without a screen.
 */
export type Box = [number, number, number, number];
export type Point = { x: number; y: number };
export type PresenceState = NonNullable<PresenceEvent['state']>;

/** How long each kind of thing stays on the stage, in ms. */
export const LIFETIMES = {
  ghost: 2600,
  caption: 4000,
  card: 12000,
  carry: 1600,
  /** Teach marks after the run: long enough to follow them. */
  taught: 30000,
} as const;
/** Cards stack beside a window; the oldest goes when a fourth comes. */
export const MOST_CARDS = 3;

export type Mark = {
  id: number;
  kind: 'caption' | 'card' | 'annotate' | 'carry';
  event: PresenceEvent;
  /** When it goes (ms, the page's clock); annotations stay until cleared. */
  until: number;
};

export type Scene = {
  seq: number;
  state: PresenceState | null;
  /** Seen a state other than done: only then does done close the stage. */
  started: boolean;
  conversationId: string;
  label: string;
  app: string;
  window: Box | null;
  /** The point an approval waits on (the ring). */
  ring: Point | null;
  /** Where Row-Bot is about to act, and the control's box there. */
  spark: { at: Point; box: Box | null; why: string; since: number } | null;
  ghost: {
    text: string;
    box: Box | null;
    at: Point | null;
    until: number;
  } | null;
  marks: Mark[];
  doneAt: number | null;
};

export const EMPTY_SCENE: Scene = {
  seq: 0,
  state: null,
  started: false,
  conversationId: '',
  label: '',
  app: '',
  window: null,
  ring: null,
  spark: null,
  ghost: null,
  marks: [],
  doneAt: null,
};

const box = (value: number[] | null | undefined): Box | null =>
  value && value.length === 4 ? [value[0], value[1], value[2], value[3]] : null;

const point = (event: PresenceEvent): Point | null =>
  typeof event.x === 'number' && typeof event.y === 'number'
    ? { x: event.x, y: event.y }
    : null;

function mark(
  scene: Scene,
  event: PresenceEvent,
  kind: Mark['kind'],
  until: number,
) {
  const marks = [...scene.marks, { id: event.seq, kind, event, until }];
  const cards = marks.filter((item) => item.kind === 'card');
  return cards.length > MOST_CARDS
    ? marks.filter((item) => item !== cards[0])
    : marks;
}

/** One event onto the scene; an event already seen (a reconnect's replay) changes nothing. */
export function reduce(scene: Scene, event: PresenceEvent, now: number): Scene {
  if (event.seq <= scene.seq) return scene;
  const next: Scene = { ...scene, seq: event.seq };
  switch (event.kind) {
    case 'state': {
      const state = event.state ?? 'acting';
      const done = state === 'done';
      return {
        ...next,
        state,
        started: next.started || !done,
        conversationId: event.conversation_id || next.conversationId,
        label: event.label ?? '',
        app: done ? next.app : (event.app ?? ''),
        window: done ? next.window : box(event.rect),
        ring: state === 'waiting' ? point(event) : null,
        // Done keeps its cards and teach marks a while; a new run starts without the old marks.
        ...(done
          ? { doneAt: now, spark: null, ghost: null }
          : { doneAt: null }),
        marks: done
          ? next.marks
              .filter(
                (item) => item.kind === 'card' || item.kind === 'annotate',
              )
              .map((item) =>
                item.kind === 'annotate'
                  ? {
                      ...item,
                      until: Math.min(item.until, now + LIFETIMES.taught),
                    }
                  : item,
              )
          : next.state === 'done'
            ? next.marks.filter((item) => item.kind !== 'annotate')
            : next.marks,
      };
    }
    case 'point': {
      const at = point(event);
      return at
        ? {
            ...next,
            spark: {
              at,
              box: box(event.rect),
              why: event.why ?? '',
              since: now,
            },
            ghost: null,
          }
        : next;
    }
    case 'type': {
      const at = point(event);
      return {
        ...next,
        ghost: {
          text: event.text ?? '',
          box: box(event.rect),
          at,
          until: now + LIFETIMES.ghost,
        },
        spark: at
          ? { at, box: box(event.rect), why: '', since: now }
          : next.spark,
      };
    }
    case 'carry':
      return {
        ...next,
        marks: mark(next, event, 'carry', now + LIFETIMES.carry),
      };
    case 'caption':
      return {
        ...next,
        marks: mark(next, event, 'caption', now + LIFETIMES.caption),
      };
    case 'card':
      return {
        ...next,
        marks: mark(next, event, 'card', now + LIFETIMES.card),
      };
    case 'annotate':
      return { ...next, marks: mark(next, event, 'annotate', Infinity) };
    case 'clear':
      return { ...next, marks: [], ghost: null };
  }
  return next;
}

/** What is still on the stage at `now`. */
export function prune(scene: Scene, now: number): Scene {
  const marks = scene.marks.filter((item) => item.until > now);
  const ghost = scene.ghost && scene.ghost.until > now ? scene.ghost : null;
  return marks.length === scene.marks.length && ghost === scene.ghost
    ? scene
    : { ...scene, marks, ghost };
}

/** When the next thing on the stage expires (for one timer), or null. */
export function nextExpiry(scene: Scene): number | null {
  const times = [
    ...scene.marks.map((item) => item.until),
    scene.ghost?.until ?? Infinity,
  ].filter(Number.isFinite);
  return times.length ? Math.min(...times) : null;
}

/** The stage closes once Row-Bot is done and nothing it showed is left. */
export function finished(scene: Scene): boolean {
  return (
    scene.started &&
    scene.state === 'done' &&
    scene.marks.length === 0 &&
    scene.ghost === null
  );
}
