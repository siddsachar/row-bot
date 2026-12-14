import { describe, expect, it } from 'vitest';
import type { PresenceEvent } from '../../../api/types';
import { storyboard } from './fake-driver';
import { arc, beside, glideMs, pillFrame, toLocal } from './geometry';
import {
  EMPTY_SCENE,
  LIFETIMES,
  MOST_CARDS,
  finished,
  nextExpiry,
  prune,
  reduce,
  type Scene,
} from './scene';

const display: [number, number, number, number] = [0, 0, 2560, 1440];

function play(events: PresenceEvent[], now = 0): Scene {
  return events.reduce(
    (scene, event) => reduce(scene, event, now),
    EMPTY_SCENE,
  );
}

const event = (seq: number, draft: Partial<PresenceEvent>): PresenceEvent =>
  ({ schema_version: 1, seq, kind: 'clear', ...draft }) as PresenceEvent;

describe("Buddy's stage scene", () => {
  it('points, then shows the words about to be typed, which fade on their own', () => {
    const beats = storyboard('sheet', display).map((beat) => beat.event);
    const scene = play(beats.slice(0, 3), 1000);
    expect(scene.state).toBe('acting');
    expect(scene.spark?.at).toEqual({ x: 1178, y: 744 });
    expect(scene.ghost?.text).toBe('=SUM(D2:D13)');
    expect(prune(scene, 1000 + LIFETIMES.ghost - 1).ghost).not.toBeNull();
    expect(prune(scene, 1000 + LIFETIMES.ghost).ghost).toBeNull();
  });

  it('replays nothing twice after a reconnect', () => {
    const beats = storyboard('cards', display).map((beat) => beat.event);
    const once = play(beats);
    expect(play([...beats, ...beats])).toEqual(once);
  });

  it('keeps the newest cards, and keeps them readable after done', () => {
    const window = [0, 0, 800, 600];
    const cards = Array.from({ length: MOST_CARDS + 1 }, (_, index) =>
      event(index + 2, { kind: 'card', title: `Card ${index}`, rect: window }),
    );
    const scene = play([
      event(1, { kind: 'state', state: 'acting', rect: window }),
      ...cards,
      event(9, { kind: 'state', state: 'done' }),
    ]);
    expect(scene.marks.map((mark) => mark.event.title)).toEqual([
      'Card 1',
      'Card 2',
      'Card 3',
    ]);
    // Done waits for the cards: the stage closes only when they have gone.
    expect(finished(scene)).toBe(false);
    expect(nextExpiry(scene)).toBe(LIFETIMES.card);
    expect(finished(prune(scene, LIFETIMES.card))).toBe(true);
  });

  it('rings the approval point while waiting, and done clears the spark', () => {
    const beats = storyboard('approval', display).map((beat) => beat.event);
    const waiting = play(beats);
    expect(waiting.state).toBe('waiting');
    expect(waiting.ring).toEqual({ x: 1536, y: 1152 });
    const done = reduce(waiting, event(9, { kind: 'state', state: 'done' }), 0);
    expect(done.ring).toBeNull();
    expect(done.spark).toBeNull();
    expect(finished(done)).toBe(true);
  });

  it('keeps teach marks until cleared or a while after the run, and a done stage closes only after a run', () => {
    const beats = storyboard('teach', display).map((beat) => beat.event);
    const scene = play(beats);
    expect(scene.marks.map((mark) => mark.event.shape)).toEqual([
      'circle',
      'arrow',
      'box',
    ]);
    expect(nextExpiry(scene)).toBeNull();
    expect(reduce(scene, event(9, { kind: 'clear' }), 0).marks).toEqual([]);
    // After the run they stay long enough to follow, and a new run starts without them.
    const done = reduce(
      scene,
      event(9, { kind: 'state', state: 'done' }),
      1000,
    );
    expect(done.marks).toHaveLength(3);
    expect(nextExpiry(done)).toBe(1000 + LIFETIMES.taught);
    expect(finished(done)).toBe(false);
    const again = reduce(
      done,
      event(10, { kind: 'state', state: 'acting' }),
      2000,
    );
    expect(again.marks).toEqual([]);
    // A stream that opens on an old done never closes a stage it didn't run.
    expect(finished(play([event(1, { kind: 'state', state: 'done' })]))).toBe(
      false,
    );
  });
});

describe("Buddy's stage geometry", () => {
  it('maps screen units to CSS pixels on a scaled display', () => {
    expect(toLocal({ x: 2660, y: 300 }, [100, 0, 2560, 1440], 2)).toEqual({
      x: 1280,
      y: 150,
    });
  });

  it('glides inside the lead, faster when Lively, and not at all under reduced motion', () => {
    expect(glideMs(2000, 'quiet', false)).toBeLessThan(320);
    expect(glideMs(2000, 'expressive', false)).toBeLessThan(
      glideMs(2000, 'quiet', false),
    );
    expect(glideMs(2000, 'normal', true)).toBe(0);
    const start = { x: 0, y: 0 };
    const end = { x: 400, y: 0 };
    expect(arc(start, end, 0)).toEqual(start);
    expect(arc(start, end, 1)).toEqual(end);
    expect(arc(start, end, 0.5).y).toBeLessThan(0);
  });

  it('puts a card beside its window, never over it while there is room', () => {
    const area: [number, number, number, number] = [0, 0, 1280, 720];
    expect(
      beside([100, 100, 600, 400], { width: 300, height: 100 }, area),
    ).toEqual({
      x: 712,
      y: 100,
    });
    // No room on the right: the left.
    expect(
      beside([900, 100, 360, 400], { width: 300, height: 100 }, area),
    ).toEqual({
      x: 588,
      y: 100,
    });
  });

  it('places the pill at the top or bottom centre of a display', () => {
    expect(pillFrame([0, 0, 2560, 1440], 2, 'top')).toEqual([
      800, 24, 960, 128,
    ]);
    expect(pillFrame([0, 0, 2560, 1440], 2, 'bottom')).toEqual([
      800, 1288, 960, 128,
    ]);
  });
});
