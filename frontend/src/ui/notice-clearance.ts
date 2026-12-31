import { type DependencyList, useLayoutEffect } from 'react';

// How far each thing notices float above (a composer, a Save bar) reaches up
// from the bottom of the window. Notices clear the highest one; with none
// mounted, the variable goes.
const clearances = new Map<object, number>();
function publishClearance() {
  const root = document.documentElement;
  if (clearances.size === 0) root.style.removeProperty('--composer-clearance');
  else
    root.style.setProperty(
      '--composer-clearance',
      `${Math.max(...clearances.values())}px`,
    );
}

/**
 * Notices float above this element (styles.css) until the returned function
 * runs: it publishes how far its top edge is from the bottom of the window.
 * Hidden (Home, a route), it is 0. As a `ref`, it does so while it is drawn.
 */
export function noticesAbove(element: Element | null) {
  if (!element) return;
  const own = {};
  const publish = () => {
    const shown = element.getClientRects().length > 0;
    const clearance = Math.max(
      0,
      shown
        ? Math.round(window.innerHeight - element.getBoundingClientRect().top)
        : 0,
    );
    if (clearances.get(own) === clearance) return;
    clearances.set(own, clearance);
    publishClearance();
  };
  publish();
  // Its own size, and that of what holds it (a bottom panel or the keyboard
  // moves it). Its border box: the install notice raises a composer with
  // padding alone.
  // The notices move a frame later, as they watch their own size too.
  let frame = 0;
  const observer =
    typeof ResizeObserver === 'function'
      ? new ResizeObserver(() => {
          cancelAnimationFrame(frame);
          frame = requestAnimationFrame(publish);
        })
      : undefined;
  observer?.observe(element, { box: 'border-box' });
  // A bar that sticks to the foot of what scrolls rises a little at its end.
  const scrollers: Element[] = [];
  for (
    let holder = element.parentElement;
    holder;
    holder = holder.parentElement
  ) {
    observer?.observe(holder);
    if (/auto|scroll/.test(getComputedStyle(holder).overflowY))
      scrollers.push(holder);
  }
  for (const scroller of scrollers)
    scroller.addEventListener('scroll', publish, { passive: true });
  window.addEventListener('resize', publish);
  return () => {
    observer?.disconnect();
    cancelAnimationFrame(frame);
    for (const scroller of scrollers)
      scroller.removeEventListener('scroll', publish);
    window.removeEventListener('resize', publish);
    clearances.delete(own);
    publishClearance();
  };
}

/** `noticesAbove` for an element whose own `ref` is taken. */
export function useNoticeClearance(
  find: () => Element | null | undefined,
  deps: DependencyList,
) {
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => noticesAbove(find() ?? null), deps);
}

const holding = new Set<object>();
const listeners = new Set<() => void>();
/** Whether something on the screen has notices wait on a phone, and move to the top elsewhere. */
export const noticesHeld = {
  subscribe(listener: () => void) {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },
  now: () => holding.size > 0,
};

/**
 * On a phone, notices wait while any of this element is on the screen, as they
 * do behind a dialog: a person approves only what they can read, and there is
 * no room beside a card for both. In a larger window they show at the top
 * meanwhile. A `ref`, for as long as its card waits.
 */
export function noticesWait(element: Element | null) {
  if (!element || typeof IntersectionObserver !== 'function') return;
  const own = {};
  const hold = (on: boolean) => {
    if (on === holding.has(own)) return;
    if (on) holding.add(own);
    else holding.delete(own);
    listeners.forEach((listener) => listener());
  };
  const observer = new IntersectionObserver((seen) =>
    hold(seen[seen.length - 1].isIntersecting),
  );
  observer.observe(element);
  return () => {
    observer.disconnect();
    hold(false);
  };
}
