import {
  type MouseEvent,
  type ReactNode,
  useLayoutEffect,
  useRef,
  useState,
} from 'react';
import { ZoomIn, ZoomOut } from 'lucide-react';
import { IconButton } from '../../ui/primitives';

/**
 * A picture in the viewer: all of it at first, and a press on it, or on the
 * button, brings it to its own size (twice as large when it already is), at
 * the place that was pressed. Zoomed in, it scrolls every way.
 */
export function PictureZoom({ children }: { children: ReactNode }) {
  const scroller = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState<{ width: number } | null>(null);
  // The point that was pressed, as a part of the picture and in the window.
  const kept = useRef({ x: 0.5, y: 0.5, left: 0, top: 0 });
  const picture = () =>
    scroller.current?.querySelector<HTMLImageElement>('img:not([hidden])');
  const toggle = (at?: { x: number; y: number }) => {
    if (zoom) {
      setZoom(null);
      return;
    }
    const image = picture();
    const box = scroller.current;
    if (!image || !box) return;
    const shown = image.getBoundingClientRect();
    const view = box.getBoundingClientRect();
    const point = at ?? {
      x: shown.left + shown.width / 2,
      y: shown.top + shown.height / 2,
    };
    kept.current = {
      x: shown.width ? (point.x - shown.left) / shown.width : 0.5,
      y: shown.height ? (point.y - shown.top) / shown.height : 0.5,
      left: point.x - view.left,
      top: point.y - view.top,
    };
    const own = image.naturalWidth;
    setZoom({
      width: Math.round(
        own > shown.width * 1.25 ? own : Math.max(shown.width, 1) * 2,
      ),
    });
  };
  useLayoutEffect(() => {
    const image = picture();
    const box = scroller.current;
    if (!zoom || !image || !box) return;
    box.scrollLeft =
      image.offsetLeft + image.offsetWidth * kept.current.x - kept.current.left;
    box.scrollTop =
      image.offsetTop + image.offsetHeight * kept.current.y - kept.current.top;
  }, [zoom]);
  return (
    <div className="picture-zoom" data-zoomed={zoom ? 'true' : undefined}>
      <div
        ref={scroller}
        className="picture-zoom-view"
        style={zoom ? { ['--picture-width' as string]: `${zoom.width}px` } : {}}
        onClick={(event: MouseEvent) => {
          if (event.target instanceof HTMLImageElement)
            toggle({ x: event.clientX, y: event.clientY });
        }}
      >
        {children}
      </div>
      <IconButton
        className="picture-zoom-button"
        variant="secondary"
        label={zoom ? 'Zoom out' : 'Zoom in'}
        onClick={() => toggle()}
      >
        {zoom ? (
          <ZoomOut size={18} aria-hidden />
        ) : (
          <ZoomIn size={18} aria-hidden />
        )}
      </IconButton>
    </div>
  );
}
