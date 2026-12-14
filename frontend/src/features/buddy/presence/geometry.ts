import type { Box, Point } from './scene';

/**
 * The stage's geometry (WP2–WP4), pure: screen units to this window's CSS
 * pixels, the spark's glide, and where labels and cards sit beside what
 * they are about without covering it.
 */
export type Motion = 'quiet' | 'normal' | 'expressive';

/** The server's lead per Motion setting (ms); the glide ends inside it. */
export const LEAD_MS: Record<Motion, number> = {
  quiet: 320,
  normal: 220,
  expressive: 150,
};

/** `x,y,w,h` from the stage window's address, or null. */
export function parseBox(value: string | null): Box | null {
  if (!value) return null;
  const parts = value.split(',').map(Number);
  return parts.length === 4 &&
    parts.every(Number.isFinite) &&
    parts[2] > 0 &&
    parts[3] > 0
    ? [parts[0], parts[1], parts[2], parts[3]]
    : null;
}

/** `x,y,w,h;x,y,w,h` (every display), skipping anything malformed. */
export function parseBoxes(value: string | null): Box[] {
  return (value ?? '')
    .split(';')
    .map(parseBox)
    .filter((item): item is Box => item !== null);
}

/** A screen point in this window's CSS pixels (`ppu`: screen units per CSS pixel). */
export function toLocal(at: Point, display: Box, ppu: number): Point {
  return { x: (at.x - display[0]) / ppu, y: (at.y - display[1]) / ppu };
}

export function boxToLocal(value: Box, display: Box, ppu: number): Box {
  const corner = toLocal({ x: value[0], y: value[1] }, display, ppu);
  return [corner.x, corner.y, value[2] / ppu, value[3] / ppu];
}

export const contains = (value: Box, at: Point, margin = 0) =>
  at.x >= value[0] - margin &&
  at.x <= value[0] + value[2] + margin &&
  at.y >= value[1] - margin &&
  at.y <= value[1] + value[3] + margin;

export const centre = (value: Box): Point => ({
  x: value[0] + value[2] / 2,
  y: value[1] + value[3] / 2,
});

/** How long the spark glides (ms): shorter for a short hop, always inside the lead; none under reduced motion. */
export function glideMs(
  distance: number,
  motion: Motion,
  reduced: boolean,
): number {
  if (reduced) return 0;
  return Math.round(Math.min(LEAD_MS[motion] * 0.9, 70 + distance * 0.3));
}

const ease = (t: number) =>
  t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;

/** The spark at `t` (0–1) of its glide: an eased arc that bows upward, like a thrown thing. */
export function arc(from: Point, to: Point, t: number): Point {
  const u = ease(Math.min(1, Math.max(0, t)));
  const bow = Math.min(120, Math.hypot(to.x - from.x, to.y - from.y) * 0.18);
  const control = { x: (from.x + to.x) / 2, y: (from.y + to.y) / 2 - bow };
  const a = (1 - u) * (1 - u);
  const b = 2 * (1 - u) * u;
  const c = u * u;
  return {
    x: a * from.x + b * control.x + c * to.x,
    y: a * from.y + b * control.y + c * to.y,
  };
}

/**
 * Where a `size` box sits beside `target` inside `area` (all CSS pixels):
 * right of it, else left, below, above; never over it while there is room.
 */
export function beside(
  target: Box,
  size: { width: number; height: number },
  area: Box,
  gap = 12,
): Point {
  const [x, y, width, height] = target;
  const options: Point[] = [
    { x: x + width + gap, y },
    { x: x - gap - size.width, y },
    { x, y: y + height + gap },
    { x, y: y - gap - size.height },
  ];
  const fits = (at: Point) =>
    at.x >= area[0] &&
    at.y >= area[1] &&
    at.x + size.width <= area[0] + area[2] &&
    at.y + size.height <= area[1] + area[3];
  const chosen = options.find(fits) ?? options[0];
  return {
    x: Math.min(Math.max(chosen.x, area[0]), area[0] + area[2] - size.width),
    y: Math.min(Math.max(chosen.y, area[1]), area[1] + area[3] - size.height),
  };
}

/** The pill's frame on a display (screen units), as the native host places it. */
export const PILL = { width: 480, height: 64, margin: 12 } as const;

export function pillFrame(
  display: Box,
  ppu: number,
  side: 'top' | 'bottom',
): Box {
  const width = PILL.width * ppu;
  const height = PILL.height * ppu;
  const margin = PILL.margin * ppu;
  const x = Math.round(display[0] + (display[2] - width) / 2);
  const y = Math.round(
    side === 'top'
      ? display[1] + margin
      : display[1] + display[3] - height - margin,
  );
  return [x, y, Math.round(width), Math.round(height)];
}

/** The display a window (or point) is on: the one holding its centre, else the first. */
export function displayOf(displays: Box[], target: Box | Point): Box | null {
  const at = Array.isArray(target) ? centre(target) : target;
  return (
    displays.find((display) => contains(display, at)) ?? displays[0] ?? null
  );
}
