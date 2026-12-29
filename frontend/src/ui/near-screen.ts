import { useEffect, useRef, useState, type RefObject } from 'react';

/**
 * Whether an element has come near the screen, once and for good: what it
 * shows is read then, not while it is far down a list or in closed details.
 */
export function useNearScreen<Element extends HTMLElement>(
  wanted = true,
): [RefObject<Element | null>, boolean] {
  const element = useRef<Element>(null);
  const [near, setNear] = useState(false);
  useEffect(() => {
    const target = element.current;
    if (!wanted || near || !target) return;
    if (typeof IntersectionObserver === 'undefined') {
      setNear(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setNear(true);
      },
      { rootMargin: '200px' },
    );
    observer.observe(target);
    return () => observer.disconnect();
  }, [near, wanted]);
  return [element, near];
}
