import { act, fireEvent, render } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LONG_PRESS_MS, useLongPress } from './long-press';

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

function Pressable({ onPress }: { onPress: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  useLongPress(ref, onPress);
  return <div ref={ref} data-testid="target" />;
}

function touch(
  target: Element,
  type: string,
  x = 50,
  y = 50,
  fingers = 1,
  at = 0,
) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.defineProperty(event, 'timeStamp', { value: at });
  Object.defineProperty(event, 'touches', {
    value: Array.from({ length: type === 'touchend' ? 0 : fingers }, () => ({
      clientX: x,
      clientY: y,
    })),
  });
  target.dispatchEvent(event);
}

it('calls back once a finger has rested for the long-press time', () => {
  const onPress = vi.fn();
  const { getByTestId } = render(<Pressable onPress={onPress} />);
  touch(getByTestId('target'), 'touchstart');
  act(() => vi.advanceTimersByTime(LONG_PRESS_MS - 1));
  expect(onPress).not.toHaveBeenCalled();
  act(() => vi.advanceTimersByTime(1));
  expect(onPress).toHaveBeenCalledTimes(1);
});

it('never fires for a tap, a scroll or a two-finger touch', () => {
  const onPress = vi.fn();
  const { getByTestId } = render(<Pressable onPress={onPress} />);
  const target = getByTestId('target');
  touch(target, 'touchstart');
  touch(target, 'touchend');
  touch(target, 'touchstart');
  touch(target, 'touchmove', 50, 80);
  touch(target, 'touchstart', 50, 50, 2);
  act(() => vi.advanceTimersByTime(LONG_PRESS_MS * 2));
  expect(onPress).not.toHaveBeenCalled();
});

it('never lets the lift choose what opened under the finger, and lets the next tap through', () => {
  const chosen = vi.fn();
  const { getByTestId } = render(
    <>
      <Pressable onPress={() => undefined} />
      <button type="button" onClick={chosen} onPointerUp={chosen}>
        Pin
      </button>
    </>,
  );
  const target = getByTestId('target');
  const entry = document.querySelector('button')!;
  const lift = () => {
    fireEvent.pointerUp(entry);
    touch(target, 'touchend');
    fireEvent.click(entry);
  };
  touch(target, 'touchstart');
  act(() => vi.advanceTimersByTime(LONG_PRESS_MS));
  lift();
  expect(chosen).not.toHaveBeenCalled();
  // A tap right after it counts, and so does a click without a press later on.
  fireEvent.pointerDown(entry);
  fireEvent.click(entry);
  expect(chosen).toHaveBeenCalledTimes(1);
  touch(target, 'touchstart');
  act(() => vi.advanceTimersByTime(LONG_PRESS_MS));
  lift();
  act(() => vi.advanceTimersByTime(1000));
  fireEvent.click(entry);
  expect(chosen).toHaveBeenCalledTimes(2);
});

it('opens at the lift when a busy page kept its timer from running', () => {
  const onPress = vi.fn();
  const { getByTestId } = render(<Pressable onPress={onPress} />);
  const target = getByTestId('target');
  // The finger rested for 700 ms; the page handles its lift before the timer.
  touch(target, 'touchstart', 50, 50, 1, 1000);
  touch(target, 'touchend', 50, 50, 1, 1700);
  expect(onPress).toHaveBeenCalledTimes(1);
  // The late timer doesn't open it a second time.
  act(() => vi.advanceTimersByTime(LONG_PRESS_MS * 2));
  expect(onPress).toHaveBeenCalledTimes(1);
});

it('opens only the menu at a late lift, never the chat under the finger', () => {
  const onPress = vi.fn();
  const openChat = vi.fn();
  const { getByTestId } = render(
    <div onClick={openChat}>
      <Pressable onPress={onPress} />
    </div>,
  );
  const target = getByTestId('target');
  touch(target, 'touchstart', 50, 50, 1, 1000);
  touch(target, 'touchend', 50, 50, 1, 1700);
  // The browser sends the lift's click after it.
  fireEvent.click(target);
  expect(onPress).toHaveBeenCalledTimes(1);
  expect(openChat).not.toHaveBeenCalled();
  // The next tap opens the chat as usual.
  fireEvent.pointerDown(target);
  fireEvent.click(target);
  expect(openChat).toHaveBeenCalledTimes(1);
});

it('stays closed at the lift of a short touch, a scroll, or one the browser took over', () => {
  const onPress = vi.fn();
  const { getByTestId } = render(<Pressable onPress={onPress} />);
  const target = getByTestId('target');
  touch(target, 'touchstart', 50, 50, 1, 1000);
  touch(target, 'touchend', 50, 50, 1, 1000 + LONG_PRESS_MS - 1);
  touch(target, 'touchstart', 50, 50, 1, 2000);
  touch(target, 'touchmove', 50, 80, 1, 2100);
  touch(target, 'touchend', 50, 80, 1, 2900);
  touch(target, 'touchstart', 50, 50, 1, 3000);
  touch(target, 'touchcancel', 50, 50, 1, 3900);
  // A second finger joined, then both lifted.
  touch(target, 'touchstart', 50, 50, 1, 4000);
  touch(target, 'touchstart', 50, 50, 2, 4100);
  touch(target, 'touchend', 50, 50, 1, 4900);
  act(() => vi.advanceTimersByTime(LONG_PRESS_MS * 2));
  expect(onPress).not.toHaveBeenCalled();
});
