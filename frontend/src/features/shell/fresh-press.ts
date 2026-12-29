import {
  useLayoutEffect,
  useRef,
  type KeyboardEvent,
  type MouseEvent,
  type PointerEvent,
  type RefObject,
} from 'react';

/** How long after it is painted a button ignores presses: they were meant for what stood there before. */
export const FRESH_PRESS_MS = 400;

/**
 * Buttons that change places under a finger: a press counts for what the
 * person saw. When `place` changes, a press on a button inside `box` that
 * `guards` names is ignored if it began before the new buttons were painted,
 * or within a moment after. A later one always counts, also after a slow
 * paint, and nothing looks different meanwhile; `data-fresh` on the box says
 * how long that is (the browser tests wait for it, as a person would).
 */
export function useFreshPress(
  box: RefObject<HTMLElement | null>,
  place: string,
  guards: (button: Element) => boolean,
  /** Another chat, or another width: all of it is new, and nothing swaps under a finger. */
  scene = '',
) {
  const readyAt = useRef(0);
  const press = useRef<{ at: number; key?: string } | null>(null);
  const shown = useRef({ place, scene });
  useLayoutEffect(() => {
    const before = shown.current;
    shown.current = { place, scene };
    if (before.place === place || before.scene !== scene) return;
    readyAt.current = Infinity;
    const element = box.current;
    element?.setAttribute('data-fresh', '');
    let timer = 0;
    // The task after the next frame: by then the change is on the screen.
    const frame = requestAnimationFrame(() => {
      timer = window.setTimeout(() => {
        readyAt.current = performance.now() + FRESH_PRESS_MS;
        timer = window.setTimeout(
          () => element?.removeAttribute('data-fresh'),
          FRESH_PRESS_MS,
        );
      });
    });
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      element?.removeAttribute('data-fresh');
      // Never painted: nothing is left to wait for.
      if (readyAt.current === Infinity) readyAt.current = performance.now();
    };
  }, [box, place, scene]);
  return {
    onPointerDownCapture: (event: PointerEvent) => {
      press.current = { at: event.timeStamp };
    },
    onKeyDownCapture: (event: KeyboardEvent) => {
      // A key held down is one press, however often it repeats.
      if (!event.repeat && (event.key === 'Enter' || event.key === ' '))
        press.current = { at: event.timeStamp, key: event.key };
    },
    onKeyUpCapture: () => {
      // Enter has clicked by now; Space clicks after this.
      if (press.current?.key === 'Enter') press.current = null;
    },
    onBlurCapture: () => {
      if (press.current?.key) press.current = null;
    },
    onClickCapture: (event: MouseEvent) => {
      const began = press.current?.at ?? event.timeStamp;
      if (press.current?.key !== 'Enter') press.current = null;
      const button =
        event.target instanceof Element ? event.target.closest('button') : null;
      if (!button || !guards(button) || began >= readyAt.current) return;
      event.preventDefault();
      event.stopPropagation();
    },
  };
}

/** How far a hand may drift within one press; further is a drag, or a change of mind. */
const PRESS_DRIFT_PX = 8;

/**
 * Buttons that rows arriving above them push along: a press counts for the
 * button it began on. Released where that button no longer is, the browser
 * makes no click of it, or one on nothing; this makes the click it was. Spread
 * it on the element that scrolls: a list scrolled meanwhile was moved by hand.
 */
export function useHeldPress() {
  return {
    onMouseDownCapture: (down: MouseEvent<HTMLElement>) => {
      const button =
        down.target instanceof Element
          ? down.target.closest<HTMLElement>('button, a[href]')
          : null;
      if (!button || down.button !== 0) return;
      if (down.ctrlKey || down.metaKey || down.shiftKey || down.altKey) return;
      const { left, top } = button.getBoundingClientRect();
      const list = down.currentTarget;
      const scrolled = list.scrollTop;
      const press = new AbortController();
      const done = () => press.abort();
      const up = (event: globalThis.MouseEvent) => {
        if (event.button !== 0) return;
        done();
        if (list.scrollTop !== scrolled) return;
        const now = button.getBoundingClientRect();
        const still =
          event.target instanceof Node && button.contains(event.target);
        const moved =
          Math.abs(now.left - left) >= 1 || Math.abs(now.top - top) >= 1;
        const drift = Math.hypot(
          event.clientX - down.clientX,
          event.clientY - down.clientY,
        );
        if (button.isConnected && moved && !still && drift <= PRESS_DRIFT_PX)
          button.click();
      };
      const during = { capture: true, signal: press.signal };
      window.addEventListener('mouseup', up, during);
      // A release that never comes here (another window took it) ends too.
      for (const end of ['mousedown', 'dragstart', 'pointercancel'])
        window.addEventListener(end, done, during);
      // The window's own: not captured, or each field losing focus would end it.
      window.addEventListener('blur', done, { signal: press.signal });
    },
  };
}
