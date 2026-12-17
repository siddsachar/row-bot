import { act, cleanup, render } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { BuddyPack, BuddySnapshot } from '../shell/BuddyControls';
import { BuddyAvatar } from './BuddyAvatar';
import { orbMask } from './BuddyOrb';
import type { LivingBuddyHandle } from './living/LivingBuddy';

afterEach(cleanup);

const minimal: BuddyPack = {
  id: 'minimal',
  name: 'Buddy Minimal',
  revision: 'r1',
  runtime: 'orb',
  available: true,
  generated: false,
  assets: [{ id: 'preview', content_type: 'image/png' }],
  animation_map: {},
};

const snapshot = (activity: string) =>
  ({
    activity,
    preferences: { collapsed: false, animation_intensity: 'normal' },
    status: { mood: 'calm', animation: 'idle' },
  }) as unknown as BuddySnapshot;

function cell(mask: string, row: number, column: number) {
  const bytes = Uint8Array.from(atob(mask), (char) => char.charCodeAt(0));
  const index = row * 24 + column;
  return (bytes[index >> 3] & (0x80 >> (index & 7))) !== 0;
}

describe('The Minimal look', () => {
  it('draws an orb that says what Row-Bot is doing, and loads no art', () => {
    const loadMedia = vi.fn();
    const { container, rerender } = render(
      <BuddyAvatar
        conversation={null}
        pack={minimal}
        snapshot={snapshot('tool')}
        loadMedia={loadMedia}
      />,
    );
    const orb = () => container.querySelector('.buddy-orb') as HTMLElement;
    expect(orb().dataset.mood).toBe('working');
    rerender(
      <BuddyAvatar
        conversation={null}
        pack={minimal}
        snapshot={snapshot('approval')}
        loadMedia={loadMedia}
      />,
    );
    expect(orb().dataset.mood).toBe('waiting');
    expect(
      container
        .querySelector('.buddy-avatar-frame')
        ?.getAttribute('data-media'),
    ).toBe('orb');
    expect(loadMedia).not.toHaveBeenCalled();
  });

  it('gives the desktop pet a click mask of the orb only, and every gesture pulses it', () => {
    const handle = createRef<LivingBuddyHandle | null>();
    const { container } = render(
      <BuddyAvatar
        conversation={null}
        pack={minimal}
        snapshot={snapshot('idle')}
        loadMedia={vi.fn()}
        framing="pet"
        handle={handle}
      />,
    );
    const mask = handle.current!.mask()!;
    expect(mask).toBe(orbMask(168, 176));
    expect(cell(mask, 16, 12)).toBe(true); // the orb, low in the box
    expect(cell(mask, 2, 12)).toBe(false); // above it: clicks pass through
    expect(cell(mask, 16, 1)).toBe(false); // beside it
    act(() => handle.current!.trigger('point'));
    expect(
      container.querySelector('.buddy-orb-core')?.getAttribute('data-pulse'),
    ).toBe('true');
  });
});
