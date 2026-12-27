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
 * Notices float above this element (styles.css): it publishes how far its top
 * edge is from the bottom of the window. Hidden (Home, a route), it is 0.
 */
export function useNoticeClearance(
  find: () => Element | null | undefined,
  deps: DependencyList,
) {
  useLayoutEffect(() => {
    const element = find();
    if (!element) return;
    const own = {};
    const publish = () => {
      const shown = element.getClientRects().length > 0;
      const clearance = shown
        ? window.innerHeight - element.getBoundingClientRect().top
        : 0;
      clearances.set(own, Math.max(0, Math.round(clearance)));
      publishClearance();
    };
    publish();
    // Its own size, and its column's (a bottom panel or the keyboard moves it).
    // Its border box: the install notice raises a composer with padding alone.
    const observer =
      typeof ResizeObserver === 'function'
        ? new ResizeObserver(publish)
        : undefined;
    observer?.observe(element, { box: 'border-box' });
    const column = element.parentElement;
    if (column) observer?.observe(column);
    // A bar that sticks to its column's foot rises a little at the very end.
    column?.addEventListener('scroll', publish, { passive: true });
    window.addEventListener('resize', publish);
    return () => {
      observer?.disconnect();
      column?.removeEventListener('scroll', publish);
      window.removeEventListener('resize', publish);
      clearances.delete(own);
      publishClearance();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
}
