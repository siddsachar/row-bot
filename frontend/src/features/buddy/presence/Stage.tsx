import { Check, RotateCcw, X } from 'lucide-react';
import {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
} from 'react';
import { BuddyAvatar } from '../BuddyAvatar';
import type { LivingBuddyHandle } from '../living/LivingBuddy';
import type { BuddyMediaLoader } from '../media';
import type { BuddyPack, BuddySnapshot } from '../../shell/BuddyControls';
import {
  arc,
  beside,
  boxToLocal,
  centre,
  glideMs,
  layout,
  toLocal,
  type Motion,
  type Want,
} from './geometry';
import { steps, type Box, type Mark, type Point, type Scene } from './scene';
import './stage.css';

/**
 * Buddy's stage on one display (WP2–WP4): Buddy itself, in the chosen look,
 * perched beside where Row-Bot is about to act and saying it ("Clicking
 * "D14""); the spark in the look's colour that glides there first; the ring
 * on its target; the words about to be typed; notes; teach mode's numbered
 * steps; and cards beside the window. Nothing here takes the pointer while
 * Row-Bot works. Once it is done, a card's Dismiss and teach mode's Show
 * again do (the host lets clicks through everywhere else).
 */
export type StageBuddy = {
  snapshot: BuddySnapshot;
  pack: BuddyPack;
  loadMedia: BuddyMediaLoader;
};

type Props = {
  scene: Scene;
  /** This window's display (screen units) and screen units per CSS pixel. */
  display: Box;
  ppu: number;
  motion: Motion;
  reduced: boolean;
  buddy: StageBuddy | null;
  /** The look's colour, or null for the app's accent. */
  accent: string | null;
  onDismiss: (id: number) => void;
  onReplay: () => void;
  /** The boxes (CSS pixels) of the stage's buttons, once Row-Bot is done. */
  onHits: (boxes: Box[]) => void;
};

/** Buddy on the stage: its box, and the bubble above it. */
const BUDDY = { size: 96, width: 256, height: 160 } as const;
/** How long Buddy takes to follow the spark to a new perch (ms). */
const FOLLOW_MS: Record<Motion, number> = {
  quiet: 640,
  normal: 460,
  expressive: 320,
};
/** Teach mode's steps one after another when shown again (ms). */
const STEP_MS = 900;
const TRAIL = 6;

const inflate = (value: Box, by: number): Box => [
  value[0] - by,
  value[1] - by,
  value[2] + by * 2,
  value[3] + by * 2,
];
const around = (points: number[][]): Box => {
  const xs = points.map(([x]) => x);
  const ys = points.map(([, y]) => y);
  const left = Math.min(...xs);
  const top = Math.min(...ys);
  return [left, top, Math.max(...xs) - left, Math.max(...ys) - top];
};
const onArea = (value: Box, area: Box) =>
  value[0] + value[2] > area[0] &&
  value[1] + value[3] > area[1] &&
  value[0] < area[0] + area[2] &&
  value[1] < area[1] + area[3];
/** Rough widths for laying words out before they are drawn. */
const chipWidth = (text: string, extra = 0) =>
  Math.min(300, 30 + text.length * 7.2 + extra);

