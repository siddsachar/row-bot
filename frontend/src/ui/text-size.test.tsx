import { act, render, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import { installTextSize, useLargeText } from './text-size';

const root = document.documentElement;
let resized: () => void;
let stop: () => void;

/** A device: its media, its screen, and an observer the test sets off. */
function device({ coarse, width }: { coarse: boolean; width: number }) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query.includes('pointer') ? coarse : width < 768,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  vi.stubGlobal('screen', { width, height: 800 });
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        resized = callback;
      }
      observe() {}
      disconnect() {}
    },
  );
}
function textSize(size: string) {
  root.style.fontSize = size;
  act(() => resized());
}
const asked = () => document.querySelector('meta[name="text-scale"]');
function Hint() {
  return <p>{useLargeText() ? 'short' : 'long'}</p>;
}

afterEach(() => {
  root.style.fontSize = '14px';
  act(() => resized());
  stop();
  root.style.fontSize = '';
  asked()?.remove();
  vi.unstubAllGlobals();
});

test('a phone follows its own text size, also while the app is open', () => {
  device({ coarse: true, width: 360 });
  root.style.fontSize = '14px';
  stop = installTextSize();
  expect(asked()).toHaveAttribute('content', 'scale');
  render(<Hint />);
  expect(screen.getByText('long')).toBeVisible();
  textSize('28px');
  expect(root).toHaveAttribute('data-large-text');
  expect(screen.getByText('short')).toBeVisible();
  textSize('16px');
  expect(root).not.toHaveAttribute('data-large-text');
  expect(screen.getByText('long')).toBeVisible();
});

test('a computer is never asked, and keeps its hints', () => {
  device({ coarse: false, width: 1440 });
  root.style.fontSize = '28px';
  stop = installTextSize();
  expect(asked()).toBeNull();
  render(<Hint />);
  expect(screen.getByText('long')).toBeVisible();
});
