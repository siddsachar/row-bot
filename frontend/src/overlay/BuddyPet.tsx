import {
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type PointerEvent,
  type ReactNode,
  type Ref,
} from 'react';
import { EyeOff, PanelLeft, SquareArrowOutUpRight } from 'lucide-react';
import type { ClientPlatform } from '../platform';
import type { BuddyPetState } from '../platform/types';
import {
  BuddyAvatar,
  type BuddyMediaLoader,
} from '../features/buddy/BuddyAvatar';
import type { LivingBuddyHandle } from '../features/buddy/living/LivingBuddy';
import { useReducedMotion } from '../features/buddy/media';
import type { BuddyPack, BuddySnapshot } from '../features/shell/BuddyControls';

const STATE_EVERY_MS = 80;
const MASK_EVERY_MS = 250;
const DRAG_SLOP = 4;
/** Every cell set: the whole box takes clicks until Buddy's silhouette is read. */
const FULL_MASK = btoa(String.fromCharCode(...new Uint8Array(72).fill(255)));

/** How long the bubble or menu takes to leave (overlay.css has the same time). */
const LEAVE_MS = 200;

const rect = (
  element: Element | null,
): [number, number, number, number] | null => {
  if (!element) return null;
  const box = element.getBoundingClientRect();
  return box.width && box.height
    ? [
        Math.round(box.left),
        Math.round(box.top),
        Math.ceil(box.width),
        Math.ceil(box.height),
      ]
    : null;
};

/** Something beside Buddy that eases in and out: its last content stays while it leaves. */
function Beside({
  as: Tag = 'section',
  shown,
  children,
  ...rest
}: {
  as?: 'section' | 'nav';
  ref: Ref<HTMLElement>;
  className: string;
  'aria-label': string;
  'data-side': BuddyPetState['side'];
  'data-variant'?: string;
  shown: boolean;
  children: ReactNode;
}) {
  const reduced = useReducedMotion();
  const [present, setPresent] = useState(shown);
  const [content, setContent] = useState(children);
  if (shown && !present) setPresent(true);
  if (shown && content !== children) setContent(children);
  useEffect(() => {
    if (shown) return;
    const timer = window.setTimeout(() => setPresent(false), LEAVE_MS);
    return () => window.clearTimeout(timer);
  }, [shown]);
  if (!shown && (!present || reduced)) return null;
  return (
    <Tag {...rest} data-leaving={shown ? undefined : 'true'} inert={!shown}>
      {shown ? children : content}
    </Tag>
  );
}

/**
 * The desktop pet (D5–D9): Buddy alone on the desktop, its bubble (the card's
 * content) beside it on the side with room, a small menu on right-click.
 * Buddy stands at the bottom centre of a window that never changes size
 * (overlay.css), so nothing that opens moves it or waits for the host. The
 * host learns whether something is open and which pixels take clicks; the page
 * reads the side with room, where the cursor is (Buddy's gaze) and when Buddy
 * lands.
 */
