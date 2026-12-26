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

/** How tall the pill may grow on a display to show a whole request (CSS pixels): a third of it, as the host allows. */
export const pillMost = (display: Box, ppu: number) =>
  Math.floor(display[3] / ppu / 3);

export function pillFrame(
  display: Box,
  ppu: number,
  side: 'top' | 'bottom',
  tall: number = PILL.height,
): Box {
  const width = PILL.width * ppu;
  const height = tall * ppu;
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

const overlap = (a: Box, b: Box) =>
  Math.max(0, Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0])) *
  Math.max(0, Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1]));

/** Something to place beside what it is about (CSS pixels). */
export type Want = {
  size: { width: number; height: number };
  near: Box;
  gap?: number;
  /** Try the corners first (Buddy): clear of a row or column of controls. */
  corner?: boolean;
  /** Drawn only in empty space: none (null) when every place covers something. */
  optional?: boolean;
};

/** How far out each try goes, past the gap: the nearest empty space wins. */
const REACH = [0, 28, 64, 112, 176];

/**
 * Where each `want` sits (CSS pixels), in order: beside what it is about,
 * inside `area`, never over anything `blocked` nor anything placed before it,
 * and over nothing `busy` (where the app shows something) while there is
 * empty space near. Sides are tried right, below, left, above, then the
 * corners, a step further out each round; when nothing is free, the place
 * that covers least.
 */
export function layout(
  wants: Want[],
  area: Box,
  blocked: Box[],
  busy: Box[] = [],
): Array<Box | null> {
  const taken = [...blocked];
  return wants.map(
    ({ size, near, gap = 12, corner = false, optional = false }) => {
      const [x, y, width, height] = near;
      const { width: w, height: h } = size;
      const middle = y + height / 2 - h / 2;
      // A note that may be left out stays near what it is about, or is not drawn.
      const reaches = optional ? REACH.slice(0, 3) : REACH;
      const options = reaches.flatMap((reach): Point[] => {
        const g = gap + reach;
        const sides: Point[] = [
          { x: x + width + g, y: middle },
          { x: x + width + g, y },
          { x, y: y + height + g },
          { x: x - g - w, y: middle },
          { x, y: y - g - h },
        ];
        const corners: Point[] = [
          { x: x + width + g, y: y + height + g },
          { x: x - g - w, y: y + height + g },
          { x: x + width + g, y: y - g - h },
          { x: x - g - w, y: y - g - h },
        ];
        return [
          ...(corner ? [...corners, ...sides] : [...sides, ...corners]),
          { x: x + width - w, y: y + height + g },
          { x: x + width - w, y: y - g - h },
        ];
      });
      const boxes = options.map((at): Box => {
        const left = Math.min(Math.max(at.x, area[0]), area[0] + area[2] - w);
        const top = Math.min(Math.max(at.y, area[1]), area[1] + area[3] - h);
        return [left, top, w, h];
      });
      const cost = (candidate: Box, against: Box[]) =>
        against.reduce((sum, other) => sum + overlap(candidate, other), 0);
      const clear = boxes.filter((candidate) => cost(candidate, taken) === 0);
      const empty = clear.find((candidate) => cost(candidate, busy) === 0);
      if (!empty && optional) return null;
      const chosen =
        empty ??
        (clear.length
          ? clear.reduce((best, candidate) =>
              cost(candidate, busy) < cost(best, busy) ? candidate : best,
            )
          : boxes.reduce((best, candidate) =>
              cost(candidate, taken) < cost(best, taken) ? candidate : best,
            ));
      taken.push(chosen);
      return chosen;
    },
  );
}

/**
 * The edge the pill sits at: the top, or the bottom when it would cover where
 * Row-Bot acts or the control an approval asks about. A grown pill is at most
 * a third of the display, so one of the two is always clear of a point.
 */
export function pillSide(
  display: Box,
  ppu: number,
  tall: number,
  { points, box }: { points: Point[]; box: Box | null },
): 'top' | 'bottom' {
  const frames = {
    top: pillFrame(display, ppu, 'top', tall),
    bottom: pillFrame(display, ppu, 'bottom', tall),
  };
  const near = (frame: Box) =>
    points.some((at) => contains(frame, at, 24 * ppu));
  if (near(frames.top)) return near(frames.bottom) ? 'top' : 'bottom';
  return box &&
    overlap(frames.top, box) > 0 &&
    overlap(frames.bottom, box) === 0 &&
    !near(frames.bottom)
    ? 'bottom'
    : 'top';
}
