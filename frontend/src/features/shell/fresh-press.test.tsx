import { act, fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { FRESH_PRESS_MS, useFreshPress } from './fresh-press';

/** One button that says Stop or Send, as the composer's does; Stop never waits. */
function Bar({
  place,
  onPress,
  scene,
}: {
  place: 'Stop' | 'Send';
  scene?: string;
  onPress: (name: string) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const fresh = useFreshPress(
    box,
    place,
    (button) => button.textContent !== 'Stop',
    scene,
  );
  return (
    <div ref={box} data-testid="bar" {...fresh}>
      <button onClick={() => onPress(place)}>{place}</button>
    </div>
  );
}

beforeEach(() => {
  vi.useFakeTimers({
    toFake: [
      'setTimeout',
      'clearTimeout',
      'requestAnimationFrame',
      'cancelAnimationFrame',
      'performance',
    ],
  });
  // A page's first moment: React reads a time stamp of 0 as none.
  vi.advanceTimersByTime(1_000);
});
afterEach(() => vi.useRealTimers());

/** An event as the browser stamps it: with the time it began. */
function fire(type: string, init: Record<string, unknown> = {}) {
  const event = new (type.startsWith('key') ? KeyboardEvent : MouseEvent)(
    type,
    {
      bubbles: true,
      cancelable: true,
      ...init,
    },
  );
  Object.defineProperty(event, 'timeStamp', { value: performance.now() });
  fireEvent(screen.getByRole('button'), event);
}
function tap() {
  fire('pointerdown');
  fire('click', { detail: 1 });
}
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

test('a press counts from a moment after the new button is painted', () => {
  const pressed = vi.fn();
  const view = render(<Bar place="Stop" onPress={pressed} />);
  tap();
  expect(pressed).toHaveBeenCalledWith('Stop');
  pressed.mockClear();

  view.rerender(<Bar place="Send" onPress={pressed} />);
  tap();
  pass(FRESH_PRESS_MS - 50);
  tap();
  // No mouse, key or finger: a screen reader's press.
  fire('click');
  expect(pressed).not.toHaveBeenCalled();
  pass(100);
  tap();
  expect(pressed).toHaveBeenCalledExactlyOnceWith('Send');
});

test('a press that began on the old button never counts, however long it is held', () => {
  const pressed = vi.fn();
  const view = render(<Bar place="Stop" onPress={pressed} />);
  fire('pointerdown');
  view.rerender(<Bar place="Send" onPress={pressed} />);
  pass(5_000);
  fire('click', { detail: 1 });
  expect(pressed).not.toHaveBeenCalled();
  tap();
  expect(pressed).toHaveBeenCalledOnce();
});

test('a held Enter is one press, and Space counts from when it went down', () => {
  const pressed = vi.fn();
  const view = render(<Bar place="Stop" onPress={pressed} />);
  fire('keydown', { key: 'Enter' });
  fire('click');
  expect(pressed).toHaveBeenCalledExactlyOnceWith('Stop');
  view.rerender(<Bar place="Send" onPress={pressed} />);
  pass(2_000);
  fire('keydown', { key: 'Enter', repeat: true });
  fire('click');
  fire('keydown', { key: 'Enter', repeat: true });
  fire('click');
  expect(pressed).toHaveBeenCalledOnce();
  fire('keyup', { key: 'Enter' });
  fire('keydown', { key: 'Enter' });
  fire('click');
  expect(pressed).toHaveBeenCalledTimes(2);

  view.rerender(<Bar place="Stop" onPress={pressed} />);
  pass(2_000);
  fire('keydown', { key: ' ' });
  view.rerender(<Bar place="Send" onPress={pressed} />);
  pass(2_000);
  fire('keyup', { key: ' ' });
  fire('click');
  expect(pressed).toHaveBeenCalledTimes(2);
  fire('keydown', { key: ' ' });
  fire('keyup', { key: ' ' });
  fire('click');
  expect(pressed).toHaveBeenCalledTimes(3);
});

test('Stop works at once', () => {
  const pressed = vi.fn();
  const view = render(<Bar place="Send" onPress={pressed} />);
  view.rerender(<Bar place="Stop" onPress={pressed} />);
  tap();
  expect(pressed).toHaveBeenCalledExactlyOnceWith('Stop');
});

test('another chat or width swaps nothing under a finger', () => {
  const pressed = vi.fn();
  const view = render(<Bar place="Stop" scene="one" onPress={pressed} />);
  view.rerender(<Bar place="Send" scene="two" onPress={pressed} />);
  tap();
  expect(pressed).toHaveBeenCalledExactlyOnceWith('Send');
});

test('the bar says how long the moment is', () => {
  const view = render(<Bar place="Stop" onPress={vi.fn()} />);
  expect(screen.getByTestId('bar')).not.toHaveAttribute('data-fresh');
  view.rerender(<Bar place="Send" onPress={vi.fn()} />);
  expect(screen.getByTestId('bar')).toHaveAttribute('data-fresh');
  pass(FRESH_PRESS_MS + 50);
  expect(screen.getByTestId('bar')).not.toHaveAttribute('data-fresh');
});
