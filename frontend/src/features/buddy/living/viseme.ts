/**
 * Mouth shapes from speech (WP8), for every voice: what share of an open
 * mouth is rounded ("oo", "oh") or wide ("ee"), read from the spectrum the
 * playback analyser already measures each frame. Rounded vowels keep their
 * energy low (a low second formant); "ee" puts much of it high (a high second
 * formant); "ah" sits between. Approximate by design: packs with painted
 * mouths blend between them, packs without keep the one open mouth.
 */
export type MouthShape = { round: number; wide: number };
export const NEUTRAL_MOUTH: MouthShape = { round: 0, wide: 0 };

const clamp = (value: number) => Math.min(1, Math.max(0, value));

/** Power in [low, high) Hz from a dB spectrum (AnalyserNode.getFloatFrequencyData). */
function band(
  spectrum: Float32Array,
  hzPerBin: number,
  low: number,
  high: number,
) {
  let sum = 0;
  const end = Math.min(spectrum.length, Math.ceil(high / hzPerBin));
  for (let bin = Math.floor(low / hzPerBin); bin < end; bin++) {
    const db = spectrum[bin];
    if (Number.isFinite(db)) sum += 10 ** (db / 10);
  }
  return sum;
}

/**
 * The mouth's shape for one frame of speech. `spectrum` is in dB per bin,
 * `sampleRate` the context's; silence (no energy) is neutral.
 */
export function mouthShape(
  spectrum: Float32Array,
  sampleRate: number,
): MouthShape {
  const hzPerBin = sampleRate / 2 / Math.max(1, spectrum.length);
  const low = band(spectrum, hzPerBin, 150, 550);
  const middle = band(spectrum, hzPerBin, 550, 1300);
  const high = band(spectrum, hzPerBin, 1700, 3400);
  const total = low + middle + high;
  if (!(total > 1e-9)) return NEUTRAL_MOUTH;
  const wide = clamp((high / total - 0.18) / 0.32);
  const round = clamp((low / total - 0.55) / 0.3) * (1 - wide);
  return { round, wide };
}

/** Read the mouth's shape from an analyser each frame (its own buffer, kept). */
export function shapeReader(analyser: AnalyserNode): () => MouthShape {
  const spectrum = new Float32Array(analyser.frequencyBinCount);
  return () => {
    analyser.getFloatFrequencyData(spectrum);
    return mouthShape(spectrum, analyser.context.sampleRate);
  };
}
