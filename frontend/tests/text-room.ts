import { vi } from 'vitest';

/**
 * jsdom lays nothing out, so every element there is 0 px high and no text
 * counts as shown. This gives every element one size, and its text `text` px
 * of height: more than `box`, and some of it is cut.
 */
export function textRoom({ box = 40, text = 40 } = {}): void {
  const size = (name: 'clientHeight' | 'scrollHeight', value: number) =>
    vi.spyOn(Element.prototype, name, 'get').mockReturnValue(value);
  size('clientHeight', box);
  size('scrollHeight', text);
}
