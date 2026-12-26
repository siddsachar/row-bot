import { useEffect, useMemo, useRef, useState } from 'react';
import type { ClientController } from '../../../api/controller';
import type { ClientPlatform } from '../../../platform/types';
import { useGlobalBuddy } from '../use-global-buddy';
import { rememberBuddyMedia } from '../BuddyAvatar';
import { useReducedMotion } from '../media';
import { useLookAccent } from './accent';
import { ASKED, isStoryboard, storyboard } from './fake-driver';
import {
  displayOf,
  parseBox,
  parseBoxes,
  PILL,
  pillFrame,
  pillMost,
  pillSide,
  toLocal,
  type Motion,
} from './geometry';
import { Pill } from './Pill';
import { finished, type Box } from './scene';
import { Stage } from './Stage';
import { useScene, type SceneSource } from './use-scene';
import { usePillApproval, type PillApproval } from './use-pill-approval';

/**
 * The stage or pill window's page (`?surface=stage|pill&display=x,y,w,h`).
 * It reads the server's presence stream (or, in the browser suite, a
 * storyboard), says when it has drawn so the host shows the window, and
 * closes the stage once Row-Bot is done.
 */
type Props = {
  controller: ClientController;
  platform: ClientPlatform;
  surface: 'stage' | 'pill';
  params: URLSearchParams;
};

/** Done fades the stage (CSS), then the windows close. */
const CLOSE_AFTER_MS = 1200;

