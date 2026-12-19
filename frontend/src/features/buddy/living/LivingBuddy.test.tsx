import { render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { BuddyPack, BuddySnapshot } from '../../shell/BuddyControls';
import { LivingBuddy } from './LivingBuddy';

/** Canvases whose WebGL context was given up: like the browser's, it never comes back. */
const lost = vi.hoisted(() => new Set<HTMLCanvasElement>());

vi.mock('./renderer', () => ({
  viewFor: () => [0, 0, 1, 1],
  BuddyRenderer: class {
    constructor(private canvas: HTMLCanvasElement) {}
    get lost() {
      return lost.has(this.canvas);
    }
    draw() {}
    dispose() {
      lost.add(this.canvas);
      this.canvas.dispatchEvent(new Event('webglcontextlost'));
    }
  },
}));
vi.mock('./rig', () => ({ parseRig: () => ({}), buildRig: () => ({}) }));
vi.mock('./controller', () => ({
  MotionController: class {
    update = () => ({ fps: 60, pose: {}, sparkles: [], time: 0 });
    trigger() {}
  },
}));

beforeEach(() => {
  vi.stubGlobal('createImageBitmap', async () => ({}));
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    drawImage() {},
    getImageData: () => ({ data: new Uint8ClampedArray(128 * 128 * 4) }),
  } as never);
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('keeps drawing Buddy when the page reconnects after a restart', async () => {
  const pack = {
    id: 'buddy',
    revision: 'r1',
    available: true,
    runtime: 'living',
    assets: [{ id: 'art' }, { id: 'rig' }],
  } as unknown as BuddyPack;
  const snapshot = {
    activity: 'idle',
    status: {},
    preferences: {},
  } as unknown as BuddySnapshot;
  const buddy = () => (
    <LivingBuddy
      conversation={null}
      pack={pack}
      snapshot={snapshot}
      loadMedia={async () => new Blob(['{}'])}
      still={<i>Logo</i>}
    />
  );
  const { container, rerender } = render(buddy());
  const shown = () =>
    container.querySelector('.living-buddy')?.getAttribute('data-runtime');
  await waitFor(() => expect(shown()).toBe('live'));

  rerender(buddy()); // a new connection brings a new media loader
  expect(shown()).toBe('loading');
  await waitFor(() => expect(shown()).toBe('live'));
  expect(container.querySelectorAll('canvas')).toHaveLength(1);
});
