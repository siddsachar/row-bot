import { describe, expect, it } from 'vitest';
import { accentFrom } from './accent';

/** RGBA pixels: `count` of each colour. */
const picture = (...parts: Array<[number[], number]>) =>
  parts.flatMap(([colour, count]) =>
    Array.from({ length: count }, () => colour).flat(),
  );

describe("the look's accent", () => {
  it('takes the strongest hue, not the most pixels of grey or ink', () => {
    const teal = accentFrom(
      picture(
        [[40, 40, 48, 255], 900], // dark ink body
        [[230, 230, 230, 255], 400], // white
        [[20, 170, 160, 255], 120], // teal glow
        [[200, 150, 60, 255], 30], // a little gold
      ),
    );
    expect(teal).toMatch(/^#[0-9a-f]{6}$/);
    const [r, g, b] = [1, 3, 5].map((i) => parseInt(teal!.slice(i, i + 2), 16));
    expect(g).toBeGreaterThan(r);
    expect(b).toBeGreaterThan(r);
  });

  it('ignores see-through pixels, and gives none for a picture without colour', () => {
    expect(
      accentFrom(picture([[255, 0, 0, 20], 500], [[128, 128, 128, 255], 500])),
    ).toBeNull();
  });
});
