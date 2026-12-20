export type CanvasSize = {
  /** The canvas's CSS box, in CSS pixels. */
  read(): { width: number; height: number };
  stop(): void;
};

/**
 * The canvas's size without asking the page for it on every frame: asking makes
 * the browser lay out whatever is changing beside Buddy first, such as a reply
 * that is streaming in.
 */
export function canvasSize(canvas: HTMLCanvasElement): CanvasSize {
  let known: { width: number; height: number } | null = null;
  const observer =
    typeof ResizeObserver === 'function'
      ? new ResizeObserver(() => {
          known = null;
        })
      : null;
  observer?.observe(canvas);
  return {
    read() {
      if (known) return known;
      const size = { width: canvas.clientWidth, height: canvas.clientHeight };
      if (observer) known = size;
      return size;
    },
    stop: () => observer?.disconnect(),
  };
}
