import { useSyncExternalStore } from 'react';
import { PHONE_LAYOUT, useMedia } from './use-media';

/** One rem at the default text size (tokens.css). */
const REM = 14;
/** From here names take a second line and hints are short (phone-large-text.css). */
const LARGE = 1.25;

let large = false;
const listeners = new Set<() => void>();

/** A phone or a small tablet held either way: its text size is the person's own setting. */
function isPhone(): boolean {
  return (
    typeof matchMedia === 'function' &&
    matchMedia('(pointer: coarse)').matches &&
    Math.min(screen.width, screen.height) < 768
  );
}

/**
 * Follows the person's text size. A phone's browser leaves the text at its
 * usual size unless the page asks for the phone's own setting, which this
 * does; a computer is not asked, as the same tag changes its zoom. Large text
 * is marked on the root element as `data-large-text`.
 */
export function installTextSize(): () => void {
  const root = document.documentElement;
  if (isPhone() && !document.querySelector('meta[name="text-scale"]')) {
    const tag = document.createElement('meta');
    tag.name = 'text-scale';
    tag.content = 'scale';
    document.head.append(tag);
  }
  const read = () => {
    const now = parseFloat(getComputedStyle(root).fontSize) >= REM * LARGE;
    if (now === large) return;
    large = now;
    root.toggleAttribute('data-large-text', now);
    listeners.forEach((listener) => listener());
  };
  read();
  if (typeof ResizeObserver === 'undefined') return () => undefined;
  // One rem wide: it changes size when the text does, also while the app is open.
  const probe = document.createElement('div');
  probe.setAttribute('aria-hidden', 'true');
  probe.style.cssText =
    'position:absolute;top:0;left:0;width:1rem;height:0;visibility:hidden;pointer-events:none';
  document.body.append(probe);
  const observer = new ResizeObserver(read);
  observer.observe(probe);
  return () => {
    observer.disconnect();
    probe.remove();
  };
}

/** A phone with large text: its hints say less, so they can be read. */
export function useLargeText(): boolean {
  const phone = useMedia(PHONE_LAYOUT);
  const now = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => large,
    () => false,
  );
  return phone && now;
}
