import { useEffect, useImperativeHandle, useRef, useState } from 'react';
import type { BuddySnapshot } from '../shell/BuddyControls';
import type { LivingBuddyHandle } from './living/LivingBuddy';
import type { Framing } from './living/renderer';
import { buddyListening, buddyVoiceLevel } from './living/voice';
import './BuddyOrb.css';

/** Where the orb sits in its frame (fractions): low in the pet's box, so it rests on the floor. */
export const ORB_PLACE: Record<Framing, { x: number; y: number; d: number }> = {
  pet: { x: 0.5, y: 0.66, d: 0.5 },
  head: { x: 0.5, y: 0.5, d: 0.62 },
  portrait: { x: 0.5, y: 0.5, d: 0.6 },
};

const CELLS = 24;

/**
 * The pet's click mask for the orb (24×24 cells over a width×height box,
 * row by row, the first cell in a byte's top bit): the disc, a little
 * generous, so a click on its glow still reaches it.
 */
export function orbMask(width: number, height: number): string {
  const { x, y, d } = ORB_PLACE.pet;
  const radius = (d * width) / 2 + 4;
  const bytes = new Uint8Array((CELLS * CELLS) / 8);
  for (let row = 0; row < CELLS; row++)
    for (let column = 0; column < CELLS; column++) {
      const cx = ((column + 0.5) / CELLS) * width - x * width;
      const cy = ((row + 0.5) / CELLS) * height - y * height;
      if (Math.hypot(cx, cy) > radius) continue;
      const index = row * CELLS + column;
      bytes[index >> 3] |= 0x80 >> (index & 7);
    }
  return btoa(String.fromCharCode(...bytes));
}

const MOODS: Record<string, string> = {
  thinking: 'thinking',
  generating: 'thinking',
  tool: 'working',
  approval: 'waiting',
  error: 'error',
  completed: 'done',
};

/**
 * The Minimal look: an orb, drawn by the browser, in place of the
 * character. It breathes at rest, turns while Row-Bot thinks or works,
 * shows a ring while it listens, swells with its voice, goes amber while
 * something waits for the person and red on an error. Reduced motion keeps
 * it still apart from its colours.
 */
export function BuddyOrb({
  snapshot,
  framing,
  preview,
  handle,
  width = 168,
  height = 176,
}: {
  snapshot: BuddySnapshot;
  framing: Framing;
  preview: boolean;
  handle?: React.RefObject<LivingBuddyHandle | null>;
  /** The pet's box, for its click mask. */
  width?: number;
  height?: number;
}) {
  const element = useRef<HTMLSpanElement>(null);
  const [pulse, setPulse] = useState(0);
  const [listening, setListening] = useState(false);
  useImperativeHandle(
    handle,
    () => ({
      // Every gesture (a point, a landing, a wave) is one pulse.
      trigger: () => setPulse((count) => count + 1),
      requestMask: () => undefined,
      mask: () => orbMask(width, height),
    }),
    [width, height],
  );

  // The voice: four reads a second while silent, every frame while it speaks.
  useEffect(() => {
    if (preview) return;
    let frame = 0;
    let timer = 0;
    let shown = -1;
    const read = () => {
      const level = buddyVoiceLevel();
      const rounded = Math.round(level * 20) / 20;
      if (rounded !== shown) {
        shown = rounded;
        element.current?.style.setProperty('--orb-voice', String(rounded));
      }
      setListening(buddyListening());
      if (level > 0) frame = requestAnimationFrame(read);
      else timer = window.setTimeout(read, 250);
    };
    read();
    return () => {
      cancelAnimationFrame(frame);
      window.clearTimeout(timer);
    };
  }, [preview]);

  const place = ORB_PLACE[framing];
  const mood = MOODS[snapshot.activity ?? 'idle'] ?? 'idle';
  return (
    <span
      ref={element}
      className="buddy-orb"
      data-mood={mood}
      data-listening={listening ? 'true' : undefined}
      data-still={preview ? 'true' : undefined}
      style={
        {
          '--orb-x': `${place.x * 100}%`,
          '--orb-y': `${place.y * 100}%`,
          '--orb-d': `${place.d * 100}%`,
        } as React.CSSProperties
      }
    >
      <span className="buddy-orb-ring" />
      <span
        className="buddy-orb-core"
        key={pulse}
        data-pulse={pulse ? 'true' : undefined}
      />
    </span>
  );
}
