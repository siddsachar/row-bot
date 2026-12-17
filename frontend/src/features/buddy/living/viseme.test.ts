import { describe, expect, it } from 'vitest';
import { mouthWeights } from './renderer';
import { mouthShape, NEUTRAL_MOUTH } from './viseme';

const RATE = 48000;
const BINS = 1024;

/** A dB spectrum: a quiet floor with formant peaks at the given frequencies (Hz → dB). */
function vowel(peaks: Record<number, number>): Float32Array {
  const spectrum = new Float32Array(BINS).fill(-100);
  const hzPerBin = RATE / 2 / BINS;
  for (const [hz, db] of Object.entries(peaks)) {
    const centre = Math.round(Number(hz) / hzPerBin);
    for (let offset = -3; offset <= 3; offset++)
      spectrum[centre + offset] = db - Math.abs(offset) * 3;
  }
  return spectrum;
}

describe("Buddy's mouth shapes from speech", () => {
  it('reads "oo" as rounded, "ee" as wide and "ah" as neither', () => {
    // Typical first and second formants of each vowel.
    const oo = mouthShape(vowel({ 300: -20, 870: -38 }), RATE);
    const ee = mouthShape(vowel({ 270: -24, 2300: -22, 3000: -30 }), RATE);
    const ah = mouthShape(vowel({ 730: -20, 1090: -24, 2440: -42 }), RATE);
    expect(oo.round).toBeGreaterThan(0.6);
    expect(oo.wide).toBeLessThan(0.1);
    expect(ee.wide).toBeGreaterThan(0.6);
    expect(ee.round).toBeLessThan(0.1);
    expect(ah.round).toBeLessThan(0.2);
    expect(ah.wide).toBeLessThan(0.2);
  });

  it('is neutral in silence', () => {
    expect(mouthShape(new Float32Array(BINS).fill(-Infinity), RATE)).toEqual(
      NEUTRAL_MOUTH,
    );
  });

  it('shares the open mouth among painted mouths, and keeps the one mouth for older packs', () => {
    const pose = { mouth: 0.8, mouthRound: 0.75, mouthWide: 0.1 };
    const painted = mouthWeights(pose, true, true);
    expect(painted.round).toBeCloseTo(0.6);
    expect(painted.wide).toBeCloseTo(0.08);
    expect(painted.talk + painted.round + painted.wide).toBeCloseTo(0.8);
    expect(mouthWeights(pose, false, false)).toEqual({
      talk: 0.8,
      round: 0,
      wide: 0,
    });
  });
});