export default function Surface({
  controller,
  platform,
  surface,
  params,
}: Props) {
  const display = useMemo<Box>(
    () => parseBox(params.get('display')) ?? [0, 0, innerWidth, innerHeight],
    [params],
  );
  const displays = useMemo(() => {
    const listed = parseBoxes(params.get('displays'));
    return listed.length ? listed : [display];
  }, [params, display]);
  const source = useMemo<SceneSource>(() => {
    const name = params.get('storyboard');
    if (import.meta.env.VITE_ENABLE_FIXTURES === '1' && isStoryboard(name)) {
      const upTo = params.get('upTo');
      return {
        kind: 'storyboard',
        beats: storyboard(name, display),
        upTo: upTo === null ? undefined : Number(upTo),
      };
    }
    return { kind: 'live', controller, surface };
  }, [params, controller, surface, display]);
  const { scene, connected, dismiss, replay } = useScene(source);
  const reduced = useReducedMotion();
  const { snapshot, pack } = useGlobalBuddy(controller);
  const petOut = params.get('pet') === '1';
  const motion: Motion = snapshot?.preferences.animation_intensity ?? 'normal';
  const loadMedia = useMemo(
    () =>
      rememberBuddyMedia(
        controller,
        (_conversation, packId, asset, revision, signal) =>
          controller.globalBuddyMedia(packId, asset, revision, signal),
      ),
    [controller],
  );
  const accent = useLookAccent(pack, loadMedia);
  const [size, setSize] = useState({ width: innerWidth, height: innerHeight });
  useEffect(() => {
    const resized = () => setSize({ width: innerWidth, height: innerHeight });
    addEventListener('resize', resized);
    return () => removeEventListener('resize', resized);
  }, []);
  // Screen units per CSS pixel: the stage fills its display; the pill is a fixed size in CSS pixels.
  const ppu =
    surface === 'stage'
      ? display[2] / Math.max(1, size.width)
      : document.documentElement.dataset.platform === 'macos'
        ? 1
        : devicePixelRatio || 1;

  useEffect(() => {
    document.documentElement.dataset.surface = surface;
  }, [surface]);

  // Ready once the stream is open, so the window never shows before it can draw.
  const ready = useRef(false);
  useEffect(() => {
    if (!connected || ready.current) return;
    ready.current = true;
    void platform.buddyPet({ action: 'stage_ready' });
  }, [connected, platform]);

  // Done and nothing left to read: close the stage's windows.
  const over = surface === 'stage' && finished(scene);
  useEffect(() => {
    if (!over) return;
    const timer = window.setTimeout(
      () => void platform.buddyPet({ action: 'stage_done' }),
      CLOSE_AFTER_MS,
    );
    return () => window.clearTimeout(timer);
  }, [over, platform]);

  // The pill sits on the display Row-Bot works on; at the bottom when it would cover the spark, or what an
  // approval asks about. While it asks, it is as tall as the whole request.
  const target = scene.window ? displayOf(displays, scene.window) : null;
  const onDisplay = target ?? display;
  const [tall, setTall] = useState<number>(PILL.height);
  const side = pillSide(onDisplay, ppu, tall, {
    points: [scene.spark?.at, scene.ring].filter((at) => at != null),
    box: scene.ring && scene.spark ? scene.spark.box : null,
  });
  const placed = useRef('');
  useEffect(() => {
    if (surface !== 'pill' || !connected) return;
    const key = `${side}:${tall}:${onDisplay.join(',')}`;
    if (placed.current === key) return;
    // The first place is where the host opened it (top, its display).
    if (
      !placed.current &&
      side === 'top' &&
      tall === PILL.height &&
      onDisplay.join() === display.join()
    ) {
      placed.current = key;
      return;
    }
    placed.current = key;
    void platform.buddyPet({
      action: 'stage_pill',
      side,
      display: onDisplay,
      ...(tall > PILL.height ? { height: tall } : {}),
    });
  }, [surface, connected, side, tall, onDisplay, display, platform]);

  // The desktop pet hops clear of where Row-Bot is about to act (one window says so: the pill).
  const aim = surface === 'pill' && connected ? scene.spark : null;
  useEffect(() => {
    if (!aim) return;
    void platform.buddyPet({
      action: 'stage_target',
      x: aim.at.x,
      y: aim.at.y,
    });
  }, [aim?.since, platform]); // eslint-disable-line react-hooks/exhaustive-deps

  const [stopping, setStopping] = useState(false);
  useEffect(() => setStopping(false), [scene.conversationId]);
  const live = usePillApproval(
    controller,
    scene.conversationId,
    surface === 'pill' && source.kind === 'live' && scene.state === 'waiting',
  );
  // The browser suite's storyboard: the approval Row-Bot would read, answered nowhere.
  const approval: PillApproval | null =
    source.kind === 'storyboard' && scene.state === 'waiting'
      ? {
          words: 'Send from Outlook?',
          says: ASKED[params.get('storyboard') ?? ''] ?? '',
          cut: false,
          answers: { approve: 'Approve', reject: 'Deny' },
          busy: false,
          decide: () => undefined,
        }
      : live;

  if (surface === 'stage')
    return (
      <Stage
        scene={scene}
        display={display}
        ppu={ppu}
        motion={motion}
        reduced={reduced}
        buddy={
          // One Buddy on screen: with the desktop pet out, it does the pointing and the stage draws none.
          !petOut && snapshot && pack && snapshot.preferences.visible !== false
            ? { snapshot, pack, loadMedia }
            : null
        }
        accent={accent}
        onDismiss={dismiss}
        onReplay={() => {
          if (source.kind === 'storyboard') return replay();
          // Row-Bot brings the window forward and draws the marks where they belong now, or says why not.
          void controller
            .computerUseCommand(scene.conversationId, 'computer_use.show_again')
            .catch(() => undefined);
        }}
        onHits={(boxes) =>
          void platform.buddyPet({
            action: 'stage_hit',
            rects: boxes.map(([x, y, width, height]) => [
              display[0] + x * ppu,
              display[1] + y * ppu,
              width * ppu,
              height * ppu,
            ]),
          })
        }
      />
    );
  const frame = pillFrame(onDisplay, ppu, side, tall);
  // Relative to Buddy's head in the pill (6px in from its corner), for its gaze.
  const at = scene.spark ? toLocal(scene.spark.at, frame, ppu) : null;
  const spark = at ? { x: at.x - 6, y: at.y - 6 } : null;
  const conversation = scene.conversationId;
  return (
    <Pill
      scene={scene}
      buddy={snapshot && pack ? { snapshot, pack, loadMedia } : null}
      spark={spark}
      stopping={stopping}
      accent={accent}
      approval={approval}
      room={{ now: size.height, most: pillMost(onDisplay, ppu) }}
      side={side}
      onTall={setTall}
      onStop={
        conversation
          ? () => {
              setStopping(true);
              void controller
                .computerUseCommand(conversation, 'computer_use.stop')
                .catch(() => setStopping(false));
            }
          : null
      }
    />
  );
}
