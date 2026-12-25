import type { ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { useWorkspaceActions } from './workspace-actions';

/**
 * A place opened from one of a phone's four: ‹ and its name stand where the
 * header names the tab, so the page itself starts with what it holds.
 */
export function PhonePlace({
  back,
  children,
}: {
  back: ReactNode;
  children?: ReactNode;
}) {
  const actions = useWorkspaceActions();
  const place = (
    <span className="phone-place">
      {back}
      {children}
    </span>
  );
  // On its own (no workspace round it), a page carries its own header.
  if (!actions) return <header className="phone-header">{place}</header>;
  return actions.phoneTitleSlot && createPortal(place, actions.phoneTitleSlot);
}

/** That place's own buttons, after the header's Search. */
export function PhonePlaceActions({ children }: { children: ReactNode }) {
  const actions = useWorkspaceActions();
  if (!actions) return children;
  return (
    actions.phoneHeaderSlot && createPortal(children, actions.phoneHeaderSlot)
  );
}