/** The spark's place now, and where it just was (its trail): it glides from its last target to the new one. */
function useSpark(target: Point | null, motion: Motion, reduced: boolean) {
  const [shown, setShown] = useState<Point | null>(target);
  const [trail, setTrail] = useState<Point[]>([]);
  const last = useRef<Point | null>(target);
  useEffect(() => {
    if (!target) {
      last.current = null;
      setShown(null);
      setTrail([]);
      return;
    }
    const from = last.current;
    last.current = target;
    const distance = from
      ? Math.hypot(target.x - from.x, target.y - from.y)
      : 0;
    const duration = distance >= 1 ? glideMs(distance, motion, reduced) : 0;
    if (!from || duration === 0) {
      setShown(target);
      setTrail([]);
      return;
    }
    const start = performance.now();
    const behind: Point[] = [];
    let frame = 0;
    const tick = (now: number) => {
      const t = (now - start) / duration;
      const at = t >= 1 ? target : arc(from, target, t);
      setShown(at);
      if (t < 1) {
        behind.push(at);
        if (behind.length > TRAIL) behind.shift();
        setTrail([...behind]);
        frame = requestAnimationFrame(tick);
      } else setTrail([]);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target, motion, reduced]);
  return { shown, trail };
}

/** Which teach step Buddy is on: the newest, or one after another when the person asks to see them again. */
function useStep(count: number, replayAt: number | null) {
  const [step, setStep] = useState(count);
  useEffect(() => setStep(count), [count]);
  useEffect(() => {
    if (replayAt === null || count < 2) return;
    setStep(1);
    let next = 1;
    const timer = window.setInterval(() => {
      next += 1;
      setStep(next);
      if (next >= count) window.clearInterval(timer);
    }, STEP_MS);
    return () => window.clearInterval(timer);
  }, [replayAt, count]);
  return step;
}

/** A marker circle drawn by hand: one stroke round the control that overshoots where it began. */
function markerEllipse(x: number, y: number, width: number, height: number) {
  const cx = x + width / 2;
  const cy = y + height / 2;
  const rx = width / 2 + 10;
  const ry = height / 2 + 9;
  const points: string[] = [];
  const start = (200 * Math.PI) / 180;
  const sweep = (385 * Math.PI) / 180;
  for (let i = 0; i <= 48; i += 1) {
    const u = i / 48;
    const angle = start + sweep * u;
    const grow = 1 + 0.07 * u;
    points.push(
      `${i ? 'L' : 'M'}${(cx + Math.cos(angle) * rx * grow).toFixed(1)},${(
        cy +
        Math.sin(angle) * ry * grow
      ).toFixed(1)}`,
    );
  }
  return points.join(' ');
}

/** A marker arrow: the shaft stops short of both ends; the head is two strokes. */
function markerArrow(points: Point[]) {
  const [tail, head] = [points[0], points[points.length - 1]];
  const length = Math.hypot(head.x - tail.x, head.y - tail.y) || 1;
  const ux = (head.x - tail.x) / length;
  const uy = (head.y - tail.y) / length;
  const from = { x: tail.x + ux * 6, y: tail.y + uy * 6 };
  const to = { x: head.x - ux * 4, y: head.y - uy * 4 };
  const wing = (turn: number) => {
    const cos = Math.cos(turn);
    const sin = Math.sin(turn);
    return {
      x: to.x - (ux * cos - uy * sin) * 16,
      y: to.y - (ux * sin + uy * cos) * 16,
    };
  };
  const [a, b] = [wing(0.5), wing(-0.5)];
  return {
    shaft: [from, ...points.slice(1, -1), to]
      .map((p, i) => `${i ? 'L' : 'M'}${p.x.toFixed(1)},${p.y.toFixed(1)}`)
      .join(' '),
    head: `M${a.x.toFixed(1)},${a.y.toFixed(1)} L${to.x.toFixed(1)},${to.y.toFixed(1)} L${b.x.toFixed(1)},${b.y.toFixed(1)}`,
  };
}

function TeachMark({
  mark,
  local,
  delay,
}: {
  mark: Mark;
  local: (b: Box) => Box;
  delay: number;
}) {
  const event = mark.event;
  const style = { '--delay': `${delay}ms` } as CSSProperties;
  if (event.shape === 'arrow' && event.points && event.points.length >= 2) {
    const points = event.points.map(([x, y]) => {
      const [px, py] = local([x, y, 0, 0]);
      return { x: px, y: py };
    });
    const { shaft, head } = markerArrow(points);
    return (
      <g className="stage-mark-group" style={style}>
        <path className="stage-mark-under" d={shaft} />
        <path className="stage-mark stage-arrow" d={shaft} pathLength={1} />
        <path className="stage-mark stage-arrow-head" d={head} />
      </g>
    );
  }
  if (!event.rect || event.rect.length !== 4) return null;
  const [x, y, width, height] = local(event.rect as Box);
  if (event.shape === 'circle') {
    const d = markerEllipse(x, y, width, height);
    return (
      <g className="stage-mark-group" style={style}>
        <path className="stage-mark-under" d={d} />
        <path className="stage-mark stage-circle" d={d} pathLength={1} />
      </g>
    );
  }
  if (event.shape === 'box') {
    const [bx, by, bw, bh] = inflate([x, y, width, height], 6);
    const r = 10;
    const d = `M${bx + r},${by} H${bx + bw - r} Q${bx + bw},${by} ${bx + bw},${by + r} V${by + bh - r} Q${bx + bw},${by + bh} ${bx + bw - r},${by + bh} H${bx + r} Q${bx},${by + bh} ${bx},${by + bh - r} V${by + r} Q${bx},${by} ${bx + r},${by} Z`;
    return (
      <g className="stage-mark-group" style={style}>
        <path className="stage-mark-under" d={d} />
        <path className="stage-mark stage-box" d={d} pathLength={1} />
      </g>
    );
  }
  return null;
}

export function Stage({
  scene,
  display,
  ppu,
  motion,
  reduced,
  buddy,
  accent,
  onDismiss,
  onReplay,
  onHits,
}: Props) {
  const local = (value: Box) => boxToLocal(value, display, ppu);
  const area: Box = [8, 8, display[2] / ppu - 16, display[3] / ppu - 16];
  const done = scene.state === 'done';
  // One object per place, so a re-render never restarts the glide.
  const sparkX = scene.spark?.at.x;
  const sparkY = scene.spark?.at.y;
  const boxX = scene.spark?.box?.[0];
  const boxY = scene.spark?.box?.[1];
  // On a control the spark lands on its ring's corner, so what the control says stays readable.
  const target = useMemo(() => {
    if (sparkX === undefined || sparkY === undefined) return null;
    if (boxX === undefined || boxY === undefined)
      return toLocal({ x: sparkX, y: sparkY }, display, ppu);
    const corner = toLocal({ x: boxX, y: boxY }, display, ppu);
    return { x: corner.x - 4, y: corner.y - 4 };
  }, [sparkX, sparkY, boxX, boxY, display, ppu]);
  const { shown: spark, trail } = useSpark(target, motion, reduced);
  const landed = Boolean(
    spark && target && spark.x === target.x && spark.y === target.y,
  );
  const windowBox = scene.window ? local(scene.window) : null;
  const ring = scene.ring ? toLocal(scene.ring, display, ppu) : null;
  const targetBox: Box | null =
    scene.spark && target
      ? scene.spark.box
        ? local(scene.spark.box)
        : [target.x - 6, target.y - 6, 12, 12]
      : null;
  // Where the app shows something: notes, the ghost and Buddy find empty space first.
  const busy = scene.busy.map(local);
  // Waiting on the control Row-Bot was about to use: the amber ring goes round it, not over its words.
  const ringBox: Box | null =
    ring &&
    scene.spark?.box &&
    targetBox &&
    ring.x >= targetBox[0] &&
    ring.x <= targetBox[0] + targetBox[2] &&
    ring.y >= targetBox[1] &&
    ring.y <= targetBox[1] + targetBox[3]
      ? inflate(targetBox, 8)
      : null;
  const ghost = scene.ghost;
  const ghostNear: Box | null = ghost
    ? ghost.box
      ? local(ghost.box)
      : ghost.at
        ? (() => {
            const at = toLocal(ghost.at, display, ppu);
            return [at.x - 4, at.y - 4, 8, 8] as Box;
          })()
        : windowBox
    : null;

  // Teach mode: its marks, numbered, and the step Buddy is on.
  const taught = scene.marks.filter((item) => item.kind === 'annotate');
  // Their window changed: nothing is drawn until the person asks to see them again.
  const annotations = scene.lapsed === null ? taught : [];
  const numbered = steps(taught);
  const stepCount = numbered.size
    ? Math.max(...[...numbered.values()].map((item) => item.step))
    : 0;
  const step = useStep(stepCount, scene.replayAt);
  const shapeBox = (item: Mark): Box | null =>
    item.event.points && item.event.points.length >= 2
      ? inflate(local(around(item.event.points)), 10)
      : item.event.rect && item.event.rect.length === 4
        ? inflate(local(item.event.rect as Box), 14)
        : null;
  const stepMark = annotations.find(
    (item) => numbered.get(item.id)?.step === step && item.event.text,
  );

  // Cards beside the window they come from, a header naming it.
  const cards = scene.marks.filter((item) => item.kind === 'card');
  const cardsSize = { width: 300, height: 44 + cards.length * 98 };
  const cardsNear =
    windowBox ??
    (cards.length && cards[0].event.rect
      ? local(cards[0].event.rect as Box)
      : null);
  const cardsAt =
    cards.length && cardsNear ? beside(cardsNear, cardsSize, area, 18) : null;

  // What Buddy says, and where it perches: beside the spark's target, else the step, the cards or the window.
  const replaying = scene.replayAt !== null && step < stepCount;
  const words: { text: string; done: boolean; step?: number } | null =
    scene.state === 'waiting'
      ? { text: 'Waiting for your OK', done: false }
      : scene.state === 'paused'
        ? { text: 'Paused while you use the computer', done: false }
        : ghost
          ? null
          : scene.spark?.why
            ? { text: scene.spark.why, done: scene.spark.done }
            : stepMark
              ? {
                  text: stepMark.event.text ?? '',
                  done: false,
                  step: numbered.get(stepMark.id)!.step,
                }
              : done && scene.lapsed
                ? { text: scene.lapsed, done: false }
                : done && !cards.length
                  ? { text: scene.label || 'Done', done: !scene.label }
                  : null;
  const anchor: Box | null =
    (scene.spark && !done ? targetBox : null) ??
    (stepMark ? shapeBox(stepMark) : null) ??
    (cardsAt
      ? [cardsAt.x, cardsAt.y, cardsSize.width, cardsSize.height]
      : null) ??
    windowBox;
  const showBuddy = Boolean(buddy && anchor && onArea(anchor, area));

  // Everything laid out at once: nothing covers the target, a mark, the ghost or another note.
  const blocked: Box[] = [
    ...(targetBox ? [inflate(targetBox, 6)] : []),
    ...(ring ? [ringBox ?? ([ring.x - 28, ring.y - 28, 56, 56] as Box)] : []),
    ...annotations.map(shapeBox).filter((item): item is Box => item !== null),
    ...(cardsAt
      ? [[cardsAt.x, cardsAt.y, cardsSize.width, cardsSize.height] as Box]
      : []),
  ];
  const ghostText = ghost?.text ?? '';
  const wants: Want[] = [];
  if (ghost && ghostNear)
    wants.push({
      size: { width: Math.min(460, 44 + ghostText.length * 13.5), height: 52 },
      near: ghostNear,
      gap: 14,
    });
  // Buddy perches off a corner, clear of the controls in the same row or column as the one it is about.
  if (showBuddy)
    wants.push({
      size: { width: BUDDY.width, height: BUDDY.height },
      near: anchor!,
      gap: 18,
      corner: true,
    });
  // Buddy says the step it is on beside that mark: its own label would only repeat it.
  const narrated =
    showBuddy && stepMark && words?.step === step ? stepMark.id : null;
  const notes = scene.marks.filter(
    (item) =>
      item.kind === 'caption' ||
      (item.kind === 'annotate' &&
        scene.lapsed === null &&
        Boolean(item.event.text) &&
        item.id !== narrated),
  );
  for (const item of notes) {
    const tail = item.event.points?.[0];
    const near = item.event.rect
      ? local(item.event.rect as Box)
      : tail
        ? local([tail[0] - 4, tail[1] - 4, 8, 8])
        : windowBox;
    wants.push({
      size: {
        width: chipWidth(
          item.event.text ?? '',
          item.kind === 'annotate' ? 28 : 15,
        ),
        height: 32,
      },
      near: near ?? area,
      gap: item.kind === 'annotate' ? 16 : 12,
      // Another step's words only where nothing is: else its badge says which it is, and Buddy says it in turn.
      optional:
        item.kind === 'annotate' &&
        showBuddy &&
        numbered.get(item.id)?.step !== step,
    });
  }
  // With no Buddy of its own on this display (the desktop pet is out, or Buddy is hidden),
  // "Show again" sits beside the first step instead of in Buddy's bubble; with the marks gone, by the window.
  const firstStep = annotations.find((item) => numbered.get(item.id)?.first);
  const replayNear =
    done && stepCount > 0 && !replaying && !showBuddy
      ? firstStep
        ? shapeBox(firstStep)
        : windowBox && onArea(windowBox, area)
          ? windowBox
          : null
      : null;
  const replayWords = scene.lapsed ?? '';
  if (replayNear)
    wants.push({
      size: replayWords
        ? { width: 256, height: 96 }
        : { width: 128, height: 30 },
      near: replayNear,
      gap: 12,
    });
  const placed = layout(wants, area, blocked, busy);
  let index = 0;
  const ghostAt = ghost && ghostNear ? placed[index++] : null;
  const buddyAt = showBuddy ? placed[index++] : null;
  const noteAt = notes.map(() => placed[index++]);
  const replayAt = replayNear ? placed[index++] : null;
  // A step whose words are not drawn beside it shows its number on the mark.
  const badged = new Set<number>();
  const badges = annotations.flatMap((item) => {
    const number = numbered.get(item.id);
    // One badge a step, on its first mark (a step may be an arrow and the box it points at).
    if (!number || badged.has(number.step)) return [];
    badged.add(number.step);
    const position = notes.indexOf(item);
    if (position >= 0 && noteAt[position]) return [];
    const tail = item.event.points?.[0];
    const at = tail
      ? toLocal({ x: tail[0], y: tail[1] }, display, ppu)
      : (() => {
          const shape = shapeBox(item);
          return shape ? { x: shape[0] + 4, y: shape[1] + 4 } : null;
        })();
    return at ? [{ id: item.id, step: number.step, at }] : [];
  });
  // Cards: each numbered with its message; the line to it only while the card is pointed at.
  const [pointed, setPointed] = useState<number | null>(null);

  // Buddy faces what it is about, from the side of its box nearest it.
  const facing = anchor ? centre(anchor) : null;
  const avatarLeft =
    buddyAt && facing && facing.x < buddyAt[0] + buddyAt[2] / 2
      ? buddyAt[0]
      : buddyAt
        ? buddyAt[0] + buddyAt[2] - BUDDY.size
        : 0;
  const avatarTop = buddyAt ? buddyAt[1] + buddyAt[3] - BUDDY.size : 0;
  const look = spark ?? facing;
  const handle = useRef<LivingBuddyHandle | null>(null);
  const since = scene.spark?.since;
  useEffect(() => {
    if (since !== undefined || step > 0) handle.current?.trigger('point');
  }, [since, step]);
  const activity =
    scene.state === 'acting'
      ? ('tool' as const)
      : scene.state === 'waiting'
        ? ('approval' as const)
        : scene.state === 'thinking'
          ? ('thinking' as const)
          : done
            ? ('completed' as const)
            : ('idle' as const);

  // The stage's buttons once Row-Bot is done: the host lets them take clicks.
  const root = useRef<HTMLDivElement | null>(null);
  const hits = useRef('[]');
  useLayoutEffect(() => {
    const boxes: Box[] = done
      ? [
          ...(root.current?.querySelectorAll<HTMLElement>('.stage-hit') ?? []),
        ].map((element) => {
          const rect = element.getBoundingClientRect();
          return [rect.x, rect.y, rect.width, rect.height];
        })
      : [];
    const key = JSON.stringify(boxes);
    if (key === hits.current) return;
    hits.current = key;
    onHits(boxes);
  });

  const style = {
    '--look-accent': accent ?? undefined,
    '--follow-ms': `${FOLLOW_MS[motion]}ms`,
  } as CSSProperties;

  return (
    <div
      ref={root}
      className="buddy-stage"
      data-state={scene.state ?? 'idle'}
      data-reduced={reduced || undefined}
      style={style}
    >
      <svg className="stage-layer" width="100%" height="100%" aria-hidden>
        {windowBox && !done && (
          <rect
            className="stage-window"
            x={windowBox[0] - 3}
            y={windowBox[1] - 3}
            width={windowBox[2] + 6}
            height={windowBox[3] + 6}
            rx={12}
          />
        )}
        {scene.spark?.box && landed && !done && !ringBox && (
          <rect
            key={`ring-${scene.spark.since}`}
            className="stage-target"
            data-done={scene.spark.done || undefined}
            {...(() => {
              const [x, y, width, height] = inflate(local(scene.spark.box), 4);
              return { x, y, width, height };
            })()}
            rx={6}
          />
        )}
        {annotations.map((item) => (
          <TeachMark
            key={`${item.id}-${scene.replayAt ?? 0}`}
            mark={item}
            local={local}
            delay={
              scene.replayAt !== null
                ? ((numbered.get(item.id)?.step ?? 1) - 1) * STEP_MS
                : 0
            }
          />
        ))}
        {scene.marks
          .filter(
            (item) => item.kind === 'carry' && item.event.points?.length === 2,
          )
          .map((item) => {
            const [[ax, ay], [bx, by]] = item.event.points!;
            const from = toLocal({ x: ax, y: ay }, display, ppu);
            const to = toLocal({ x: bx, y: by }, display, ppu);
            const middle = arc(from, to, 0.5);
            return (
              <path
                key={item.id}
                className="stage-carry"
                d={`M${from.x},${from.y} Q${2 * middle.x - (from.x + to.x) / 2},${
                  2 * middle.y - (from.y + to.y) / 2
                } ${to.x},${to.y}`}
              />
            );
          })}
        {cardsAt &&
          cards.map((item, position) => {
            const source = item.event.rect
              ? local(item.event.rect as Box)
              : null;
            if (
              !source ||
              (windowBox &&
                source.every((v, i) => Math.abs(v - windowBox[i]) < 1))
            )
              return null;
            const y = cardsAt.y + 44 + position * 98 + 44;
            const leftSide = cardsAt.x > source[0];
            const from = { x: leftSide ? cardsAt.x : cardsAt.x + 300, y };
            const to = {
              x: leftSide ? source[0] + source[2] : source[0],
              y: Math.min(
                Math.max(y, source[1] + 6),
                source[1] + source[3] - 6,
              ),
            };
            return (
              <g key={`link-${item.id}`} className="stage-link">
                <rect
                  className="stage-source"
                  data-pointed={pointed === item.id || undefined}
                  x={source[0]}
                  y={source[1]}
                  width={source[2]}
                  height={source[3]}
                  rx={6}
                />
                {pointed === item.id && (
                  <>
                    <path
                      d={`M${from.x},${from.y} C${(from.x + to.x) / 2},${from.y} ${(from.x + to.x) / 2},${to.y} ${to.x},${to.y}`}
                    />
                    <circle cx={to.x} cy={to.y} r={3.5} />
                  </>
                )}
              </g>
            );
          })}
        {ringBox ? (
          <rect
            className="stage-waiting"
            x={ringBox[0]}
            y={ringBox[1]}
            width={ringBox[2]}
            height={ringBox[3]}
            rx={9}
          />
        ) : (
          ring && (
            <circle className="stage-waiting" cx={ring.x} cy={ring.y} r={22} />
          )
        )}
      </svg>
      {cardsAt &&
        cards.map((item, position) => {
          const source = item.event.rect ? local(item.event.rect as Box) : null;
          return source ? (
            <span
              key={`source-${item.id}`}
              className="stage-step stage-badge"
              aria-hidden
              style={{
                left: source[0] - 10,
                top: source[1] + source[3] / 2 - 10,
              }}
            >
              {position + 1}
            </span>
          ) : null;
        })}
      {badges.map((badge) => (
        <span
          key={`badge-${badge.id}-${scene.replayAt ?? 0}`}
          className="stage-step stage-badge"
          data-current={(badge.step === step && stepCount > 1) || undefined}
          aria-hidden
          style={
            {
              left: badge.at.x - 10,
              top: badge.at.y - 10,
              '--delay': `${
                scene.replayAt !== null ? (badge.step - 1) * STEP_MS : 0
              }ms`,
            } as CSSProperties
          }
        >
          {badge.step}
        </span>
      ))}
      {!reduced &&
        trail.map((at, position) => (
          <div
            key={position}
            className="stage-trail"
            aria-hidden
            style={{
              transform: `translate(${at.x}px, ${at.y}px) scale(${0.35 + (position / TRAIL) * 0.5})`,
              opacity: 0.12 + (position / TRAIL) * 0.4,
            }}
          />
        ))}
      {spark && !done && !ringBox && (
        <div
          className="stage-spark"
          aria-hidden
          data-landed={landed || undefined}
          style={{ transform: `translate(${spark.x}px, ${spark.y}px)` }}
        />
      )}
      {!buddy && scene.spark?.why && targetBox && landed && !done && (
        <div
          className="stage-chip"
          data-done={scene.spark.done || undefined}
          style={(() => {
            const at = beside(targetBox, { width: 220, height: 28 }, area);
            return { left: at.x, top: at.y };
          })()}
        >
          {scene.spark.why}
        </div>
      )}
      {buddy && buddyAt && (
        <>
          {(words || (done && stepCount > 0)) && (
            <div
              className="stage-bubble"
              data-done={words?.done || undefined}
              data-side={avatarLeft === buddyAt[0] ? 'left' : 'right'}
              style={{
                transform:
                  avatarLeft === buddyAt[0]
                    ? `translate(${buddyAt[0]}px, ${avatarTop - 10}px) translate(0, -100%)`
                    : `translate(${buddyAt[0] + buddyAt[2]}px, ${avatarTop - 10}px) translate(-100%, -100%)`,
              }}
            >
              {words && (
                <span className="stage-bubble-words" role="status">
                  {words.done && <Check size={14} aria-hidden />}
                  {words.step !== undefined && (
                    <span className="stage-step">{words.step}</span>
                  )}
                  {words.text}
                </span>
              )}
              {done && stepCount > 0 && !replaying && (
                <button
                  type="button"
                  className="stage-replay stage-hit"
                  onClick={onReplay}
                  title="Show the steps again"
                >
                  <RotateCcw size={13} aria-hidden />
                  Show again
                </button>
              )}
            </div>
          )}
          <div
            className="stage-buddy"
            aria-hidden
            style={{ transform: `translate(${avatarLeft}px, ${avatarTop}px)` }}
          >
            <BuddyAvatar
              conversation={null}
              pack={buddy.pack}
              snapshot={{ ...buddy.snapshot, activity }}
              loadMedia={buddy.loadMedia}
              framing="pet"
              cursor={
                look
                  ? { x: look.x - avatarLeft, y: look.y - avatarTop, age: 0 }
                  : null
              }
              handle={handle}
            />
          </div>
        </>
      )}
      {ghost && ghostAt && (
        <div
          className="stage-ghost"
          aria-hidden
          style={{ left: ghostAt[0], top: ghostAt[1] }}
        >
          <span className="stage-ghost-text">{ghost.text}</span>
          <span className="stage-caret" />
        </div>
      )}
      {replayAt && (
        <div
          className={replayWords ? 'stage-bubble' : 'stage-replay-alone'}
          style={{ left: replayAt[0], top: replayAt[1] }}
        >
          {replayWords && <span role="status">{replayWords}</span>}
          <button
            type="button"
            className="stage-replay stage-hit"
            onClick={onReplay}
            title="Show the steps again"
          >
            <RotateCcw size={13} aria-hidden />
            Show again
          </button>
        </div>
      )}
      {notes.map((item, position) => {
        const at = noteAt[position];
        if (!at) return null;
        const number = numbered.get(item.id);
        return (
          <div
            key={`${item.id}-${scene.replayAt ?? 0}`}
            className={`stage-chip stage-${item.kind}`}
            data-current={
              (number && number.step === step && stepCount > 1) || undefined
            }
            style={
              {
                left: at[0],
                top: at[1],
                '--delay': `${
                  scene.replayAt !== null && number
                    ? (number.step - 1) * STEP_MS
                    : 0
                }ms`,
              } as CSSProperties
            }
          >
            {number && <span className="stage-step">{number.step}</span>}
            {item.event.text}
          </div>
        );
      })}
      {cardsAt && (
        <section
          className="stage-cards"
          aria-label={`From ${scene.app || 'this app'}`}
          style={{ left: cardsAt.x, top: cardsAt.y }}
        >
          <header className="stage-cards-head">
            <span className="stage-cards-mark" aria-hidden />
            From {scene.app || 'this app'} · {cards.length}{' '}
            {cards.length === 1 ? 'note' : 'notes'}
          </header>
          <ol>
            {cards.map((item, position) => (
              <li
                key={item.id}
                className={`stage-card${done ? ' stage-hit' : ''}`}
                data-pointed={pointed === item.id || undefined}
                onMouseEnter={() => setPointed(item.id)}
                onMouseLeave={() => setPointed(null)}
                onFocus={() => setPointed(item.id)}
                onBlur={() => setPointed(null)}
              >
                <i className="stage-step stage-card-number" aria-hidden>
                  {position + 1}
                </i>
                <strong>{item.event.title}</strong>
                {item.event.body && <span>{item.event.body}</span>}
                {done && (
                  <button
                    type="button"
                    className="stage-card-dismiss"
                    aria-label={`Dismiss ${item.event.title}`}
                    title="Dismiss"
                    onClick={() => onDismiss(item.id)}
                  >
                    <X size={14} aria-hidden />
                  </button>
                )}
              </li>
            ))}
          </ol>
        </section>
      )}
    </div>
  );
}
