import { type RefObject, useLayoutEffect, useRef } from 'react';

/** Where a visit to a list was left. */
export type ListPlace<Filter extends string> = {
  filter: Filter;
  page: number;
  /** How far down it was scrolled, in pixels. */
  top: number;
  /** How many of the page's rows reach down to there. */
  rows: number;
};
const LONGEST = 50;
/** By history entry: Back returns to its own visit, a new visit starts at the top. */
const places = new Map<string, ListPlace<string>>();

export const listPlace = <Filter extends string>(
  key: string,
): ListPlace<Filter> | undefined =>
  places.get(key) as ListPlace<Filter> | undefined;

function scrollerOf(element: HTMLElement | null): HTMLElement | null {
  for (let node = element?.parentElement; node; node = node.parentElement)
    if (/auto|scroll/.test(getComputedStyle(node).overflowY)) return node;
  return null;
}

/** Keeps the place of the list in `list`, and returns once to where `from` left it. */
export function useListPlace<Filter extends string>(
  list: RefObject<HTMLElement | null>,
  key: string,
  { filter, page, rows }: { filter: Filter; page: number; rows: number },
  from: ListPlace<Filter> | undefined,
): void {
  const pending = useRef(from);
  const settled = useRef(false);
  const shown = useRef({ filter, page, rows });
  const drawn = rows > 0;
  useLayoutEffect(() => {
    shown.current = { filter, page, rows };
  });
  useLayoutEffect(() => {
    const scroller = drawn ? scrollerOf(list.current) : null;
    if (!scroller) return;
    if (pending.current) scroller.scrollTop = pending.current.top;
    pending.current = undefined;
    const keep = () => {
      const { filter, page, rows } = shown.current;
      const { scrollTop: top, clientHeight, scrollHeight } = scroller;
      places.delete(key);
      places.set(key, {
        filter,
        page,
        top,
        rows: Math.ceil((rows * (top + clientHeight)) / (scrollHeight || 1)),
      });
      if (places.size > LONGEST) places.delete(places.keys().next().value!);
    };
    // Another page or filter without a scroll; not on arrival, where measuring costs the first picture.
    if (settled.current) keep();
    settled.current = true;
    scroller.addEventListener('scroll', keep, { passive: true });
    return () => scroller.removeEventListener('scroll', keep);
  }, [drawn, filter, key, list, page]);
}
