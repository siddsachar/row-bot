import { describe, expect, it } from 'vitest';
import type { PresenceEvent } from '../../../api/types';
import { storyboard } from './fake-driver';
import { arc, beside, glideMs, layout, pillFrame, toLocal } from './geometry';
import {
  EMPTY_SCENE,
  LIFETIMES,
  MOST_CARDS,
  dismiss,
  finished,
  nextExpiry,
  prune,
  reduce,
  replay,
  steps,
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
    // Before the click the words say what comes next; once it lands, what was done, on the same spark.
    const aiming = play(beats.slice(0, 2), 500);
    expect(aiming.spark).toMatchObject({
      why: 'Clicking "D14"',
      done: false,
      since: 500,
    });
    const landed = reduce(aiming, beats[2], 900);
    expect(landed.spark).toMatchObject({
      why: 'Clicked "D14"',
      done: true,
      since: 500,
      at: aiming.spark!.at,
    });
    const scene = play(beats.slice(0, 4), 1000);
    expect(scene.state).toBe('acting');
    expect(scene.spark?.at).toEqual({ x: 967, y: 838 });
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
    expect(waiting.ring).toEqual({ x: 1154, y: 333 });
    const done = reduce(waiting, event(9, { kind: 'state', state: 'done' }), 0);
    expect(done.ring).toBeNull();
    expect(done.spark).toBeNull();
    expect(finished(done)).toBe(true);
  });

  it('keeps teach marks until cleared or a while after the run, and a done stage closes only after a run', () => {
    const beats = storyboard('teach', display).map((beat) => beat.event);
    const scene = play(beats.slice(0, 4));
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

describe("Buddy's teach steps and the person's own buttons", () => {
  it('numbers steps by their words, an outline joining the step before it', () => {
    const beats = storyboard('teach', display).map((beat) => beat.event);
    const scene = play(beats.slice(0, 4));
    expect([...steps(scene.marks).values()]).toEqual([
      { step: 1, first: true },
      { step: 2, first: true },
      { step: 2, first: false },
    ]);
  });

  it('shows the steps again on request and keeps them a while longer, then they go', () => {
    const beats = storyboard('teach', display).map((beat) => beat.event);
    const done = play(beats, 1000);
    expect(done.state).toBe('done');
    expect(nextExpiry(done)).toBe(1000 + LIFETIMES.taught);
    const again = replay(done, 20000);
    expect(again.replayAt).toBe(20000);
    expect(nextExpiry(again)).toBe(20000 + LIFETIMES.taught);
    expect(finished(prune(again, 20000 + LIFETIMES.taught))).toBe(true);
    // A new run forgets it.
    expect(
      reduce(again, event(99, { kind: 'state', state: 'acting' }), 21000)
        .replayAt,
    ).toBeNull();
    // Nothing to show again: nothing changes.
    expect(replay(EMPTY_SCENE, 5)).toBe(EMPTY_SCENE);
  });

  it('takes the marks away when their window changed, and draws new ones in their place', () => {
    const circle = { kind: 'annotate', shape: 'circle' } as const;
    const marked = [
      event(1, { kind: 'state', state: 'acting' }),
      event(2, { ...circle, rect: [10, 10, 40, 40], text: 'Here' }),
      event(3, { kind: 'state', state: 'done' }),
      event(4, { kind: 'lapse' }),
    ];
    const gone = play(marked, 1000);
    expect(gone.lapsed).toBe('');
    // Kept for "Show again", and the stage stays as long as it would have.
    expect(gone.marks).toHaveLength(1);
    expect(finished(gone)).toBe(false);
    expect(
      reduce(gone, event(5, { kind: 'lapse', text: 'Notepad is closed.' }), 2)
        .lapsed,
    ).toBe('Notepad is closed.');

    const again = [
      event(5, { kind: 'clear' }),
      event(6, { ...circle, rect: [90, 10, 40, 40], text: 'Here' }),
      event(7, { kind: 'replay' }),
    ].reduce((scene, next) => reduce(scene, next, 5000), gone);
    expect(again.lapsed).toBeNull();
    expect(again.marks.map((item) => item.event.rect)).toEqual([
      [90, 10, 40, 40],
    ]);
    expect(again.replayAt).toBe(5000);
    // A mark of the same run replaces the ones that went.
    const next = reduce(
      gone,
      event(5, { ...circle, rect: [0, 0, 9, 9] }),
      5000,
    );
    expect([next.marks.length, next.lapsed]).toEqual([1, null]);
  });

  it('dismisses one card and leaves the others', () => {
    const beats = storyboard('cards', display).map((beat) => beat.event);
    const scene = play(beats);
    const [first, ...rest] = scene.marks;
    expect(dismiss(scene, first.id).marks).toEqual(rest);
  });
});

describe("Buddy's stage geometry", () => {
  it('lays notes out clear of the target, the marks and each other', () => {
    const area: [number, number, number, number] = [0, 0, 1440, 900];
    const target: [number, number, number, number] = [489, 512, 110, 24];
    const placed = layout(
      [
        { size: { width: 300, height: 52 }, near: target },
        { size: { width: 256, height: 160 }, near: target },
        { size: { width: 240, height: 32 }, near: [159, 488, 440, 24] },
      ],
      area,
      [target],
    ) as number[][];
    const meets = (a: number[], b: number[]) =>
      a[0] < b[0] + b[2] &&
      b[0] < a[0] + a[2] &&
      a[1] < b[1] + b[3] &&
      b[1] < a[1] + a[3];
    for (const [index, box] of placed.entries()) {
      expect(meets(box, target)).toBe(false);
      for (const other of placed.slice(index + 1))
        expect(meets(box, other)).toBe(false);
      expect(box[0] >= 0 && box[1] >= 0).toBe(true);
      expect(box[0] + box[2] <= 1440 && box[1] + box[3] <= 900).toBe(true);
    }
    // The first want sits right beside its target, centred on it.
    expect(placed[0]).toEqual([611, 498, 300, 52]);
  });

  it('puts a note in the nearest empty space before it covers what the app shows', () => {
    const area: [number, number, number, number] = [0, 0, 1440, 900];
    const row: [number, number, number, number] = [159, 488, 440, 24];
    // A sheet: rows 1-14 hold words in columns A-D, and a note sits right of row 13.
    const busy: Array<[number, number, number, number]> = [
      ...Array.from({ length: 14 }, (_, index) =>
        [0, 1, 2, 3].map((col): [number, number, number, number] => [
          159 + col * 110,
          200 + index * 24,
          110,
          24,
        ]),
      ).flat(),
      [599, 488, 110, 24],
    ];
    const [note] = layout(
      [{ size: { width: 240, height: 32 }, near: row }],
      area,
      [row],
      busy,
    );
    const meets = (a: number[], b: number[]) =>
      a[0] < b[0] + b[2] &&
      b[0] < a[0] + a[2] &&
      a[1] < b[1] + b[3] &&
      b[1] < a[1] + a[3];
    expect(busy.some((box) => meets(note!, box))).toBe(false);
    // Near the row it is about: right beside it, past what the app shows.
    expect(note![0]).toBeGreaterThanOrEqual(599);
    expect(note![1]).toBeGreaterThanOrEqual(512);
    expect(note![1]).toBeLessThan(560);

    // With nothing empty near, an optional note is left out, and a needed one covers least.
    const full: Array<[number, number, number, number]> = [[0, 0, 1440, 900]];
    expect(
      layout(
        [{ size: { width: 240, height: 32 }, near: row, optional: true }],
        area,
        [row],
        full,
      ),
    ).toEqual([null]);
    expect(
      layout(
        [{ size: { width: 240, height: 32 }, near: row }],
        area,
        [row],
        full,
      )[0],
    ).not.toBeNull();
  });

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
