import { useCallback, useLayoutEffect, useState } from 'react';

/** Whether all of an element's text is on screen: nothing cut below or beside it. Not shown at all is not whole. */
function isWhole(node: HTMLElement | null): boolean {
  return Boolean(
    node &&
    node.clientHeight > 0 &&
    node.scrollHeight <= node.clientHeight + 1 &&
    node.scrollWidth <= node.clientWidth + 1,
  );
}

/**
 * Whether a text that may be cut (a line clamp, an ellipsis) shows whole,
 * measured before it is painted and again when its size, the font or the text
 * changes. False until it was measured. `check` measures now, for a press.
 */
export function useWholeText(text: string): {
  ref: (node: HTMLElement | null) => void;
  whole: boolean;
  check: () => boolean;
} {
  const [node, setNode] = useState<HTMLElement | null>(null);
  const [whole, setWhole] = useState(false);
  const check = useCallback(() => {
    const now = isWhole(node);
    setWhole(now);
    return now;
  }, [node]);
  useLayoutEffect(() => {
    check();
    if (!node) return;
    const sizes =
      typeof ResizeObserver === 'undefined'
        ? null
        : new ResizeObserver(() => check());
    sizes?.observe(node);
    // A font that arrives late can wrap the text anew in a box of the same size.
    const fonts = document.fonts as FontFaceSet | undefined;
    fonts?.addEventListener?.('loadingdone', check);
    return () => {
      sizes?.disconnect();
      fonts?.removeEventListener?.('loadingdone', check);
    };
  }, [check, node, text]);
  return { ref: setNode, whole, check };
}
