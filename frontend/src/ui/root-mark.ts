import { useLayoutEffect } from 'react';

/**
 * Marks the page (`data-<name>` on its root) while `on`, for styles elsewhere
 * that follow it. A `:has()` rule on the whole page does the same, but makes
 * the browser check every message again on each key typed.
 */
export function useRootMark(
  name: 'phone-tabs' | 'phone-asking' | 'pwa-status',
  on = true,
) {
  useLayoutEffect(() => {
    if (!on) return;
    const root = document.documentElement;
    root.setAttribute(`data-${name}`, '');
    return () => root.removeAttribute(`data-${name}`);
  }, [name, on]);
}
