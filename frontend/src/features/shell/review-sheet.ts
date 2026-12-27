import type { ReactNode } from 'react';
import type { useOverlay } from '../../ui/overlays';

type Overlays = ReturnType<typeof useOverlay>;

const REVIEW = 'approval-sheet';

/** An approval's own card in a sheet that shows all of it, wherever Review was pressed. */
export function openReview(
  overlay: Overlays,
  sheet: {
    content: ReactNode;
    title?: string;
    description?: string;
    returnFocusTo?: HTMLElement;
  },
): void {
  overlay.open({
    key: REVIEW,
    title: 'Review and approve',
    description: 'All of what Row-Bot asks.',
    ...sheet,
  });
}

/** Answered from "Always allow…" opened over it on a phone: both go. */
export function closeReview(overlay: Overlays): void {
  if (!overlay.dismiss(REVIEW)) overlay.close();
}
