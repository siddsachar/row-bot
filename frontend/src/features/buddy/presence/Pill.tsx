import { Square } from 'lucide-react';
import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { BuddyAvatar } from '../BuddyAvatar';
import type { LivingBuddyHandle } from '../living/LivingBuddy';
import type { BuddyMediaLoader } from '../media';
import type { BuddyPack, BuddySnapshot } from '../../shell/BuddyControls';
import { Button, IconButton } from '../../../ui/primitives';
import { useWholeText } from '../../../ui/use-whole-text';
import { PILL } from './geometry';
import type { Point, Scene } from './scene';
import type { PillApproval } from './use-pill-approval';
import './stage.css';

/**
 * Buddy's pill (WP5): in place of the Tk Stop bar while the stage is up.
 * Buddy, what Row-Bot is doing, Esc and Stop. While computer use waits for
 * the person's OK on a plain yes-or-no, Deny and Approve sit here too
 * (computer use sends no input meanwhile, so only the person presses them).
 * A request that says more than its question makes the pill grow to show all
 * of it, and it goes back once answered; only one that wouldn't fit in
 * `room.most` is left to Row-Bot, with Deny here. Approve is never beside
 * words that don't all show.
 * Its window takes clicks but never the keyboard, so the app Row-Bot works
 * in keeps its focus.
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
  /** The look's colour, or null for the app's accent. */
  accent: string | null;
  approval: PillApproval | null;
  /** The window's height now, and the most it may grow to (CSS pixels). */
  room: { now: number; most: number };
  side: 'top' | 'bottom';
  /** How tall the pill wants its window. */
  onTall: (height: number) => void;
};

/** How long after the grown pill came up a press on Approve doesn't count. */
const SETTLE_MS = 500;

const WORDS: Record<NonNullable<Scene['state']>, string> = {
  listening: 'Listening',
  thinking: 'Thinking',
  acting: 'Working',
  paused: 'Paused while you use the computer',
  waiting: 'Waiting for your OK in Row-Bot',
  done: 'Done',
};

export function Pill({
  scene,
  buddy,
  spark,
  onStop,
  stopping,
  accent,
  approval,
  room,
  side,
  onTall,
}: Props) {
  const handle = useRef<LivingBuddyHandle | null>(null);
  const since = scene.spark?.since;
  useEffect(() => {
    if (since !== undefined) handle.current?.trigger('point');
  }, [since]);
  const state = scene.state ?? 'acting';
  const asking = state === 'waiting' && approval !== null;
  const label = asking ? approval.words : scene.label || WORDS[state];
  const says = asking ? approval.says : '';
  const text = useWholeText(label);
  const request = useWholeText(says);
  // How tall the whole request is, measured on an unseen copy: the window grows to it before it is drawn.
  const [copy, setCopy] = useState<HTMLElement | null>(null);
  const [needs, setNeeds] = useState(0);
  useLayoutEffect(() => {
    const measure = () => setNeeds(copy ? Math.ceil(copy.offsetHeight) : 0);
    measure();
    const fonts = document.fonts as FontFaceSet | undefined;
    fonts?.addEventListener?.('loadingdone', measure);
    return () => fonts?.removeEventListener?.('loadingdone', measure);
  }, [copy, label, says]);
  const grows =
    Boolean(says) &&
    !approval?.cut &&
    !approval?.busy &&
    needs > 0 &&
    needs <= room.most;
  // A window's size in CSS pixels may round a pixel down.
  const open = grows && room.now >= needs - 1;
  const tall = grows ? needs : PILL.height;
  useLayoutEffect(() => onTall(tall), [onTall, tall]);
  // It comes up over whatever the person may be clicking: a press in its first moment isn't an answer.
  const opened = useRef(0);
  useLayoutEffect(() => {
    if (open) opened.current = performance.now();
  }, [open]);
  const answerable =
    asking &&
    !approval.cut &&
    text.whole &&
    (says ? open && request.whole : true);
  const approve = () => {
    if (!approval || !text.check() || (says && !request.check())) return;
    if (says && performance.now() - opened.current < SETTLE_MS) return;
    approval.decide('approve');
  };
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
  const buttons = asking && !(says && approval.busy) && (
    <div className="pill-answer">
      <Button
        className="pill-answer-button"
        variant="secondary"
        disabled={approval.busy}
        onClick={() => approval.decide('reject')}
      >
        {approval.answers.reject}
      </Button>
      {(answerable || !says) && (
        // Unseen, it keeps its place: without it the question would have
        // room, show whole, and be cut again the moment it came back.
        <Button
          className="pill-answer-button"
          variant="primary"
          style={{ visibility: answerable ? undefined : 'hidden' }}
          disabled={approval.busy}
          onClick={approve}
        >
          {approval.answers.approve}
        </Button>
      )}
    </div>
  );
  return (
    <>
      {says && (
        <div
          ref={setCopy}
          className="buddy-pill pill-copy"
          data-open=""
          aria-hidden="true"
        >
          <div className="pill-buddy" />
          <div className="pill-text">
            <span className="pill-label">
              <span className="pill-dot" />
              <span>{label}</span>
            </span>
          </div>
          <span className="pill-stop" />
          <p className="pill-says">{says}</p>
          <div className="pill-answer" />
        </div>
      )}
      <div
        className="buddy-pill"
        data-state={state}
        data-open={open ? '' : undefined}
        data-side={side}
        role="status"
        aria-live="polite"
        style={
          accent ? ({ '--look-accent': accent } as CSSProperties) : undefined
        }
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
            <span ref={text.ref}>{label}</span>
          </span>
          {open ? null : asking && !answerable && !approval.busy ? (
            <span className="pill-app pill-read">
              Read it in Row-Bot to approve
            </span>
          ) : (
            scene.app &&
            state !== 'done' && <span className="pill-app">{scene.app}</span>
          )}
        </div>
        {open && (
          <p ref={request.ref} className="pill-says">
            {says}
          </p>
        )}
        {buttons}
        {onStop && state !== 'done' && (
          <>
            {!asking && (
              <kbd className="pill-key" aria-hidden="true">
                Esc
              </kbd>
            )}
            <IconButton
              label="Stop"
              hint="Stop Row-Bot (Esc)"
              variant="danger"
              className="pill-stop"
              disabled={stopping}
              onClick={onStop}
            >
              <Square size={14} fill="currentColor" aria-hidden="true" />
            </IconButton>
          </>
        )}
      </div>
    </>
  );
}