export function BuddyPet({
  platform,
  pack,
  snapshot,
  loadMedia,
  open,
  onOpenChange,
  onOpenMain,
  onDock,
  onHide,
  glance = false,
  moment,
  children,
}: {
  platform: ClientPlatform;
  pack: BuddyPack | null;
  snapshot: BuddySnapshot | null;
  loadMedia: BuddyMediaLoader;
  open: boolean;
  onOpenChange(open: boolean): void;
  onOpenMain(): void;
  onDock(): void;
  onHide(): void;
  /** Proactive: something waits for the person (Buddy's glance). */
  glance?: boolean;
  /**
   * Proactive: a moment Buddy delivers, in its own smaller bubble. It never
   * takes over the chat bubble: while that is open, Buddy only glances.
   */
  moment?: ReactNode;
  /** The bubble's content: the Buddy card. */
  children: ReactNode;
}) {
  const handle = useRef<LivingBuddyHandle | null>(null);
  const pet = useRef<HTMLDivElement>(null);
  const bubble = useRef<HTMLElement>(null);
  const momentBubble = useRef<HTMLElement>(null);
  const showMoment = !open && Boolean(moment);
  const menu = useRef<HTMLElement>(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [side, setSide] = useState<BuddyPetState['side']>('right');
  const [cursor, setCursor] = useState<BuddyPetState['cursor']>(null);
  const expanded = open || menuOpen || showMoment;

  // Buddy stays on its window while something is open, and the side it opens on is settled.
  useEffect(() => {
    let active = true;
    void platform.buddyPet({ action: 'layout', expanded }).then((result) => {
      if (active && expanded && result.status === 'ok' && result.value.side)
        setSide(result.value.side);
    });
    return () => {
      active = false;
    };
  }, [platform, expanded]);

  // Where the cursor is (Buddy's gaze), whether Buddy just landed, and the side with room now, known
  // before anything opens there. One that is still leaving keeps its side.
  const closedAt = useRef(0);
  useEffect(() => {
    if (!expanded) closedAt.current = performance.now();
  }, [expanded]);
  const landed = useRef<number | null>(null);
  const read = useEffectEvent(async () => {
    const result = await platform.buddyPet({ action: 'state' });
    if (result.status !== 'ok') return;
    const value = result.value;
    setCursor(value.cursor ?? null);
    if (
      value.side &&
      !expanded &&
      performance.now() - closedAt.current > LEAVE_MS
    )
      setSide(value.side);
    if (typeof value.landed === 'number') {
      if (landed.current !== null && value.landed > landed.current)
        handle.current?.trigger('land');
      landed.current = value.landed;
    }
  });
  useEffect(() => {
    const timer = window.setInterval(() => void read(), STATE_EVERY_MS);
    return () => window.clearInterval(timer);
  }, []);

  // Which pixels take clicks: Buddy's silhouette, the open bubble, the menu.
  const lastMask = useRef('');
  const sendMask = useEffectEvent(() => {
    const box = rect(pet.current);
    if (!box) return;
    handle.current?.requestMask();
    const payload = {
      action: 'hit' as const,
      pet: box,
      cells: handle.current?.mask() ?? FULL_MASK,
      bubble: open
        ? rect(bubble.current)
        : showMoment
          ? rect(momentBubble.current)
          : null,
      menu: menuOpen ? rect(menu.current) : null,
    };
    const key = JSON.stringify(payload);
    if (key === lastMask.current) return;
    lastMask.current = key;
    void platform.buddyPet(payload).then((result) => {
      // Buddy takes no click until the host has it: again at the next look.
      if (result.status !== 'ok' && lastMask.current === key)
        lastMask.current = '';
    });
  });
  useEffect(() => {
    const timer = window.setInterval(sendMask, MASK_EVERY_MS);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    sendMask();
  }, [open, showMoment, menuOpen, side]);

  // Esc tucks the bubble and menu away.
  useEffect(() => {
    if (!expanded) return;
    const key = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setMenuOpen(false);
      onOpenChange(false);
    };
    window.addEventListener('keydown', key);
    return () => window.removeEventListener('keydown', key);
  }, [expanded, onOpenChange]);

  // A press on Buddy is a click (the bubble) or a drag (Buddy moves, then lands).
  const press = useRef<{
    pointer: number;
    offsetX: number;
    offsetY: number;
    startX: number;
    startY: number;
    dragging: boolean;
    /** The host keeps the window under the cursor (null: it hasn't said yet). */
    carried: boolean | null;
    frame: number;
    x: number;
    y: number;
  } | null>(null);
  function down(event: PointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return;
    press.current = {
      pointer: event.pointerId,
      offsetX: event.clientX,
      offsetY: event.clientY,
      startX: event.screenX,
      startY: event.screenY,
      dragging: false,
      carried: null,
      frame: 0,
      x: 0,
      y: 0,
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }
  function moveTo(current: NonNullable<typeof press.current>) {
    if (current.carried)
      void platform.buddyPet({ action: 'drag', phase: 'move' });
    else if (current.carried === false)
      platform.moveWindow(current.x, current.y);
  }
  function move(event: PointerEvent<HTMLDivElement>) {
    const current = press.current;
    if (!current || current.pointer !== event.pointerId) return;
    if (
      !current.dragging &&
      Math.hypot(
        event.screenX - current.startX,
        event.screenY - current.startY,
      ) < DRAG_SLOP
    )
      return;
    if (!current.dragging) {
      current.dragging = true;
      setMenuOpen(false);
      void platform
        .buddyPet({ action: 'drag', phase: 'start' })
        .then((result) => {
          current.carried = result.status === 'ok' && !!result.value.accepted;
          if (press.current === current) moveTo(current);
        });
    }
    current.x = event.screenX - current.offsetX;
    current.y = event.screenY - current.offsetY;
    if (current.frame) return;
    current.frame = requestAnimationFrame(() => {
      current.frame = 0;
      moveTo(current);
    });
  }
  function up(event: PointerEvent<HTMLDivElement>) {
    const current = press.current;
    if (!current || current.pointer !== event.pointerId) return;
    press.current = null;
    if (current.frame) {
      cancelAnimationFrame(current.frame);
      moveTo(current);
    }
    if (current.dragging) {
      void platform.buddyPet({ action: 'drag', phase: 'end' });
      return;
    }
    setMenuOpen(false);
    onOpenChange(!open);
  }

  return (
    <main
      className="buddy-overlay buddy-pet-window"
      aria-label="Buddy"
      data-mode="pet"
      data-side={side}
      data-open={open ? 'true' : 'false'}
    >
      <div
        ref={pet}
        className="buddy-pet"
        role="button"
        tabIndex={0}
        aria-label={open ? 'Hide Buddy’s bubble' : 'Show Buddy’s bubble'}
        aria-expanded={open}
        onPointerDown={down}
        onPointerMove={move}
        onPointerUp={up}
        onPointerCancel={up}
        onKeyDown={(event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            onOpenChange(!open);
          }
        }}
        onContextMenu={(event) => {
          event.preventDefault();
          setMenuOpen(true);
        }}
      >
        {snapshot && (
          <BuddyAvatar
            conversation={null}
            pack={pack}
            snapshot={snapshot}
            loadMedia={loadMedia}
            framing="pet"
            cursor={cursor}
            handle={handle}
            glance={glance}
          />
        )}
      </div>
      <Beside
        ref={momentBubble}
        className="buddy-bubble"
        data-variant="moment"
        aria-label="Something for you"
        data-side={side}
        shown={showMoment}
      >
        {moment}
      </Beside>
      <Beside
        ref={bubble}
        className="buddy-bubble"
        aria-label="Buddy’s bubble"
        data-side={side}
        shown={open}
      >
        {children}
      </Beside>
      <Beside
        as="nav"
        ref={menu}
        className="buddy-pet-menu"
        aria-label="Buddy menu"
        data-side={side}
        shown={menuOpen}
      >
        {(
          [
            ['Open Row-Bot', SquareArrowOutUpRight, onOpenMain],
            ['Dock Buddy', PanelLeft, onDock],
            ['Hide Buddy', EyeOff, onHide],
          ] as const
        ).map(([label, Icon, action]) => (
          <button
            key={label}
            type="button"
            onClick={() => {
              setMenuOpen(false);
              action();
            }}
          >
            <Icon size={14} aria-hidden />
            {label}
          </button>
        ))}
      </Beside>
    </main>
  );
}
