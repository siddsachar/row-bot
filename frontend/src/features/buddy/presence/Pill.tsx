import { Square } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { BuddyAvatar } from '../BuddyAvatar';
import type { LivingBuddyHandle } from '../living/LivingBuddy';
import type { BuddyMediaLoader } from '../media';
import type { BuddyPack, BuddySnapshot } from '../../shell/BuddyControls';
import { IconButton } from '../../../ui/primitives';
import type { Point, Scene } from './scene';
import './stage.css';

/**
 * Buddy's pill (WP5): in place of the Tk Stop bar while the stage is up.
 * Buddy, what Row-Bot is doing, Esc and Stop. Its window takes clicks but
 * never the keyboard, so the app Row-Bot works in keeps its focus.
 */
type Props = {
  scene: Scene;
  buddy: {
    snapshot: BuddySnapshot;
    pack: BuddyPack;
    loadMedia: BuddyMediaLoader;
  } | null;
  /** The spark relative to the pill, in its CSS pixels: Buddy looks at it. */
  spark: Point | null;
  onStop: (() => void) | null;
  stopping: boolean;
};

const WORDS: Record<NonNullable<Scene['state']>, string> = {
  listening: 'Listening',
  thinking: 'Thinking',
  acting: 'Working',
  paused: 'Paused while you use the computer',
  waiting: 'Waiting for your OK in Row-Bot',
  done: 'Done',
};

export function Pill({ scene, buddy, spark, onStop, stopping }: Props) {
  const handle = useRef<LivingBuddyHandle | null>(null);
  const since = scene.spark?.since;
  useEffect(() => {
    if (since !== undefined) handle.current?.trigger('point');
  }, [since]);
  const state = scene.state ?? 'acting';
  const label = scene.label || WORDS[state];
  const activity =
    state === 'acting'
      ? ('tool' as const)
      : state === 'waiting'
        ? ('approval' as const)
        : state === 'thinking'
          ? ('thinking' as const)
          : state === 'done'
            ? ('completed' as const)
            : ('idle' as const);
  return (
    <div
      className="buddy-pill"
      data-state={state}
      role="status"
      aria-live="polite"
    >
      <div className="pill-buddy">
        {buddy && (
          <BuddyAvatar
            conversation={null}
            pack={buddy.pack}
            snapshot={{ ...buddy.snapshot, activity }}
            loadMedia={buddy.loadMedia}
            framing="head"
            cursor={spark ? { ...spark, age: 0 } : null}
            handle={handle}
          />
        )}
      </div>
      <div className="pill-text">
        <span className="pill-label">
          <span className="pill-dot" aria-hidden="true" />
          <span>{label}</span>
        </span>
        {scene.app && state !== 'done' && (
          <span className="pill-app">{scene.app}</span>
        )}
      </div>
      {onStop && state !== 'done' && (
        <>
          <kbd className="pill-key" aria-hidden="true">
            Esc
          </kbd>
          <IconButton
            label="Stop"
            hint="Stop Row-Bot (Esc)"
            variant="secondary"
            className="pill-stop"
            disabled={stopping}
            onClick={onStop}
          >
            <Square size={14} fill="currentColor" aria-hidden="true" />
          </IconButton>
        </>
      )}
    </div>
  );
}
