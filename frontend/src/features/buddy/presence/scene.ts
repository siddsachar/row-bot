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
  /** Where the window shows something (boxes only): notes find empty space first. */
  busy: Box[];
  /** The point an approval waits on (the ring). */
  ring: Point | null;
  /** Where Row-Bot is about to act, and the control's box there; `done` once it has. */
  spark: {
    at: Point;
    box: Box | null;
    why: string;
    since: number;
    done: boolean;
  } | null;
  ghost: {
    text: string;
    box: Box | null;
    at: Point | null;
    until: number;
  } | null;
  marks: Mark[];
  doneAt: number | null;
  /** When the person asked to see teach mode's steps again. */
  replayAt: number | null;
  /**
   * Teach mode's marks were taken away, because their window moved, closed or
   * was covered: kept only for "Show again". The text says why that didn't work.
   */
  lapsed: string | null;
};

export const EMPTY_SCENE: Scene = {
  seq: 0,
  state: null,
  started: false,
  conversationId: '',
  label: '',
  app: '',
  window: null,
  busy: [],
  ring: null,
  spark: null,
  ghost: null,
  marks: [],
  doneAt: null,
  replayAt: null,
  lapsed: null,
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
        busy: event.busy?.length
          ? event.busy.map(box).filter((item): item is Box => item !== null)
          : done
            ? next.busy
            : [],
        ring: state === 'waiting' ? point(event) : null,
        // Done keeps its cards and teach marks a while; a new run starts without the old marks.
        ...(done
          ? { doneAt: now, spark: null, ghost: null }
          : { doneAt: null }),
        replayAt: done || next.state !== 'done' ? next.replayAt : null,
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
      if (!at) return next;
      const here = next.spark;
      // Landed where it said it would act: the same spark settles, its words in the past tense.
      if (event.done && here && here.at.x === at.x && here.at.y === at.y)
        return {
          ...next,
          spark: { ...here, why: event.why || here.why, done: true },
        };
      return {
        ...next,
        spark: {
          at,
          box: box(event.rect),
          why: event.why ?? '',
          since: now,
          done: Boolean(event.done),
        },
        ghost: null,
      };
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
          ? { at, box: box(event.rect), why: '', since: now, done: false }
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
      // After the run, a mark stays as long as teach marks do then. New marks replace ones taken away.
      return {
        ...next,
        lapsed: null,
        marks: mark(
          next.lapsed === null
            ? next
            : {
                ...next,
                marks: next.marks.filter((item) => item.kind !== 'annotate'),
              },
          event,
          'annotate',
          next.state === 'done' ? now + LIFETIMES.taught : Infinity,
        ),
      };
    case 'lapse':
      return { ...next, lapsed: event.text ?? '', replayAt: null };
    case 'replay':
      return replay(next, now);
    case 'clear':
      return { ...next, marks: [], ghost: null, lapsed: null };
  }
  return next;
}

/** The person dismissed a card (or any mark) on the stage. */
export function dismiss(scene: Scene, id: number): Scene {
  const marks = scene.marks.filter((item) => item.id !== id);
  return marks.length === scene.marks.length ? scene : { ...scene, marks };
}

/** Show teach mode's steps again from the first, and keep them a while longer. */
export function replay(scene: Scene, now: number): Scene {
  if (!scene.marks.some((item) => item.kind === 'annotate')) return scene;
  return {
    ...scene,
    replayAt: now,
    marks: scene.marks.map((item) =>
      item.kind === 'annotate' && Number.isFinite(item.until)
        ? { ...item, until: Math.max(item.until, now + LIFETIMES.taught) }
        : item,
    ),
  };
}

/**
 * Teach mode's steps, numbered in the order they came: a mark with words
 * starts the next step; a mark without (an outline for an arrow's words)
 * belongs to the step before it.
 */
export function steps(
  marks: Mark[],
): Map<number, { step: number; first: boolean }> {
  const numbered = new Map<number, { step: number; first: boolean }>();
  let step = 0;
  for (const item of marks) {
    if (item.kind !== 'annotate') continue;
    const first = Boolean(item.event.text) || step === 0;
    if (first) step += 1;
    numbered.set(item.id, { step, first });
  }
  return numbered;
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
