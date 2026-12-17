import { useEffect, useState } from 'react';
import type { BuddyPack } from '../../shell/BuddyControls';
import type { BuddyMediaLoader } from '../media';

/**
 * The look's own colour for Buddy's stage (the spark, rings and marks): the
 * strongest hue in the look's still, made bright enough to read over any app.
 * Read on this device from the pack's own picture; null when there is none
 * (the stage then uses the app's accent).
 */
const BINS = 24;

function hsl(r: number, g: number, b: number): [number, number, number] {
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const l = (max + min) / 2;
  const d = max - min;
  if (d === 0) return [0, 0, l];
  const s = d / (1 - Math.abs(2 * l - 1));
  const h =
    max === r
      ? ((g - b) / d + (g < b ? 6 : 0)) * 60
      : max === g
        ? ((b - r) / d + 2) * 60
        : ((r - g) / d + 4) * 60;
  return [h, s, l];
}

function hex(h: number, s: number, l: number): string {
  const c = (1 - Math.abs(2 * l - 1)) * s;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = l - c / 2;
  const [r, g, b] =
    h < 60
      ? [c, x, 0]
      : h < 120
        ? [x, c, 0]
        : h < 180
          ? [0, c, x]
          : h < 240
            ? [0, x, c]
            : h < 300
              ? [x, 0, c]
              : [c, 0, x];
  return `#${[r, g, b]
    .map((v) =>
      Math.round((v + m) * 255)
        .toString(16)
        .padStart(2, '0'),
    )
    .join('')}`;
}

/** The accent of a picture's RGBA pixels, or null when it has no colour to speak of. */
export function accentFrom(pixels: ArrayLike<number>): string | null {
  const weight = new Array<number>(BINS).fill(0);
  const hues: number[][] = Array.from({ length: BINS }, () => []);
  for (let i = 0; i + 3 < pixels.length; i += 4) {
    if (pixels[i + 3] < 160) continue;
    const [h, s, l] = hsl(
      pixels[i] / 255,
      pixels[i + 1] / 255,
      pixels[i + 2] / 255,
    );
    const chroma = s * (1 - Math.abs(2 * l - 1));
    if (chroma < 0.15) continue;
    const bin = Math.floor(h / (360 / BINS)) % BINS;
    weight[bin] += chroma;
    hues[bin].push(h);
  }
  let best = 0;
  for (let bin = 1; bin < BINS; bin += 1)
    if (weight[bin] > weight[best]) best = bin;
  if (weight[best] < 1) return null;
  const h =
    hues[best].reduce((sum, value) => sum + value, 0) / hues[best].length;
  return hex(h, 0.78, 0.56);
}

const known = new Map<string, string | null>();

async function readAccent(blob: Blob): Promise<string | null> {
  const bitmap = await createImageBitmap(blob, {
    resizeWidth: 48,
    resizeHeight: 48,
  });
  const canvas = new OffscreenCanvas(48, 48);
  const context = canvas.getContext('2d');
  if (!context) return null;
  context.drawImage(bitmap, 0, 0);
  bitmap.close();
  return accentFrom(context.getImageData(0, 0, 48, 48).data);
}

/** The look's accent, read once per look and revision. */
export function useLookAccent(
  pack: BuddyPack | null,
  loadMedia: BuddyMediaLoader | null,
): string | null {
  const asset = !pack?.available
    ? ''
    : pack.assets.some((item) => item.id === 'preview')
      ? 'preview'
      : pack.assets.some((item) => item.id === 'art')
        ? 'art'
        : '';
  const key = pack && asset ? `${pack.id}@${pack.revision}` : '';
  const [accent, setAccent] = useState<string | null>(
    () => known.get(key) ?? null,
  );
  useEffect(() => {
    if (!key || !pack || !loadMedia) {
      setAccent(null);
      return;
    }
    if (known.has(key)) {
      setAccent(known.get(key) ?? null);
      return;
    }
    const abort = new AbortController();
    loadMedia(null, pack.id, asset, pack.revision, abort.signal)
      .then(readAccent)
      .then(
        (value) => {
          known.set(key, value);
          if (!abort.signal.aborted) setAccent(value);
        },
        () => undefined,
      );
    return () => abort.abort();
  }, [key, pack, asset, loadMedia]);
  return accent;
}
