import { useEffect, useMemo, useState } from 'react';
import type { BuddyPack, BuddySnapshot } from '../shell/BuddyControls';
import { revokeLater, usePageUnloading, type BuddyMediaLoader } from './media';
import glyph from '../../assets/row_bot_glyph_256.png';
import {
  isLivingPack,
  LivingBuddy,
  type LivingBuddyHandle,
} from './living/LivingBuddy';
import type { Framing } from './living/renderer';
import { BuddyOrb } from './BuddyOrb';
import './BuddyAvatar.css';

export {
  rememberBuddyMedia,
  revokeLater,
  useReducedMotion,
  type BuddyMediaLoader,
} from './media';

/** The pack's still: its cut-out art (shared with the living renderer), else its preview. */
function stillAsset(pack: BuddyPack | null) {
  if (!pack?.available) return '';
  if (pack.assets.some((asset) => asset.id === 'art')) return 'art';
  return pack.assets.some((asset) => asset.id === 'preview') ? 'preview' : '';
}

/**
 * Buddy, everywhere it appears: alive (the living renderer) when its pack
 * can be, its still otherwise and in pack previews, Row-Bot's glyph while
 * nothing else is known.
 */
export function BuddyAvatar({
  conversation,
  pack,
  snapshot,
  loadMedia,
  preview = false,
  framing = 'portrait',
  cursor,
  handle,
  glance = false,
}: {
  conversation: string | null;
  pack: BuddyPack | null;
  snapshot: BuddySnapshot;
  loadMedia: BuddyMediaLoader;
  preview?: boolean;
  framing?: Framing;
  /** The desktop pet: the cursor relative to Buddy's box. */
  cursor?: { x: number; y: number; age: number } | null;
  handle?: React.RefObject<LivingBuddyHandle | null>;
  /**
   * Something is waiting for the person (Proactive): at rest, Buddy looks up
   * with its "something for you" face. No words; the moment says the rest.
   */
  glance?: boolean;
}) {
  const [still, setStill] = useState('');
  const unloading = usePageUnloading();
  // The Minimal look draws itself: no art to load, in previews too.
  const orb = !!pack?.available && pack.runtime === 'orb';
  const living = !orb && !preview && isLivingPack(pack);
  // A living Buddy draws its own art: its still is read only where it can't.
  const [livingStill, setLivingStill] = useState(false);
  const asset = orb || (living && !livingStill) ? '' : stillAsset(pack);
  const packId = pack?.id ?? '';
  const revision = pack?.revision ?? '';
  useEffect(() => {
    if (!asset) {
      setStill('');
      return;
    }
    const abort = new AbortController();
    let url = '';
    void loadMedia(conversation, packId, asset, revision, abort.signal)
      .then((blob) => {
        if (abort.signal.aborted) return;
        url = URL.createObjectURL(blob);
        setStill(url);
      })
      .catch(() => {
        if (!abort.signal.aborted) setStill('');
      });
    return () => {
      abort.abort();
      setStill('');
      if (url) revokeLater(url);
    };
  }, [loadMedia, conversation, packId, asset, revision]);
  const resting = ['idle', 'completed'].includes(snapshot.activity ?? 'idle');
  const glancing = glance && !preview && resting;
  const shownSnapshot = useMemo(
    () =>
      glancing
        ? {
            ...snapshot,
            status: {
              ...snapshot.status,
              mood: 'curious',
              animation: 'glance',
            },
          }
        : snapshot,
    [glancing, snapshot],
  );
  const media = !pack
    ? 'fallback'
    : !pack.available
      ? 'unavailable'
      : orb
        ? 'orb'
        : living
          ? 'living'
          : still
            ? 'still'
            : 'fallback';
  // No blob: image starts loading while the page unloads (see media.ts).
  const shown = unloading ? '' : still;
  const image = (
    <img
      className="buddy-avatar"
      src={shown || glyph}
      alt=""
      aria-hidden="true"
      data-glyph={shown ? undefined : 'true'}
      onError={shown ? () => setStill('') : undefined}
    />
  );
  return (
    <span
      className="buddy-avatar-frame"
      data-state={snapshot.activity ?? 'idle'}
      data-buddy-mood={shownSnapshot.status.mood}
      data-buddy-animation={shownSnapshot.status.animation}
      data-proactive={glancing ? 'glance' : undefined}
      data-media={media}
      data-framing={framing}
      data-collapsed={snapshot.preferences.collapsed ? 'true' : 'false'}
      data-animation-intensity={snapshot.preferences.animation_intensity}
      data-preview={preview ? 'true' : 'false'}
      aria-hidden="true"
    >
      {orb ? (
        <BuddyOrb
          snapshot={shownSnapshot}
          framing={framing}
          preview={preview}
          handle={handle}
        />
      ) : living ? (
        <LivingBuddy
          conversation={conversation}
          pack={pack}
          snapshot={shownSnapshot}
          loadMedia={loadMedia}
          framing={framing}
          shadow={framing === 'head' ? 0 : 0.22}
          cursor={cursor}
          handle={handle}
          still={image}
          onStill={setLivingStill}
        />
      ) : (
        image
      )}
      {media === 'unavailable' && (
        <span className="buddy-media-note">Pack unavailable</span>
      )}
    </span>
  );
}
