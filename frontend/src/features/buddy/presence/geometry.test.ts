import { expect, it } from 'vitest';
import { pillFrame, pillMost, pillSide } from './geometry';
import type { Box } from './scene';

const display: Box = [0, 0, 1440, 900];

it('a grown pill keeps clear of what it asks about, wherever that is', () => {
  const tall = pillMost(display, 1);
  expect(tall).toBe(300);
  for (let y = 0; y <= 900; y += 10) {
    const at = { x: 720, y };
    const side = pillSide(display, 1, tall, { points: [at], box: null });
    const [, top, , height] = pillFrame(display, 1, side, tall);
    expect(y < top - 20 || y > top + height + 20, `${side} at ${y}`).toBe(true);
  }
});

it('it leaves the whole control free when the other edge has room, and stays at the top otherwise', () => {
  const side = (box: Box) =>
    pillSide(display, 1, 200, {
      points: [{ x: box[0] + box[2] / 2, y: box[1] + box[3] / 2 }],
      box,
    });
  // Its middle is clear of the top, its upper lines are not.
  expect(side([400, 150, 600, 300])).toBe('bottom');
  expect(side([400, 400, 600, 80])).toBe('top');
  // Under both edges: the point it is about decides.
  expect(side([400, 100, 600, 780])).toBe('top');
});
