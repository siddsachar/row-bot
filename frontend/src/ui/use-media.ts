import { useEffect, useState } from 'react';

/** The phone layout (below 768px), where pages lay out for one hand. */
export const PHONE_LAYOUT = '(max-width: 767px)';

/** Whether a media query matches now; follows it as the window changes. */
export function useMedia(query: string): boolean {
  const read = () =>
    typeof matchMedia === 'function' ? matchMedia(query).matches : false;
  const [matches, setMatches] = useState(read);
  useEffect(() => {
    if (typeof matchMedia !== 'function') return;
    const media = matchMedia(query);
    const changed = () => setMatches(media.matches);
    media.addEventListener('change', changed);
    changed();
    return () => media.removeEventListener('change', changed);
  }, [query]);
  return matches;
}

/**
 * A touch-first device: a phone, or a tablet with no trackpad. Its keyboard's
 * Return adds a line and Send sends. A touchscreen laptop's main pointer is
 * its mouse or trackpad, so it keeps Enter to send. An iPad says touch even
 * with a trackpad, which only its fine pointer gives away. Elsewhere that
 * says nothing: a phone with a stylus has one too (and may say it hovers).
 */
export function useTouchFirst(): boolean {
  const coarse = useMedia('(pointer: coarse)');
  const fine = useMedia('(any-pointer: fine)');
  return coarse && !(fine && /^(Mac|iPad)/.test(navigator.platform));
}

const FIELD_SIZING =
  typeof CSS !== 'undefined' &&
  typeof CSS.supports === 'function' &&
  CSS.supports('field-sizing', 'content');

/**
 * Fit a message box to its text, up to *max*; empty, it rests at one line (a
 * wrapped placeholder must not size it). Engines with CSS field-sizing do it
 * in their own layout pass; measuring there would force one more.
 */
export function fitField(
  field: HTMLTextAreaElement | null,
  min: number,
  max: number,
) {
  if (!field || FIELD_SIZING) return;
  field.style.height = '';
  if (!field.value) return;
  field.style.height = 'auto';
  field.style.height = `${Math.min(max, Math.max(min, field.scrollHeight))}px`;
}
