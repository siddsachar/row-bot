import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { keepPlace, type PanelPlace } from './panel-place';

/*
 * jsdom lays nothing out: each field and card here has a place on the panel's
 * page, as far down as its width makes it, and moves as the panel scrolls.
 */
let resized: () => void;
let stop: () => void;

function panelOf(width: number) {
  const panel = document.createElement('section');
  panel.innerHTML =
    '<div class="video-scene"></div>' +
    '<input aria-label="Scene 1 line" value="Sign up">' +
    '<div class="video-scene"></div>' +
    '<input aria-label="Scene 2 line" value="Pick a plan">';
  document.body.append(panel);
  const size = { width };
  // Narrower, everything above is taller.
  const down = (at: number) => (at * 1000) / size.width;
  const lay = (element: Element, top: () => number, height = 40) => {
    element.getBoundingClientRect = () =>
      ({ top: top(), bottom: top() + height, height }) as DOMRect;
    Object.defineProperty(element, 'offsetHeight', { value: height });
  };
  lay(panel, () => 50, 600);
  Object.defineProperties(panel, {
    clientWidth: { get: () => size.width },
    clientHeight: { value: 600 },
  });
  [...panel.children].forEach((element, index) =>
    lay(element, () => 50 + down(400 * (index + 1)) - panel.scrollTop),
  );
  const [first, second] = panel.querySelectorAll('input');
  return {
    panel,
    first,
    second,
    top: (element: Element) => element.getBoundingClientRect().top - 50,
    scroll: (to: number) => {
      panel.scrollTop = to;
      panel.dispatchEvent(new Event('scroll'));
    },
    widen: (to: number) => {
      size.width = to;
      resized();
    },
    size,
  };
}

beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(told: () => void) {
        resized = told;
      }
      observe() {}
      disconnect() {}
    },
  );
});
afterEach(() => {
  stop();
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

it('holds the field typed in where it is as the panel gets wider or narrower', () => {
  const at = panelOf(500);
  stop = keepPlace(at.panel, null, () => undefined);
  at.second.focus();
  at.scroll(3000);
  expect(at.top(at.second)).toBe(200);
  for (const width of [1000, 250, 400]) {
    // The browser moves things first, and says it scrolled: that's no one's place.
    at.size.width = width;
    at.scroll(10);
    at.widen(width);
    expect(at.top(at.second)).toBe(200);
  }
});

it('a panel made anew goes on where the last one was, and stays there as it opens', () => {
  let place: PanelPlace | null = null;
  const side = panelOf(500);
  stop = keepPlace(side.panel, null, (next) => (place = next));
  side.second.focus();
  side.second.setSelectionRange(4, 4);
  side.scroll(3000);
  stop();
  side.panel.remove();
  const full = panelOf(50);
  stop = keepPlace(full.panel, place, () => undefined);
  expect(document.activeElement).toBe(full.second);
  expect(full.second.selectionStart).toBe(4);
  expect(full.top(full.second)).toBe(200);
  full.widen(400);
  expect(full.top(full.second)).toBe(200);
});

it('a field clicked while the panel still opens is the new place', () => {
  const at = panelOf(500);
  stop = keepPlace(at.panel, null, () => undefined);
  at.second.focus();
  at.scroll(3000);
  at.size.width = 400;
  at.scroll(1900);
  at.first.focus();
  expect(at.top(at.first)).toBe(100);
  at.widen(400);
  at.widen(1000);
  expect(at.top(at.first)).toBe(100);
});

it('with no field focused, holds the first card that starts in view', () => {
  const at = panelOf(1000);
  stop = keepPlace(at.panel, null, () => undefined);
  at.scroll(1150);
  const [, second] = at.panel.querySelectorAll('.video-scene');
  expect(at.top(second)).toBe(50);
  at.widen(500);
  expect(at.top(second)).toBe(50);
});
