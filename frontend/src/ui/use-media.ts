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
 * A touch-first device: a phone, or a tablet with no trackpad or mouse. Its
 * keyboard's Return adds a line and Send sends. A tablet with a trackpad or a
 * touchscreen laptop has a fine pointer, so it keeps Enter to send.
 */
export function useTouchFirst(): boolean {
  const coarse = useMedia('(hover: none) and (pointer: coarse)');
  const fine = useMedia('(any-pointer: fine)');
  return coarse && !fine;
}
