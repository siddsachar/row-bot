import { useEffect, useMemo, useRef, useState } from 'react';
import {
  arc,
  beside,
  boxToLocal,
  glideMs,
  toLocal,
  type Motion,
} from './geometry';
import type { Box, Mark, Point, Scene } from './scene';
import './stage.css';

/**
 * Buddy's stage on one display (WP2–WP4): the spark that flies to where
 * Row-Bot is about to act, the ring on its target, the words it is about
 * to type, captions, cards beside the window and teach-mode marks. It takes
 * no input: the window under it is click-through, and so is every element.
 */
type Props = {
  scene: Scene;
  /** This window's display (screen units) and screen units per CSS pixel. */
  display: Box;
  ppu: number;
  motion: Motion;
  reduced: boolean;
};

const inflate = (value: Box, by: number): Box => [
  value[0] - by,
  value[1] - by,
  value[2] + by * 2,
  value[3] + by * 2,
];

/** The spark's place now: it glides from where it was to its new target. */
function useSpark(target: Point | null, motion: Motion, reduced: boolean) {
  const [shown, setShown] = useState<Point | null>(target);
  const last = useRef<Point | null>(target);
  useEffect(() => {
    if (!target) {
      last.current = null;
      setShown(null);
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
      return;
    }
    const start = performance.now();
    let frame = 0;
    const tick = (now: number) => {
      const t = (now - start) / duration;
      setShown(t >= 1 ? target : arc(from, target, t));
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [target, motion, reduced]);
  return shown;
}

function Annotation({ mark, local }: { mark: Mark; local: (b: Box) => Box }) {
  const event = mark.event;
  if (event.shape === 'arrow' && event.points && event.points.length >= 2) {
    const points = event.points.map(([x, y]) => local([x, y, 0, 0]));
    const path = points
      .map(([x, y], i) => `${i ? 'L' : 'M'}${x},${y}`)
      .join(' ');
    return (
      <path
        className="stage-mark stage-arrow"
        d={path}
        markerEnd="url(#stage-arrowhead)"
      />
    );
  }
  if (!event.rect || event.rect.length !== 4) return null;
  const [x, y, width, height] = inflate(local(event.rect as Box), 8);
  if (event.shape === 'circle')
    return (
      <ellipse
        className="stage-mark stage-circle"
        cx={x + width / 2}
        cy={y + height / 2}
        rx={width / 2 + 6}
        ry={height / 2 + 6}
        pathLength={1}
      />
    );
  if (event.shape === 'box')
    return (
      <rect
        className="stage-mark stage-box"
        x={x}
        y={y}
        width={width}
        height={height}
        rx={8}
      />
    );
  return null;
}

export function Stage({ scene, display, ppu, motion, reduced }: Props) {
  const local = (value: Box) => boxToLocal(value, display, ppu);
  const area: Box = [8, 8, display[2] / ppu - 16, display[3] / ppu - 16];
  // One object per place, so a re-render never restarts the glide.
  const sparkX = scene.spark?.at.x;
  const sparkY = scene.spark?.at.y;
  const target = useMemo(
    () =>
      sparkX === undefined || sparkY === undefined
        ? null
        : toLocal({ x: sparkX, y: sparkY }, display, ppu),
    [sparkX, sparkY, display, ppu],
  );
  const spark = useSpark(target, motion, reduced);
  const landed = Boolean(
    spark && target && spark.x === target.x && spark.y === target.y,
  );
  const windowBox = scene.window ? local(scene.window) : null;
  const ring = scene.ring ? toLocal(scene.ring, display, ppu) : null;
  const ghost = scene.ghost;
  const ghostBox: Box | null = ghost
    ? ghost.box
      ? local(ghost.box)
      : ghost.at
        ? (() => {
            const at = toLocal(ghost.at, display, ppu);
            return [at.x - 4, at.y - 4, 8, 8] as Box;
          })()
        : windowBox
    : null;
  const cards = scene.marks.filter((item) => item.kind === 'card');
  const cardAnchor = cards.length
    ? (cards[cards.length - 1].event.rect as Box | null)
    : null;
  const cardPlace = cardAnchor
    ? beside(
        local(cardAnchor),
        { width: 300, height: cards.length * 96 },
        area,
        16,
      )
    : null;
  return (
    <div
      className="buddy-stage"
      data-state={scene.state ?? 'idle'}
      data-reduced={reduced || undefined}
      aria-hidden="true"
    >
      <svg className="stage-layer" width="100%" height="100%">
        <defs>
          <marker
            id="stage-arrowhead"
            viewBox="0 0 10 10"
            refX="8"
            refY="5"
            markerWidth="7"
            markerHeight="7"
            orient="auto-start-reverse"
          >
            <path d="M0,0 L10,5 L0,10 z" className="stage-arrowhead" />
          </marker>
        </defs>
        {windowBox && scene.state !== 'done' && (
          <rect
            className="stage-window"
            x={windowBox[0] - 3}
            y={windowBox[1] - 3}
            width={windowBox[2] + 6}
            height={windowBox[3] + 6}
            rx={12}
          />
        )}
        {scene.spark?.box && landed && (
          <rect
            key={`ring-${scene.spark.since}`}
            className="stage-target"
            {...(() => {
              const [x, y, width, height] = inflate(local(scene.spark.box), 4);
              return { x, y, width, height };
            })()}
            rx={6}
          />
        )}
        {scene.marks
          .filter((item) => item.kind === 'annotate')
          .map((item) => (
            <Annotation key={item.id} mark={item} local={local} />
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
                markerEnd="url(#stage-arrowhead)"
              />
            );
          })}
        {ring && (
          <circle className="stage-waiting" cx={ring.x} cy={ring.y} r={22} />
        )}
      </svg>
      {spark && (
        <div
          className="stage-spark"
          data-landed={landed || undefined}
          style={{ transform: `translate(${spark.x}px, ${spark.y}px)` }}
        />
      )}
      {scene.spark?.why && target && landed && (
        <div
          className="stage-chip"
          style={(() => {
            const at = beside(
              scene.spark.box
                ? local(scene.spark.box)
                : [target.x, target.y, 1, 1],
              { width: 220, height: 28 },
              area,
            );
            return { left: at.x, top: at.y };
          })()}
        >
          {scene.spark.why}
        </div>
      )}
      {ghost && ghostBox && (
        <div
          className="stage-ghost"
          style={(() => {
            const at = beside(ghostBox, { width: 440, height: 52 }, area);
            return { left: at.x, top: at.y };
          })()}
        >
          <span className="stage-ghost-text">{ghost.text}</span>
          <span className="stage-caret" />
        </div>
      )}
      {scene.marks
        .filter(
          (item) =>
            item.kind === 'caption' ||
            (item.kind === 'annotate' && Boolean(item.event.text)),
        )
        .map((item) => {
          // An arrow's words sit at its tail, clear of what it points at.
          const anchor = item.event.rect
            ? local(item.event.rect as Box)
            : item.event.points?.length
              ? local([...item.event.points[0], 1, 1] as Box)
              : windowBox;
          if (!anchor) return null;
          const at = beside(anchor, { width: 240, height: 30 }, area, 14);
          return (
            <div
              key={item.id}
              className={`stage-chip stage-${item.kind}`}
              style={{ left: at.x, top: at.y }}
            >
              {item.event.text}
            </div>
          );
        })}
      {cardPlace && (
        <ol
          className="stage-cards"
          style={{ left: cardPlace.x, top: cardPlace.y }}
        >
          {cards.map((item) => (
            <li key={item.id} className="stage-card">
              <strong>{item.event.title}</strong>
              {item.event.body && <span>{item.event.body}</span>}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
