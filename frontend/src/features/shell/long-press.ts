import { useEffect, useRef, type RefObject } from 'react';

/** How long a finger rests before it counts as a long-press, in ms. */
export const LONG_PRESS_MS = 500;
/** A finger that moves this far is scrolling, not pressing. */
const SLOP = 10;

/** After the finger lifts, a browser may still send the click of that lift. */
const LIFT_MS = 400;

/**
 * What opens on a long press opens under the finger, so its lift would choose
 * the entry there. Swallow that one lift: up to the next press, a moment after
 * the finger has gone (`lifted`), or `end`.
 */
function swallowLift() {
  const over = new AbortController();
  const during = { capture: true, signal: over.signal };
  for (const type of ['pointerup', 'mousedown', 'mouseup', 'click'])
    window.addEventListener(
      type,
      (event) => {
        event.preventDefault();
        event.stopImmediatePropagation();
      },
      during,
    );
  window.addEventListener('pointerdown', () => over.abort(), during);
  return {
    lifted: () => window.setTimeout(() => over.abort(), LIFT_MS),
    end: () => over.abort(),
  };
}

/**
 * Call `onPress` when a finger rests on `target` (D10). Touch only: a mouse
 * keeps its right-click and the visible buttons. Moving, lifting early or a
 * second finger cancels it, so scrolling never opens anything. The lift that
 * ends the press chooses nothing in what it opened. How long the finger rested
 * goes by the touches' own times: on a busy page the timer runs late, and the
 * lift can come first.
 */
export function useLongPress(
  target: RefObject<HTMLElement | null>,
  onPress: () => void,
  enabled = true,
) {
  const latest = useRef(onPress);
  latest.current = onPress;
  useEffect(() => {
    const element = target.current;
    if (!enabled || !element) return;
    let timer = 0;
    let start: { x: number; y: number; at: number } | null = null;
    let swallowed: ReturnType<typeof swallowLift> | null = null;
    const cancel = () => {
      window.clearTimeout(timer);
      start = null;
    };
    const press = () => {
      cancel();
      swallowed = swallowLift();
      latest.current();
    };
    const begin = (event: TouchEvent) => {
      cancel();
      if (event.touches.length !== 1) return;
      const touch = event.touches[0];
      start = { x: touch.clientX, y: touch.clientY, at: event.timeStamp };
      timer = window.setTimeout(press, LONG_PRESS_MS);
    };
    const move = (event: TouchEvent) => {
      if (!start) return;
      const touch = event.touches[0];
      if (
        Math.abs(touch.clientX - start.x) > SLOP ||
        Math.abs(touch.clientY - start.y) > SLOP
      )
        cancel();
    };
    const lift = () => {
      cancel();
      swallowed?.lifted();
    };
    const end = (event: TouchEvent) => {
      if (start && event.timeStamp - start.at >= LONG_PRESS_MS) press();
      lift();
    };
    element.addEventListener('touchstart', begin, { passive: true });
    element.addEventListener('touchmove', move, { passive: true });
    element.addEventListener('touchend', end);
    element.addEventListener('touchcancel', lift);
    return () => {
      cancel();
      swallowed?.end();
      element.removeEventListener('touchstart', begin);
      element.removeEventListener('touchmove', move);
      element.removeEventListener('touchend', end);
      element.removeEventListener('touchcancel', lift);
    };
  }, [target, enabled]);
}
