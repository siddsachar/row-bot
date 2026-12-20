import { afterEach, expect, it, vi } from 'vitest';
import { canvasSize } from './canvas-size';

afterEach(() => vi.unstubAllGlobals());

function measured(size: { width: number; height: number }) {
  const canvas = document.createElement('canvas');
  let reads = 0;
  Object.defineProperty(canvas, 'clientWidth', {
    get: () => {
      reads += 1;
      return size.width;
    },
  });
  Object.defineProperty(canvas, 'clientHeight', { get: () => size.height });
  return { canvas, reads: () => reads };
}

it('reads the canvas once for any number of frames, and again when it changes', () => {
  let changed = () => {};
  const disconnect = vi.fn();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      constructor(callback: () => void) {
        changed = callback;
      }
      observe() {}
      disconnect = disconnect;
    },
  );
  const size = { width: 64, height: 80 };
  const { canvas, reads } = measured(size);
  const watched = canvasSize(canvas);
  for (let frame = 0; frame < 120; frame += 1)
    expect(watched.read()).toEqual({ width: 64, height: 80 });
  expect(reads()).toBe(1);
  size.width = 200;
  changed();
  expect(watched.read()).toEqual({ width: 200, height: 80 });
  expect(reads()).toBe(2);
  watched.stop();
  expect(disconnect).toHaveBeenCalledOnce();
});

it('follows the canvas where nothing reports its changes', () => {
  vi.stubGlobal('ResizeObserver', undefined);
  const size = { width: 64, height: 80 };
  const { canvas } = measured(size);
  const watched = canvasSize(canvas);
  watched.read();
  size.width = 200;
  expect(watched.read().width).toBe(200);
});
